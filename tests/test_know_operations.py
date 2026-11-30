"""Offline integration tests for discovery, screening, and verified evidence."""

import os
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from evolab import ai_gateway, evidence, journey, know_job, know_operations, lifecycle, openai_review, pubmed_review
from evolab import screening, server
from evolab.agents import literature
from evolab.storage import Store, read_json, write_json


def paper(identifier, *, with_abstract=True):
    record = {"pmid": identifier, "title": f"Mortality trial {identifier}", "journal": "Example journal",
              "date": "2026", "types": ["Clinical Trial"], "author": "Author",
              "abstract": ["We enrolled 60 adults.", "Mortality decreased by 10 percent after treatment."]
              if with_abstract else []}
    return {**record, "digest": pubmed_review._digest(record)}


def result(records, *, ids=None):
    ids = ids if ids is not None else list(records)
    provenance = {"provider": "PubMed", "query": "mortality[Title/Abstract]", "rank": 1}
    return {"ranked_ids": ids, "records": records, "discoveries": {pid: [provenance.copy()] for pid in ids},
            "queries": [{"query": provenance["query"], "status": "complete", "reported_count": 450, "capped": True}],
            "outcome": "candidates" if ids else "zero", "used_lexical_fallback": False, "limitations": [],
            "assessment": {"requested": len(ids), "assessed": len(ids)}}


def _inline(store, fn, *args, **kwargs):
    fn(*args)


def _answer(parts, schema, send, *, purpose, **kwargs):
    if purpose == "Screen published paper":
        return ({"status": "included", "reason": "Original study on the requested outcome.",
                 "design": "randomized trial", "population": "human"}, "fixture")
    return ({"species": "human", "strain": "", "age": "", "sex": "", "model": "",
             "confidence": "medium", "n": None, "key_numbers": [3],
             "findings": [{"species": "human", "cell_system": "", "intervention": "treatment",
                           "comparator": "", "endpoint": "mortality", "time_point": "",
                           "direction": "decrease", "quote": 3}]}, "fixture")


class KnowOperationsTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = Store(temporary.name)
        created = lifecycle.create(self.store, "Does treatment reduce mortality in adults?")
        self.identifier = created["id"]
        self.payload = {"fields": {**dict.fromkeys(lifecycle.FIELDS, ""), "exposure": "treatment",
                                   "outcomes": "mortality", "population": "adults"},
                        "query": "(treatment) AND (mortality)"}
        self.project = lifecycle.confirm(self.store, self.identifier, self.payload)
        self.review_id = self.project["review_id"]
        self.folder = lifecycle.evidence_dir(self.store, self.project)
        self.review = self.store.root / "review-plans" / self.review_id
        self.enterContext(patch.dict(os.environ, {know_operations.FLAG: "1"}))
        self.enterContext(patch("evolab.hosting.start_worker", side_effect=_inline))

    def start(self, kind, **payload):
        return know_operations.start(self.store, self.identifier, kind,
                                     {"search_id": self.review_id, **payload})

    def discover(self, records, *, ids=None):
        with patch("evolab.know_discovery.collect", return_value=result(records, ids=ids)):
            return self.start("discovery")

    def test_discovery_publishes_initial_then_paginated_results_without_review(self):
        records = {str(index): paper(str(index)) for index in range(1, 13)}

        def collect(question, fields, *, title_only, checkpoint, publish, check_stop):
            self.assertEqual(question, self.project["question"])
            self.assertEqual(fields["outcomes"], "mortality")
            self.assertTrue(title_only)
            publish({"kind": "first_page", "papers": [records["12"]]})
            first = know_operations.discovery_page(self.store, self.project)
            self.assertEqual((first["status"], first["view"], first["papers"][0]["id"]), ("running", "initial", "12"))
            self.assertFalse(first["ranked_ready"])
            self.assertFalse((self.review / "pubmed.json").exists())
            return result(records)

        with patch("evolab.know_discovery.collect", side_effect=collect) as collect, \
                patch.object(screening, "run", side_effect=AssertionError("Discovery started screening")), \
                patch.object(evidence, "extract_record", side_effect=AssertionError("Discovery started extraction")):
            response = self.start("discovery", title_only=True)
            self.assertEqual(self.start("discovery", title_only=True)["status"], "done")
        collect.assert_called_once()
        self.assertEqual((response["total"], response["total_pages"]), (12, 2))
        self.assertTrue(response["provider_capped"])
        ranked = know_operations.discovery_page(self.store, self.project, page=2)
        self.assertEqual([row["pmid"] for row in ranked["papers"]], ["11", "12"])
        self.assertEqual(ranked["papers"][0]["discoveries"][0]["query"], "mortality[Title/Abstract]")
        initial = know_operations.discovery_page(self.store, self.project, view="initial")
        self.assertEqual(initial["papers"][0]["pmid"], "12")
        self.assertEqual(know_operations.review_status(self.store, self.project, "screening")["status"], "idle")
        self.assertFalse(journey.handoff(self.store, self.project, "know")["ready"])
        self.assertEqual(read_json(self.review / "pubmed.json")["query"], self.payload["query"])
        self.assertEqual(pubmed_review.view(self.store, self.review_id)["discovery_id"], self.review_id)
        with self.assertRaisesRegex(ValueError, "separate discovery"):
            know_job.start(self.store, self.identifier)

    def test_discovery_links_explicit_preprint_versions_and_preserves_distinct_ids(self):
        preprint = {**paper("1"), "title": "Shared title", "types": ["Preprint"], "notices": [("UpdateIn", "2")]}
        published = {**paper("2"), "title": "Shared title", "types": ["Journal Article"], "notices": [("UpdateOf", "1")]}
        unrelated = {**paper("3"), "title": "Shared title"}
        page = self.discover({"1": preprint, "2": published, "3": unrelated})
        self.assertEqual([record["pmid"] for record in page["papers"]], ["1", "2", "3"])
        self.assertEqual([record["version_links"] for record in page["papers"]], [
            [{"pmid": "2", "label": "Published version"}],
            [{"pmid": "1", "label": "Preprint version"}],
            [],
        ])

    def test_exploratory_review_stays_separate_and_frame_receives_only_verified_rows(self):
        self.discover({pid: paper(pid) for pid in ("1", "2", "3")})
        with patch.object(openai_review, "ask", side_effect=_answer) as ask:
            screened = self.start("screening", scope="ranked", limit=1, mode="exploratory")
            self.assertEqual((screened["status"], screened["done"], ask.call_count), ("done", 1, 2))
            self.assertFalse(journey.handoff(self.store, self.project, "know")["ready"])
            extracted = self.start("extraction", scope="included", full_text=False)
        self.assertEqual((extracted["status"], extracted["counts"]["verified"], ask.call_count), ("done", 1, 3))
        self.assertTrue(journey.handoff(self.store, self.project, "know")["ready"])
        artifact = journey.present(self.store, self.project)["artifacts"]["know"]
        self.assertEqual(artifact["coverage"]["review_scope"], "exploratory")
        self.assertEqual((artifact["coverage"]["screened"], artifact["coverage"]["discovered"]), (1, 3))
        self.assertEqual([row["pmid"] for row in evidence.load_rows(self.folder)], ["1"])

    def test_comprehensive_review_and_extraction_use_separate_dispatches(self):
        self.discover({pid: paper(pid) for pid in ("1", "2")})
        with patch.object(openai_review, "ask", side_effect=_answer) as ask:
            screened = self.start("screening", scope="all", mode="comprehensive")
            self.assertEqual((screened["status"], screened["done"], ask.call_count), ("done", 2, 4))
            self.assertFalse((self.folder / "evidence.json").exists())
            extracted = self.start("extraction", scope="included")
        self.assertEqual((extracted["status"], extracted["counts"]["verified"], ask.call_count), ("done", 2, 6))
        self.assertEqual(know_job.status(self.store, self.identifier)["status"], "done")
        source = journey.present(self.store, self.project)["artifacts"]["know"]
        self.assertEqual(source["coverage"]["review_scope"], "comprehensive")
        self.assertTrue(source["coverage"]["provider_capped"])

    def test_single_screening_failure_does_not_stop_scope_and_resume_skips_saved_decisions(self):
        self.discover({pid: paper(pid) for pid in ("1", "2", "3")})
        attempts = []

        def one_failure(parts, schema, send, **kwargs):
            title = parts[1]["data"]["title"]
            attempts.append(title)
            if title.endswith("1") and attempts.count(title) == 1:
                raise OSError("Temporary connection failure.")
            return _answer(parts, schema, send, **kwargs)

        with patch.object(openai_review, "ask", side_effect=one_failure):
            reviewed = self.start("screening", scope="all", mode="comprehensive")
            self.assertEqual((reviewed["status"], reviewed["done"]), ("needs attention", 2))
            self.assertEqual([issue["pmid"] for issue in reviewed["issues"]], ["1"])
            reviewed = know_operations.start(self.store, self.identifier, "screening", {"search_id": self.review_id},
                                             resume=True)
        self.assertEqual((reviewed["status"], reviewed["done"]), ("done", 3))
        self.assertEqual(attempts.count("Mortality trial 2"), 2)
        self.assertEqual(attempts.count("Mortality trial 3"), 2)
        self.assertEqual(attempts.count("Mortality trial 1"), 3)

    def test_scoped_privacy_hold_requires_manual_decision_while_transient_failure_can_resume(self):
        self.discover({pid: paper(pid) for pid in ("1", "2", "3")})
        attempts = []

        def screen(parts, schema, send, **kwargs):
            title = parts[1]["data"]["title"]
            attempts.append(title)
            if title.endswith("1"):
                error = ai_gateway.GatewayRefused("long_digits")
                error.part_index = 1
                raise error
            if title.endswith("2") and attempts.count(title) == 1:
                raise ai_gateway.ProviderUnavailable(503)
            return _answer(parts, schema, send, **kwargs)

        with patch.object(openai_review, "ask", side_effect=screen):
            initial = self.start("screening", scope="all")
            self.assertEqual(initial["done"], 1)
            self.assertTrue(initial["can_resume"])
            self.assertTrue(initial["issues"][0]["manual_review"])
            self.assertIn("privacy check blocked AI screening", initial["issues"][0]["reason"])
            self.assertNotIn("long_digits", initial["issues"][0]["reason"])
            resumed = know_operations.start(self.store, self.identifier, "screening", {"search_id": self.review_id},
                                            resume=True)
            self.assertEqual((resumed["done"], resumed["can_resume"]), (2, False))
            self.assertEqual([item["pmid"] for item in resumed["issues"]], ["1"])
            with self.assertRaisesRegex(ValueError, "no paused work"):
                know_operations.start(self.store, self.identifier, "screening", {"search_id": self.review_id}, resume=True)
        self.assertEqual(attempts.count("Mortality trial 1"), 1)
        self.assertEqual(attempts.count("Mortality trial 2"), 3)
        self.assertEqual(attempts.count("Mortality trial 3"), 2)
        row = pubmed_review.view(self.store, self.review_id)["rows"][0]
        self.assertTrue(row["manual_screening"])
        know_job.set_inclusion(self.store, self.identifier, "1", digest=row["digest"], manual_status="excluded",
                               previous_status="pending", expected_review=self.review_id)
        reviewed = know_operations.review_status(self.store, self.project, "screening")
        self.assertEqual((reviewed["status"], reviewed["done"], reviewed["issues"]), ("done", 3, []))

    def test_single_provider_http_error_keeps_other_papers_and_leaves_failed_paper_visible(self):
        from evolab import ai_gateway

        self.discover({pid: paper(pid) for pid in ("1", "2", "3", "4")})
        attempts = []

        def provider_error(parts, schema, send, **kwargs):
            title = parts[1]["data"]["title"]
            attempts.append(title)
            if title.endswith("2") and attempts.count(title) == 1:
                raise ai_gateway.ProviderUnavailable(503)
            return _answer(parts, schema, send, **kwargs)

        with patch.object(openai_review, "ask", side_effect=provider_error):
            reviewed = self.start("screening", scope="all", mode="comprehensive")
            self.assertEqual((reviewed["status"], reviewed["done"], reviewed["can_resume"]), ("needs attention", 3, True))
            self.assertEqual([issue["pmid"] for issue in reviewed["issues"]], ["2"])
            self.assertEqual(know_operations.review_status(self.store, self.project, "screening")["issues"][0]["pmid"], "2")
            self.assertEqual([attempts.count(f"Mortality trial {pid}") for pid in "134"], [2, 2, 2])
            reviewed = know_operations.start(self.store, self.identifier, "screening", {"search_id": self.review_id},
                                             resume=True)
        self.assertEqual((reviewed["status"], reviewed["done"], reviewed["issues"]), ("done", 4, []))
        self.assertEqual([attempts.count(f"Mortality trial {pid}") for pid in "1234"], [2, 3, 2, 2])

    def test_explicit_extraction_selection_can_recover_from_verified_full_text(self):
        self.discover({"1": paper("1", with_abstract=False)})
        published = ({"location": "Results", "text": "We enrolled 60 adults. Mortality decreased by 10 percent after treatment.",
                      "cells": []},)
        with patch.object(literature, "article_sections", return_value=("PMC123", published)) as fetch, \
                patch.object(openai_review, "ask", side_effect=_answer) as ask:
            response = self.start("extraction", scope="selected", paper_ids=["1"])
        self.assertEqual((response["status"], response["counts"]["researcher_selected"]), ("done", 1))
        self.assertEqual(ask.call_count, 1)
        fetch.assert_called_once()
        row, = evidence.load_rows(self.folder)
        self.assertEqual(row["full_text_source"]["pmcid"], "PMC123")
        self.assertEqual(row["full_text_source"]["passages"][0]["location"], "Results")
        self.assertIn("10 percent", row["key_numbers"][0])
        self.assertTrue(evidence.usable(row))
        self.assertTrue(journey.handoff(self.store, self.project, "know")["ready"])
        self.assertEqual(journey.present(self.store, self.project)["artifacts"]["know"]["coverage"]["screened"], 0)

    def test_comprehensive_screening_visits_extraction_only_researcher_selections(self):
        self.discover({"1": paper("1")})
        with patch.object(openai_review, "ask", side_effect=_answer) as ask:
            extracted = self.start("extraction", scope="selected", paper_ids=["1"])
            self.assertEqual((extracted["counts"]["screened"], extracted["counts"]["verified"]), (0, 1))
            self.assertEqual(ask.call_count, 1)
            screened = self.start("screening", scope="all", mode="comprehensive")
        self.assertEqual((screened["status"], screened["done"], ask.call_count), ("done", 1, 3))
        self.assertEqual(journey.present(self.store, self.project)["artifacts"]["know"]["coverage"]["review_scope"],
                         "comprehensive")

    def test_previously_completed_extraction_with_an_invalidated_row_can_resume(self):
        self.discover({"1": paper("1")})
        with patch.object(openai_review, "ask", side_effect=_answer) as ask:
            self.start("screening", scope="all")
            self.assertEqual(self.start("extraction", scope="included")["status"], "done")
            row, = evidence.load_rows(self.folder)
            write_json(self.folder / "evidence.json", {"rows": [{**row, "digest": "superseded"}]})
            paused = know_operations.review_status(self.store, self.project, "extraction")
            self.assertEqual((paused["status"], paused["can_resume"]), ("needs attention", True))
            resumed = know_operations.start(self.store, self.identifier, "extraction",
                                            {"search_id": self.review_id}, resume=True)
        self.assertEqual((resumed["status"], resumed["counts"]["verified"], ask.call_count), ("done", 1, 4))

    def test_missing_metadata_is_preserved_but_requires_discovery_recovery_before_full_review(self):
        response = self.discover({"1": paper("1")}, ids=["1", "2"])
        self.assertEqual(response["status"], "needs attention")
        self.assertTrue(response["can_resume"])
        self.assertEqual([(row["pmid"], row["record_available"]) for row in response["papers"]], [("1", True), ("2", False)])
        with self.assertRaisesRegex(ValueError, "Finish discovery"):
            self.start("screening", scope="all", mode="comprehensive")
        self.assertFalse((self.folder / "know-screening.json").exists())

    def test_discovery_resume_retains_first_page_and_new_ask_is_idle(self):
        path = self.folder / "know-discovery.json"
        write_json(path, {"status": "running", "title_only": True, "message": "",
                          "first_page": [paper("2")]})
        paused = know_operations.discovery_page(self.store, self.project)
        self.assertEqual(paused["status"], "stopped")
        with patch("evolab.know_discovery.collect", return_value=result({"2": paper("2")})) as collect:
            response = know_operations.start(self.store, self.identifier, "discovery", {}, resume=True)
        self.assertEqual(response["status"], "done")
        self.assertTrue(collect.call_args.kwargs["title_only"])
        self.assertEqual(know_operations.discovery_page(self.store, self.project, view="initial")["papers"][0]["id"], "2")
        changed = know_operations.prepare_version(self.store, self.identifier, {**self.payload, "review_id": self.review_id,
                                                                               "query": "mortality"})
        self.assertNotEqual(changed["review_id"], self.review_id)
        self.assertEqual(know_operations.discovery_page(self.store, changed)["status"], "idle")
        self.assertTrue(path.exists())

    def test_default_off_and_existing_combined_review_are_preserved(self):
        with patch.dict(os.environ, {know_operations.FLAG: "0"}):
            self.assertFalse(know_operations.enabled(self.store, self.project))
        write_json(self.folder / "know-job.json", dict(know_job.IDLE))
        self.assertFalse(know_operations.enabled(self.store, self.project))

    def test_http_routes_scope_each_operation_and_keep_ask_rerun_idle(self):
        from test_lifecycle import LifecycleTests

        with patch.object(server, "ThreadingHTTPServer") as http, patch("builtins.print"):
            server.serve(self.store, 8765)
        self.handler = http.call_args.args[1]
        project_path = "/" + self.identifier
        path = project_path + "/know"
        request = LifecycleTests.request

        def discovery(*args, **kwargs):
            scope = ai_gateway.current_scope()
            self.assertEqual(scope.project_id, self.identifier)
            self.assertTrue(scope.literature_search)
            self.assertEqual(scope.purposes, frozenset({"Plan scientific literature search", "Assess scientific search relevance"}))
            return result({"1": paper("1")})

        def answer(parts, schema, send, *, purpose, **kwargs):
            scope = ai_gateway.current_scope()
            self.assertEqual(scope.purposes, frozenset({purpose}))
            self.assertEqual(scope.literature_search, purpose == "Extract published evidence")
            return _answer(parts, schema, send, purpose=purpose, **kwargs)

        with patch.dict(os.environ, {know_operations.FLAG: "0"}):
            self.assertEqual(request(self, path + "/discovery")[0], 404)
        self.assertTrue(request(self, project_path)[1]["know_discovery_enabled"])
        self.assertEqual(request(self, path + "/start", {})[0], 400)
        with patch("evolab.know_discovery.collect", side_effect=discovery) as discover, \
                patch.object(openai_review, "ask", side_effect=answer) as ask:
            status, page = request(self, path + "/discovery/start", {"title_only": True})
            self.assertEqual((status, page["status"], len(page["papers"])), (202, "done", 1))
            self.assertEqual(ask.call_count, 0)
            status, review = request(self, path + "/screening", {"scope": "all", "search_id": self.review_id})
            self.assertEqual((status, review["status"], ask.call_count), (202, "done", 2))
            status, extraction = request(self, path + "/extraction", {"scope": "included", "search_id": self.review_id})
            self.assertEqual((status, extraction["frame_ready"], ask.call_count), (202, True, 3))
            status, updated = request(self, project_path + "/ask/rerun",
                                      {**self.payload, "query": "mortality", "review_id": self.review_id})
            self.assertEqual(status, 200)
            self.assertNotEqual(updated["review_id"], self.review_id)
            self.assertEqual(request(self, path + "/discovery")[1]["status"], "idle")
            self.assertEqual(request(self, path + "/discovery/start", {"search_id": self.review_id})[0], 400)
            discover.assert_called_once()
