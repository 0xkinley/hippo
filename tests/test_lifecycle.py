import io
import csv
import json
import os
import tempfile
import time
import unittest
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch

from evolab import design_workflow, experiment_design, know_job, lifecycle, openai_review, screening, server, study_types
from evolab.storage import Store, read_json, write_json


def answer(data, model="test-model"):
    return {"status": "completed", "model": model, "output": [{"type": "message", "content": [
        {"type": "output_text", "text": json.dumps(data)}]}]}


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)
        self.fields = dict.fromkeys(lifecycle.FIELDS, "")
        self.fields.update(exposure="sleep restriction", outcomes="memory", species="mouse", population="mice")
        with patch.object(server, "ThreadingHTTPServer") as http, patch("builtins.print"):
            server.serve(self.store, 8765)
        self.handler = http.call_args.args[1]
        # Unexpected requests through either AI provider fail this entire test.
        for transport in ["evolab.ai_gateway._transport"]:
            mock = patch(transport, side_effect=AssertionError("Unexpected network access"))
            mock.start()
            self.addCleanup(mock.stop)

    def request(self, route="", data=None, origin="http://localhost:8765", *, attachment=False,
                host="localhost:8765", headers=()):
        method = "GET" if data is None else "POST"
        body = json.dumps(data).encode() if data is not None else b""
        path = route if route.startswith("/api/") else "/api/research-projects" + route
        extras = "".join(f"{name}: {value}\r\n" for name, value in headers)
        header = (f"{method} {path} HTTP/1.0\r\nHost: {host}\r\nOrigin: {origin}\r\n{extras}"
                  f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n")
        request = io.BytesIO(header.encode() + body)
        response = io.BytesIO()

        class Connection:
            def makefile(self, *args):
                return request

            def sendall(self, data):
                response.write(data)

        with patch("sys.stderr", new_callable=io.StringIO):
            self.handler(Connection(), ("127.0.0.1", 12345), None)
        headers, raw = response.getvalue().split(b"\r\n\r\n", 1)
        if attachment:
            return int(headers.split()[1]), headers.decode(), raw
        return int(headers.split()[1]), json.loads(raw)

    def project(self):
        status, p = self.request(data={"question": "Does sleep restriction affect memory in mice?"})
        self.assertEqual(status, 201)
        return "/" + p["id"]

    def test_crud_confirmation_and_scoped_reviews(self):
        base = self.project()
        self.assertEqual(self.request()[1][0], self.request(base)[1])
        self.assertEqual(list(self.request(base)[1]["stages"]), list(lifecycle.STAGES))
        self.assertEqual(self.request(base + "/know")[1]["status"], "idle")
        self.assertEqual(self.request(base + "/know/start", {})[0], 400)
        with patch.object(lifecycle, "ASK_SEND", return_value=answer(self.fields)) as transport:
            status, draft = self.request(base + "/ask/draft", {})
            self.assertEqual(status, 200)
            self.assertEqual(self.request(base + "/ask/draft", {})[1], draft)
            transport.assert_called_once()
            self.assertEqual(draft["query"], "(sleep restriction) AND (memory) AND (mouse)")
        inputs = {"fields": dict(self.fields, population=""), "query": "memory AND sleep"}
        _, p = self.request(base + "/ask/confirm", inputs)
        self.assertEqual(p["stages"]["ask"]["status"], "done")
        self.assertEqual(p["question_by"], "Drafted by AI · check before relying · checked by researcher")
        self.assertIn(openai_review.by("test-model"), lifecycle.load(self.store, p["id"])["question_by"])
        self.assertEqual(p, self.request(base + "/ask/confirm", inputs)[1])
        second = self.project()
        self.assertNotEqual(p["review_id"], self.request(second + "/ask/confirm", inputs)[1]["review_id"])
        self.assertEqual(self.request("/api/research/review-plans")[1], [])
        review_url = "/api/research/review-plans/" + p["review_id"]
        self.assertEqual(self.request(review_url + "/screen", {})[0], 400)
        self.assertEqual(self.request(review_url + "/pubmed", {})[0], 400)
        self.assertEqual(self.request(review_url + "/pubmed")[0], 200)
        self.assertEqual(self.request(base + "/evidence")[1], [])
        self.assertEqual(self.request(base + "/findings"), (200, {"included_count": 0, "publication_count": 0,
                                                               "finding": None, "comparison": None}))
        self.assertEqual(self.request(base + "/gap")[1]["matrix"]["rows"], [])
        self.assertEqual(self.request(base + "/gap/phrase", {"gap": {"endpoint": "invented"}})[0], 400)
        self.assertEqual(self.request(base + "/evidence/1", {"fields": {}})[0], 404)
        self.assertEqual(len(self.request(base + "/pieces", {"kind": "review", "id": p["review_id"]})[1]["pieces"]), 1)
        self.assertEqual(self.request(base + "/pieces", {"kind": "dataset", "id": "../x"})[0], 400)
        self.assertEqual(self.request(base + "/pieces", {"kind": "study", "id": "f" * 12})[0], 404)
        write_json(lifecycle.project_dir(self.store, p["id"]) / "know-job.json", {"status": "stopped"})
        self.assertEqual(self.request(base + "/ask/confirm", dict(inputs, query="different"))[0], 400)

    def test_stage_updates_and_input_bounds(self):
        self.assertEqual(self.request(data={"question": "?"})[0], 400)
        base = self.project()
        for key, value in [("what", "done"), ("know", "made up"), ("ask", "done"), ("know", "done")]:
            self.assertEqual(self.request(base + "/stage/" + key, {"status": value})[0], 400)
        update = {"status": "in progress", "summary": "Planning a comparison"}
        for stage in ("ask", "know", "design"):
            self.assertEqual(self.request(base + "/stage/" + stage, update)[1]["stages"][stage],
                             {**update, "by": "Researcher note (unverified)"})
        self.assertEqual(self.request(base + "/stage/design", update, "https://example.com")[0], 400)
        self.assertEqual(self.request("/bogus")[0], 400)
        for bad in ({}, dict(self.fields, exposure=["words"]), dict(self.fields, extra="unexpected"),
                    dict.fromkeys(lifecycle.FIELDS, ""), dict(self.fields, sex="x" * 301)):
            self.assertEqual(self.request(base + "/ask/query", {"fields": bad})[0], 400)
        fields = dict(self.fields, exposure="Does exercise protect against", species="human", population="")
        query = self.request(base + "/ask/query", {"fields": fields})[1]["query"]
        self.assertEqual(query, "(exercise) AND (memory) AND (human)")

    def test_evo_approvals_follow_current_project_and_save_only_notebook_entries(self):
        base = self.project()
        project = self.request(base)[1]
        folder = lifecycle.project_dir(self.store, project["id"])
        _, panel = self.request(base + "/evo")
        self.assertEqual(panel["next"]["stage"], "ask")
        self.assertEqual(panel["notebook"], [])
        self.assertFalse((folder / "evo-notebook.json").exists())
        self.assertEqual(self.request(base + "/evo/approve", {"key": "simulate"})[0], 400)
        self.assertEqual(self.request(base + "/evo/approve", {"key": panel["next"]["key"]})[0], 200)
        self.assertEqual(self.request(base)[1], project)
        notebook = self.request(base + "/evo")[1]["notebook"]
        self.assertEqual(len(notebook), 1)
        self.assertEqual(notebook[0]["tool"], "Project navigation")
        self.assertEqual(self.request(base + "/simulate/what-if", {"via": "evo"})[0], 400)
        self.assertEqual(self.request(base + "/evo")[1]["notebook"], notebook)
        self.request(base + "/ask/confirm", {"fields": self.fields, "query": "sleep AND memory"})
        self.assertEqual(self.request(base + "/evo")[1]["next"]["stage"], "know")
        self.assertEqual(self.request(base + "/evo/approve", {"key": panel["next"]["key"]})[0], 400)

    def test_evo_navigation_uses_the_page_and_review_status(self):
        base = self.project()
        self.assertIsNone(self.request(base + "/evo/ask")[1]["next"]["stage"])
        self.assertEqual(self.request(base + "/evo/know")[1]["next"]["stage"], "ask")
        _, project = self.request(base + "/ask/confirm", {"fields": self.fields, "query": "sleep AND memory"})
        self.assertEqual(self.request(base + "/evo/ask")[1]["next"]["stage"], "know")
        self.assertEqual(self.request(base + "/evo/know")[1]["next"]["key"], "check-terms")

        lifecycle.update_stage(self.store, project["id"], "know", {"status": "done"})
        _, result = self.request(base + "/evo/know")
        step = result["next"]
        self.assertEqual((step["label"], step["stage"]), ("Widen the search", "ask"))
        self.assertEqual(self.request(base + "/evo/screening")[1]["next"], step)
        self.assertEqual(self.request(base + "/evo/approve", {"page": "ask", "key": step["key"]})[0], 400)
        self.assertEqual(self.request(base + "/evo/approve", {"page": "know", "key": step["key"]})[0], 200)
        self.assertEqual(self.request(base + "/evo/unknown")[0], 400)

    def test_study_type_choices_and_clinical_workflow(self):
        status, types = self.request("/study-types")
        self.assertEqual(status, 200)
        self.assertEqual([item["id"] for item in types if item["available"]], ["lab_animal", "clinical_retrospective"])
        self.assertEqual([item["id"] for item in types if not item["available"]],
                         ["survey_population", "prospective_clinical"])
        question = "Does the recorded exposure affect patient outcomes?"
        for choice in (None, [], "unknown", "survey_population", "prospective_clinical"):
            self.assertEqual(self.request(data={"question": question, "study_type": choice})[0], 400)

        status, project = self.request(data={"question": question, "study_type": "clinical_retrospective"})
        self.assertEqual(status, 201)
        config = study_types.for_project(project)
        self.assertEqual(config["reporting_checklist"]["name"], "STROBE")
        self.assertTrue(config["default_sensitive"])
        self.assertIn("logistic_regression", config["allowed_analyses"])
        flow = project["study_flow"]
        self.assertEqual(flow["stages"]["simulate"]["name"], "Expected results")
        self.assertFalse(flow["simulate"])
        self.assertTrue(flow["design_available"])
        self.assertTrue(flow["analyse_available"])
        self.assertNotIn("species", flow["question_fields"])
        file = lifecycle.project_dir(self.store, project["id"]) / "project.json"
        self.assertEqual(read_json(file)["study_type"], "clinical_retrospective")
        self.assertNotIn("study_flow", read_json(file))
        base = "/" + project["id"]
        self.assertEqual(self.request(base + "/know")[1]["status"], "idle")
        status, state = self.request(base + "/design")
        self.assertEqual((status, state["draft"], state["versions"]), (200, None, []))
        self.assertEqual(self.request(base + "/design/propose", {})[0], 404)
        self.assertEqual(self.request(base + "/simulate/run", {})[0], 400)
        self.assertEqual(self.request(base + "/simulate/dose-response")[0], 400)
        self.assertEqual(self.request(base + "/stage/simulate", {"status": "in progress"})[0], 400)
        fields = dict(self.fields, population="adults", species="", exposure="exercise")
        status, confirmed = self.request(base + "/ask/confirm", {"fields": fields, "query": "exercise AND adults"})
        self.assertEqual(status, 200)
        self.assertEqual(confirmed["study_flow"], flow)
        _, state = self.request(base + "/design")
        self.assertEqual(state["prefill"]["fields"]["inclusion"], "adults")
        self.assertEqual(state["prefill"]["fields"]["exposure"], "exercise")
        self.assertEqual(self.request(base + "/evo/project")[1]["next"]["stage"], "design")
        self.assertEqual(self.request(base + "/evo/know")[1]["next"]["stage"], "design")
        self.assertEqual(self.request(base + "/evo/design")[1]["next"]["stage"], "simulate")
        self.assertEqual(self.request(base + "/stage/design", {"status": "done"})[0], 400)

        sample_size = {"method": "one_proportion", "rate_a": 0.5, "alpha": 0.05, "margin": 0.05,
                       "source_a": {"kind": "assumption", "reason": "Conservative planning input for this test"}}
        status, power = self.request(base + "/design/power", sample_size)
        self.assertEqual((status, power["n_total"]), (200, 385))
        status, saved = self.request(base + "/design/save", {"revision": state["revision"],
            "protocol": {"inclusion": "Adults with linked outcomes"}, "power_inputs": sample_size,
            "review_id": state["review_id"], "question_fingerprint": state["question_fingerprint"]})
        self.assertEqual(status, 200, saved)
        self.assertEqual(saved["draft"]["protocol"]["inclusion"], "Adults with linked outcomes")
        self.assertEqual(saved["draft"]["power"]["n_total"], 385)
        _, saved_project = self.request(base)
        self.assertEqual(saved_project["stages"]["design"]["status"], "in progress")
        self.assertEqual(saved_project["review_id"], confirmed["review_id"])
        self.assertEqual(saved_project["stages"]["know"], confirmed["stages"]["know"])

    def test_legacy_project_uses_lab_defaults_and_persists_them_on_edit(self):
        base = self.project()
        project = self.request(base)[1]
        self.assertEqual(project["study_type"], "lab_animal")
        self.assertEqual(study_types.for_project(project)["reporting_checklist"]["name"], "ARRIVE 2.0 Essential 10")
        file = lifecycle.project_dir(self.store, project["id"]) / "project.json"
        stored = read_json(file)
        stored.pop("study_type")
        write_json(file, stored)
        self.assertEqual(self.request(base)[1], project)
        self.assertEqual(self.request()[1], [project])
        self.assertNotIn("study_type", read_json(file))
        self.assertEqual(self.request(base + "/stage/ask", {"status":"in progress"})[0], 200)
        self.assertEqual(read_json(file)["study_type"], "lab_animal")

    def test_pubmed_terms_are_concepts_instead_of_question_prose(self):
        base = self.project()
        fields = dict(self.fields, exposure="Does sleep restriction worsen caffeine-induced anxiety in mice?",
                      outcomes="anxiety", population="mice")
        query = self.request(base + "/ask/query", {"fields": fields})[1]["query"]
        self.assertEqual(query, "(sleep restriction) AND (caffeine) AND (anxiety) AND (mice)")
        fields.update(exposure="5-FU or capecitabine", outcomes="quality of life; change in weight", population="")
        query = self.request(base + "/ask/query", {"fields": fields})[1]["query"]
        self.assertEqual(query, "(5-FU OR capecitabine) AND (quality of life) AND (change in weight) AND (mouse)")
        fields.update(outcomes="change in mouse heart weight", population="in mice")
        query = self.request(base + "/ask/query", {"fields": fields})[1]["query"]
        self.assertEqual(query, "(5-FU OR capecitabine) AND (change in mouse heart weight) AND (mouse)")

    def test_ask_keeps_an_explicit_inducing_agent_without_inventing_a_measurement(self):
        question = "Does sleep restriction worsen caffeine-induced anxiety in mice?"
        for outcome in ("caffeine-induced anxiety", "anxiety"):
            with self.subTest(outcome=outcome):
                _, project = self.request(data={"question":question})
                base = "/" + project["id"]
                fields = dict(self.fields, outcomes=outcome)
                with patch.object(lifecycle, "ASK_SEND", return_value=answer(fields)):
                    status, draft = self.request(base + "/ask/draft", {})
                self.assertEqual(status, 200)
                self.assertEqual(draft["fields"]["exposure"], "sleep restriction, caffeine")
                self.assertEqual(draft["fields"]["outcomes"], "anxiety")
                self.assertEqual(draft["query"], "(sleep restriction) AND (caffeine) AND (anxiety) AND (mouse)")

        _, project = self.request(data={"question":question})
        with patch.object(lifecycle, "ASK_SEND", side_effect=OSError("unavailable")):
            status, draft = self.request("/" + project["id"] + "/ask/draft", {})
        self.assertEqual(status, 200)
        self.assertEqual(draft["query"], "(sleep restriction) AND (caffeine) AND (anxiety) AND (mice)")
        self.assertFalse(any(draft["fields"].values()))

    def test_ask_rerun_keeps_the_confirmed_legacy_search_until_explicit_approval(self):
        _, project = self.request(data={"question":"Does sleep restriction worsen caffeine-induced anxiety in mice?"})
        base = "/" + project["id"]
        old_fields = dict(self.fields, outcomes="caffeine-induced anxiety")
        _, previous = self.request(base + "/ask/confirm", {"fields":old_fields, "query":"old search terms"})
        stored = lifecycle.project_dir(self.store, project["id"]) / "know-job.json"
        write_json(stored, {**know_job.IDLE, "status":"stopped", "review_id":previous["review_id"]})
        self.assertEqual(previous["ask_correction"]["fields"]["exposure"], "sleep restriction, caffeine")
        self.assertEqual(previous["ask_correction"]["fields"]["outcomes"], "anxiety")
        self.assertEqual(self.request(base)[1]["query"], "old search terms")
        payload = {**previous["ask_correction"], "review_id":previous["review_id"]}
        def empty_search(store, project, folder):
            review = store.root / "review-plans" / project["review_id"]
            write_json(review / "pubmed.json", {"query": project["query"], "records": []})
            write_json(folder / "know-sources.json", {key: {"matches": []} for key in ("geo", "openml", "trials")})
            return {}

        with patch.object(know_job, "_collect", side_effect=empty_search) as collect:
            status, job = self.request(base + "/ask/rerun", payload)
            self.assertEqual(status, 202)
            self.assertEqual(job["status"], "running")
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and self.request(base + "/know")[1]["status"] in know_job.ACTIVE:
                time.sleep(.01)
            self.assertEqual(self.request(base + "/know")[1]["status"], "done")
            collect.assert_called_once()
        active = self.request(base)[1]
        self.assertNotIn("ask_correction", active)
        self.assertEqual(active["search_history"][0]["query"], "old search terms")
        self.assertEqual(active["question_structured"]["outcomes"], "anxiety")
        self.assertEqual(read_json(stored)["status"], "stopped")
        prior_url = "/api/research/review-plans/" + previous["review_id"] + "/pubmed"
        self.assertEqual(self.request(prior_url)[1]["query"], "old search terms")
        self.assertEqual(self.request(prior_url, {})[0], 400)

    def _full_text_review(self):
        base = self.project()
        _, project = self.request(base + "/ask/confirm", {"fields": self.fields, "query": "sleep AND memory"})
        review = self.store.root / "review-plans" / project["review_id"]
        folder = lifecycle.evidence_dir(self.store, project)
        papers, decisions, extractions = [], {}, []
        readings = [("10", "Circulation", ""), ("11", "Cardiac output", ""),
                    ("20", "Diastolic blood pressure", "Day 14"), ("30", "Circulation", "Day 7")]
        for pmid, outcome, visit in readings:
            abstract = f"The study assessed {outcome} in mice."
            paper = {"pmid": pmid, "digest": pmid + "-v1", "title": "Mouse study " + pmid, "author": "A",
                     "date": "2020", "journal": "Journal", "abstract": [abstract]}
            papers.append(paper)
            decisions[pmid] = {"status": "included", "reason": "Matches criteria.", "by": openai_review.by("test"),
                               "producer": "EvoLab screening", "version": screening.VERSION, "digest": paper["digest"],
                               "design": "animal study", "population": "animal"}
            finding = {"species": "mouse", "cell_system": "", "endpoint": outcome, "intervention": "Combined treatment",
                       "comparator": "Model group", "time_point": visit, "direction": "unclear", "quote": abstract}
            extractions.append({**paper, "abstract": abstract, "species": "mouse", "findings": [finding], "confidence": "high",
                                "status": "extracted", "producer": "EvoLab extraction", "by": openai_review.by("test")})
        write_json(review / "pubmed.json", {"query": project["query"], "searched_at": "2020-01-01",
                                           "translation": project["query"], "records": papers})
        write_json(review / "screening.json", {"query": project["query"], "decisions": decisions})
        write_json(folder / "evidence.json", {"rows": extractions})
        return base, project["review_id"], review

    def _full_text_target(self, base, visit):
        status, review = self.request(base + "/gap")
        self.assertEqual(status, 200)
        endpoint = "Diastolic blood pressure"
        matrix = review["matrix"]
        row = next(row for row in matrix["rows"] if row["time_point"] == visit)
        return review["untested"], row["cells"][matrix["columns"].index(endpoint)]

    def test_extract_sample_size_from_the_same_included_full_text(self):
        from evolab import ai_gateway

        base, review_id, _ = self._full_text_review()
        route = base + "/evidence/full-text"
        data = {"review_id":review_id, "pmid":"10", "digest":"10-v1"}
        source = "We included 24 mice. Animals in the vehicle group (n=12) received saline."
        def open_article(ctx, pmid, *, measurement):
            self.assertEqual((ctx.project["id"], pmid, measurement), (base[1:], "10", True))
            self.assertTrue(ai_gateway.current_scope().literature_search)
            return "PMC101", [{"location":"Background", "text":"Another study included 80 mice.", "cells":[]},
                              {"location":"Methods / Animals", "text":source,
                               "cells":[{"location":"Table 1, row 2, column 3 / N / Treated", "text":"12"}]}]
        with patch("evolab.agents.literature.article_sections", side_effect=open_article) as fetch:
            for invalid in ({"review_id":"old"}, {"digest":"revised"}, {"pmid":"19"}):
                self.assertEqual(self.request(route, {**data, **invalid})[0], 400)
            fetch.assert_not_called()
            status, result = self.request(route, data)
            self.assertEqual(status, 200, result)
            self.assertEqual(result, {"pmcid":"PMC101", "passages":[
                {"location":"Methods / Animals", "quote":"We included 24 mice.", "value":"24"},
                {"location":"Methods / Animals", "quote":"Animals in the vehicle group (n=12) received saline.", "value":"12"},
                {"location":"Methods / Animals / Table 1, row 2, column 3 / N / Treated", "quote":"12", "value":"12"}]})
            self.assertEqual(self.request(route, data), (200, result))
            fetch.assert_called_once()
        saved = next(r for r in self.request(base + "/evidence")[1] if r["pmid"] == data["pmid"])
        self.assertIsNone(saved.get("n"))
        self.assertEqual(saved["full_text_sample"], result)

    def test_full_text_receipt_resolves_untimed_gap_without_changing_abstract_extraction(self):
        base, review_id, _ = self._full_text_review()
        untested, cell = self._full_text_target(base, "")
        gap = next(item for item in untested if item["endpoint"] == "Diastolic blood pressure" and not item["time_point"])
        route = base + "/gap/full-text"
        abstract_evidence = self.request(base + "/evidence")[1]
        data = {"gap": gap, "review_id": review_id, "pmid": "10", "locator": "Figure 3F", "timing": "unclear",
                "note": "The Methods and figure give different assessment times."}
        status, record = self.request(route, data)
        self.assertEqual(status, 200)
        self.assertEqual({key: record[key] for key in ("pmid", "locator", "timing", "note")},
                         {key: data[key] for key in ("pmid", "locator", "timing", "note")})
        self.assertEqual(record["by"], "Researcher full-text citation")
        self.assertEqual(record["digest"], "10-v1")
        self.assertFalse(record["time_point"])
        self.assertEqual(self.request(route, data), (200, record))
        untested, after = self._full_text_target(base, "")
        self.assertNotIn(gap, untested)
        self.assertTrue(after["gap_resolved"])
        self.assertEqual(after["full_text"], [record])
        self.assertEqual(after["review"]["plan_id"], cell["review"]["plan_id"])
        self.assertEqual(self.request(base + "/gap/phrase", {"gap": gap})[0], 400)
        self.assertEqual(self.request(base + "/evidence")[1], abstract_evidence)

    def test_full_text_save_rejects_stale_review_and_unrelated_paper(self):
        base, review_id, review = self._full_text_review()
        untested, _ = self._full_text_target(base, "")
        gap = next(item for item in untested if item["endpoint"] == "Diastolic blood pressure" and not item["time_point"])
        route = base + "/gap/full-text"
        data = {"gap": gap, "review_id": review_id, "pmid": "10", "locator": "Figure 3F", "timing": "unclear"}
        for invalid in ({**data, "review_id": "old"}, {**data, "pmid": "999"}, {**data, "pmid": "30"},
                        {**data, "locator": " "}, {**data, "timing": "unknown"}, {**data, "timing": "confirmed"},
                        {**data, "gap": {**gap, "endpoint": "Invented outcome"}}):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.request(route, invalid)[0], 400)
        _, after_failed = self._full_text_target(base, "")
        self.assertFalse(after_failed.get("full_text"))
        self.assertEqual(self.request(route, data)[0], 200)
        # A PubMed revision invalidates the saved source, while a second paper keeps the comparison in the matrix.
        snapshot = read_json(review / "pubmed.json")
        next(paper for paper in snapshot["records"] if paper["pmid"] == "10")["digest"] = "10-v2"
        write_json(review / "pubmed.json", snapshot)
        untested, after_revision = self._full_text_target(base, "")
        self.assertIn(gap, untested)
        self.assertFalse(after_revision.get("full_text"))

    def test_full_text_receipt_needs_matching_confirmed_time_for_an_exact_visit(self):
        base, review_id, _ = self._full_text_review()
        untested, _ = self._full_text_target(base, "Day 7")
        gap = next(item for item in untested if item["endpoint"] == "Diastolic blood pressure" and item["time_point"] == "Day 7")
        route = base + "/gap/full-text"
        data = {"gap": gap, "review_id": review_id, "pmid": "20", "locator": "Figure 4B"}
        for timing in ({"timing": "unclear"}, {"timing": "confirmed", "time_point": "Day 9"}):
            with self.subTest(timing=timing):
                status, saved = self.request(route, {**data, **timing})
                self.assertEqual(status, 200)
                untested, after = self._full_text_target(base, "Day 7")
                self.assertIn(gap, untested)
                self.assertFalse(after.get("gap_resolved"))
                self.assertEqual(after["full_text"], [saved])
        status, confirmed = self.request(route, {**data, "timing": "confirmed", "time_point": "day 7"})
        self.assertEqual(status, 200)
        untested, after = self._full_text_target(base, "Day 7")
        self.assertNotIn(gap, untested)
        self.assertTrue(after["gap_resolved"])
        self.assertEqual(after["full_text"], [confirmed])

    def test_gap_to_locked_design_and_seeded_cohort_download(self):
        base = self.project()
        _, project = self.request(base + "/ask/confirm", {"fields": self.fields, "query": "sleep AND memory"})
        folder = lifecycle.project_dir(self.store, project["id"])
        review = self.store.root / "review-plans" / project["review_id"]
        papers, decisions, extractions = [], {}, []
        for pmid, outcome, visit in [("10", "Recall score", "Day 14"), ("20", "Attention score", "Day 28")]:
            paper = {"pmid": pmid, "digest": pmid + "-v1", "title": "Mouse study " + pmid, "author": "A", "date": "2020",
                     "journal": "Journal", "abstract": ["A mouse study of sleep and memory."]}
            papers.append(paper)
            decisions[pmid] = {"status":"included", "reason":"Matches criteria.", "by":openai_review.by("test"),
                               "producer":"EvoLab screening", "version":screening.VERSION, "digest":paper["digest"],
                               "design":"animal study", "population":"animal"}
            finding = {"species":"mouse", "cell_system":"", "endpoint":outcome, "intervention":"Exposure",
                       "comparator":"Control", "time_point":visit, "direction":"increase", "quote":"The score increased."}
            extractions.append({**paper, "species":"mouse", "findings":[finding], "confidence":"high", "status":"extracted",
                                "producer":"EvoLab extraction", "by":openai_review.by("test")})
        write_json(review / "pubmed.json", {"query":project["query"], "searched_at":"2020-01-01",
                                           "translation":project["query"], "records":papers})
        write_json(review / "screening.json", {"query":project["query"], "decisions":decisions})
        write_json(folder / "evidence.json", {"rows":extractions})
        write_json(folder / "know-job.json", {"status":"done", "step":"Complete", "total":2, "screening_version":screening.VERSION})
        lifecycle.update_stage(self.store, project["id"], "know", {"status":"done", "summary":"Evidence ready."})
        matrix = self.request(base + "/gap")[1]["matrix"]
        row = next(r for r in matrix["rows"] if r["time_point"] == "Day 28")
        gap = row["cells"][matrix["columns"].index("Recall score")]["review"]
        choices = [{"strategy":s, "pmids":gap["related_pmids"]} for s in ["parallel","replication"]]
        with patch.object(experiment_design, "DESIGN_SEND", return_value=answer({"proposals":choices})):
            status, _ = self.request(base + "/design/propose", {"revision":0, "plan_id":gap["plan_id"]})
            self.assertEqual(status, 202)
            limit = time.monotonic() + 3
            while time.monotonic() < limit and self.request(base + "/design/job")[1]["status"] == "running":
                time.sleep(.01)
            self.assertEqual(self.request(base + "/design/job")[1]["status"], "done")
        state = self.request(base + "/design")[1]
        self.assertEqual(state["draft"]["by"], "Drafted by AI · check before relying")
        edited = {**state["draft"], "title":"Validated planning example", "primary_outcome":"Recall score"}
        planning = {"mode":"manual", "means":[0,.5], "sds":[1,1], "source":"Test assumptions",
                    "target_power":.8, "attrition":0, "unpowered_n":8}
        self.assertEqual(self.request(base + "/design/power", {"design":edited, "power_inputs":
                         {**planning, "means":[0,.5,1]}})[0], 400)
        _, state = self.request(base + "/design/save", {"revision":state["revision"], "design":edited,
                                "power_inputs":planning})
        self.assertEqual(state["draft"]["n_per_group"], 64)
        _, state = self.request(base + "/design/lock", {"revision":state["revision"], "design":state["draft"]})
        locked = state["versions"][-1]
        params = {"fingerprint":locked["fingerprint"], "endpoint":"Recall score", "day":28, "n":4, "seed":67}
        self.assertEqual(self.request(base + "/evo")[1]["next"]["stage"], "simulate")
        pure = self.request(base + "/simulate/what-if", params)[1]
        status, evo = self.request(base + "/simulate/what-if", {**params, "via":"evo"})
        self.assertEqual(status, 200)
        self.assertEqual(evo["prediction"], pure["prediction"])
        self.assertEqual(evo["message"], pure["prediction"]["reason"])
        self.assertIsNone(evo["prediction"]["effect"])
        self.assertEqual(evo["notebook_entry"]["data_kind"], "SIMULATED – virtual mouse")
        self.assertEqual(evo["notebook_entry"]["tool"], "Virtual mouse what-if")
        self.assertFalse((folder / "simulations").exists())
        self.assertNotIn("last_simulation", self.request(base)[1])
        _, empty = self.request(base + "/simulate/run", params)
        self.assertEqual(empty["cohort_count"], 0)
        self.assertEqual(empty["cohort_preview"], [])
        self.assertEqual(self.request(base + "/simulate/cohort/" + empty["id"], attachment=True)[0], 404)
        for i, pmid in enumerate(["10","20"]):
            measurement = {"record_type":"arms", "pmid":pmid, "locator":"Supplemental table A", "endpoint":"Recall score",
                           "species":"mouse", "day":28, "exposure":"Exposure", "comparator":"Control",
                           "dose_status":"not applicable", "unit":"points", "control_mean":50, "control_sd":3,
                           "control_n":10, "treated_mean":54 + i, "treated_sd":4, "treated_n":9}
            self.assertEqual(self.request(base + "/simulate/measurement", measurement)[0], 200)
        status, summary = self.request(base + "/findings")
        self.assertEqual(status, 200)
        self.assertEqual(summary["publication_count"], 2)
        self.assertEqual(summary["finding"]["kind"], "published_measurement")
        self.assertEqual(summary["finding"]["pmid"], "10")
        self.assertEqual(summary["finding"]["locator"], "Supplemental table A")
        self.assertIsNone(summary["comparison"])
        _, forecast = self.request(base + "/simulate/what-if", {**params, "via":"evo"})
        self.assertEqual(forecast["prediction"]["status"], "predicted")
        self.assertEqual(forecast["prediction"]["studies"], ["10", "20"])
        self.assertIn("95% prediction interval", forecast["message"])
        self.assertIn("hippo", self.request(base + "/evo")[1]["notebook"][0]["by"])
        self.assertEqual(self.request(base + "/simulate")[1]["last_run"]["id"], empty["id"])
        for mode in ("forecast", "conservative"):
            status, calc = self.request(base + "/design/power", {"design":edited, "power_inputs":{**planning, "mode":mode}})
            if mode == "forecast":
                self.assertEqual(status, 200, calc)
                self.assertIn("10, 20", calc["source"])
            else:
                self.assertEqual(status, 400)
                self.assertIn("includes zero", calc["error"])
        downloads = []
        for _ in range(2):
            status, run = self.request(base + "/simulate/run", params)
            self.assertEqual(status, 200)
            self.assertEqual(run["cohort_count"], 8, run["cohort_message"])
            self.assertIn("conditional chance", run["power"]["message"])
            self.assertEqual(self.request(base + "/simulate")[1]["last_run"]["id"], run["id"])
            status, headers, content = self.request(base + "/simulate/cohort/" + run["id"], attachment=True)
            self.assertEqual(status, 200)
            self.assertIn("SIMULATED-virtual-mouse-", headers)
            downloads.append(content)
        self.assertEqual(downloads[0], downloads[1])
        animals = list(csv.DictReader(io.StringIO(downloads[0].decode())))
        self.assertEqual({a["group"] for a in animals}, {"Control","Exposure"})
        self.assertTrue(all(a["data_kind"] == "SIMULATED – virtual mouse" for a in animals))
        self.assertEqual(len({a["animal_id"] for a in animals}), 8)
        expected = [{"group": a["group"], "value": float(a["Recall score"])} for a in animals]
        self.assertEqual(run["cohort_preview"], expected)
        self.assertEqual(self.request(base + "/simulate")[1]["last_run"]["cohort_preview"], expected)
        # Runs saved before playback was introduced keep their original seeded CSV.
        path = folder / "simulations" / (run["id"] + ".json")
        del run["cohort_preview"]
        write_json(path, run)
        self.assertEqual(self.request(base + "/simulate")[1]["last_run"]["cohort_preview"], expected)
        self.assertEqual(self.request(base)[1]["stages"]["simulate"]["status"], "done")
        changed = {**locked["design"], "age":"Older animals"}
        self.request(base + "/design/lock", {"revision":state["revision"], "design":changed, "reason":"Change age stratum"})
        self.assertIsNone(self.request(base + "/simulate")[1]["last_run"])
        self.assertEqual(self.request(base + "/simulate/run", params)[0], 400)

    def test_playback_limits_each_group_and_preserves_csv_escaped_names(self):
        run = {"control": "=Group", "predictions": {"'=Group": {}}, "endpoint": "@Outcome", "n": 15}
        rows = [{"animal_id": f"SIM-{index}-{i}", "group": group, "@Outcome": float(index*100+i)}
                for index, group in enumerate(["=Group", "'=Group"], 1) for i in range(1, 16)]
        csv_rows = csv.DictReader(io.StringIO(design_workflow._csv_bytes(rows).decode()))
        preview = design_workflow._cohort_preview(csv_rows, run, from_csv=True)
        self.assertEqual(preview, [{"group": row["group"], "value": row["@Outcome"]}
                                  for row in rows[:12] + rows[15:27]])

    def test_screening_exception_follows_the_paper_through_http_views(self):
        base = self.project()
        _, project = self.request(base + "/ask/confirm", {"fields": self.fields, "query": "memory AND sleep"})
        review_folder = self.store.root / "review-plans" / project["review_id"]
        project_folder = lifecycle.project_dir(self.store, project["id"])
        record = {"pmid": "27", "digest": "rat-digest", "title": "Sleep and recall in rats",
                  "author": "Author", "date": "2020", "journal": "Journal", "abstract": ["Rats completed a recall task."]}
        decision = {"status": "excluded", "reason": "The study concerns rats.", "by": openai_review.by("test"),
                    "producer": "EvoLab screening", "version": screening.VERSION, "digest": record["digest"],
                    "design": "animal study", "population": "animal"}
        write_json(review_folder / "pubmed.json", {"query": project["query"], "searched_at": "2020-01-01",
                                                   "translation": project["query"], "records": [record]})
        write_json(review_folder / "screening.json", {"query": project["query"], "decisions": {"27": decision}})
        # A prior cached extraction is visible only while the current decision includes its paper.
        row = {**record, "species": "rat", "findings": [], "confidence": "high", "status": "extracted",
               "producer": "EvoLab extraction", "by": openai_review.by("test")}
        write_json(project_folder / "evidence.json", {"rows": [row]})
        path = base + "/screening/27"
        change = {"include": True, "digest": record["digest"], "note": "Include as rat evidence."}
        self.assertEqual(self.request(base + "/evidence")[1], [])
        self.assertEqual(self.request(path, change, origin="https://example.com")[0], 400)
        for patch_fields in ({"digest": "older"}, {"include": 1}):
            self.assertEqual(self.request(path, {**change, **patch_fields})[0], 400)
        self.assertEqual(self.request(base + "/screening/99", change)[0], 400)
        self.assertEqual(self.request(path, change)[0], 200)
        result, = self.request(base + "/evidence")[1]
        self.assertEqual(result["species"], "rat")
        self.assertEqual(result["screening_exception"], {"by": screening.RESEARCHER_BY,
                         "reason": "Include as rat evidence.", "original_status": "excluded"})
        flags = self.request(base + "/gap")[1]["reviewer"]
        self.assertTrue(any(f["code"] == "screening-exceptions" and "27" in f["message"] for f in flags))
        self.assertEqual(self.request(path, {**change, "include": False})[0], 200)
        self.assertEqual(self.request(base + "/evidence")[1], [])
        self.assertFalse(any(f["code"] == "screening-exceptions" for f in self.request(base + "/gap")[1]["reviewer"]))

    def test_reading_plan_checkmarks_follow_the_comparison_and_sources(self):
        base, other_project = self.project(), self.project()
        contexts, sources = ["morning", "evening"], ["123"]

        def map_for_project(*args, **kwargs):
            return {"matrix": {"columns": ["recall"], "rows": [
                {"time_point": time, "cells": [{"review": {"priority": "check", "reason": "Read the paper.",
                 "steps": ["Read the cited paper.", "Check other terms."], "related_pmids": list(sources)}}]}
                for time in contexts]}}

        with patch("evolab.evidence.gap_map", side_effect=map_for_project), \
                patch("evolab.know_job.status", return_value={"status": "done"}) as status:
            route = base + "/gap"
            def read(project=base):
                rows = self.request(project + "/gap")[1]["matrix"]["rows"]
                return next(row for row in rows if row["time_point"] == "morning")["cells"][0]["review"]

            plan_id = read()["plan_id"]
            step = {"plan_id": plan_id, "step": 0, "checked": True}
            self.assertEqual(self.request(route + "/plan", step), (200, {"plan_id": plan_id, "completed": [0]}))
            self.assertEqual(self.request(route + "/plan", step)[1]["completed"], [0])
            contexts.reverse()
            self.assertEqual(read()["completed"], [0])
            self.assertEqual(read(other_project)["completed"], [])
            self.assertEqual(self.request(route + "/plan", {**step, "step": 1})[1]["completed"], [0, 1])
            self.assertEqual(self.request(route + "/plan", {**step, "checked": False})[1]["completed"], [1])
            for fields in ({"step": -1}, {"step": 2}, {"step": True}, {"checked": "yes"}):
                self.assertEqual(self.request(route + "/plan", {**step, **fields})[0], 400)
            status.return_value = {"status": "running"}
            self.assertEqual(self.request(route + "/plan", step)[0], 400)
            status.return_value = {"status": "done"}
            sources.append("456")
            self.assertEqual(read()["completed"], [])
            self.assertEqual(self.request(route + "/plan", step)[0], 400)

    def test_ai_outage_is_recoverable_without_losing_project(self):
        base = self.project()
        with patch.object(lifecycle, "ASK_SEND", side_effect=OSError("unavailable")):
            result = self.request(base + "/ask/draft", {})[1]
            self.assertTrue(result["reason"])
            self.assertFalse(any(result["fields"].values()))
        with patch.object(lifecycle, "ASK_SEND", return_value=answer({"wrong": 1})):
            self.assertTrue(self.request(base + "/ask/draft", {})[1]["reason"])
        with patch.object(lifecycle, "ASK_SEND", return_value=answer(self.fields)):
            self.assertEqual(self.request(base + "/ask/draft", {})[1]["by"], "Drafted by AI · check before relying")

    def test_clinical_http_lock_and_amendment_recheck_know_rate_sources(self):
        from test_clinical_design import PROTOCOL
        from test_clinical_power import OTHER_PASSAGE, PAPER, PASSAGE

        status, project = self.request(data={"question": "Is an admission marker associated with transfer?",
                                             "study_type": "clinical_retrospective"})
        self.assertEqual(status, 201, project)
        base = "/" + project["id"]
        fields = dict.fromkeys(lifecycle.FIELDS, "")
        fields.update(population="Adults", exposure="Admission marker", outcomes="Critical care transfer")
        status, project = self.request(base + "/ask/confirm", {"fields": fields, "query": "admission marker"})
        self.assertEqual(status, 200, project)
        lifecycle.update_stage(self.store, project["id"], "know", {"status": "needs attention", "summary": "Partial review."})
        folder = lifecycle.evidence_dir(self.store, project)
        review = self.store.root / "review-plans" / project["review_id"]

        def refresh_paper(digest):
            pmid = PAPER["pmid"]
            abstract = PASSAGE + " " + OTHER_PASSAGE
            paper = {"pmid": pmid, "digest": digest, "title": PAPER["title"], "journal": "Test journal",
                     "date": "2020", "author": "Example", "abstract": [abstract]}
            decision = {"status": "included", "digest": digest, "by": openai_review.by("test"),
                        "producer": "EvoLab screening", "version": screening.VERSION}
            extraction = {**paper, "abstract": abstract, "status": "extracted", "species": "human",
                          "producer": "EvoLab extraction", "by": openai_review.by("test"),
                          "key_numbers": [PASSAGE, OTHER_PASSAGE], "findings": []}
            write_json(review / "pubmed.json", {"query": project["query"], "translation": project["query"],
                                               "searched_at": "2020-01-01", "records": [paper]})
            write_json(review / "screening.json", {"query": project["query"], "decisions": {pmid: decision}})
            write_json(folder / "evidence.json", {"rows": [extraction]})

        def estimate(digest):
            inputs = {"method": "two_proportions", "alpha": .05, "power": .8, "rate_a": .87}
            for group, passage, events in (("a", PASSAGE, 12), ("b", OTHER_PASSAGE, 18)):
                inputs["source_" + group] = {"kind": "know", "pmid": PAPER["pmid"], "digest": digest,
                    "passage": passage, "events": events, "total": 60,
                    "applicability": "The passage reports the outcome in the corresponding group."}
            status, calculation = self.request(base + "/design/power", inputs)
            self.assertEqual(status, 200, calculation)
            self.assertEqual(calculation["rates"], {"a": .2, "b": .3})
            self.assertEqual((calculation["n_per_group"], calculation["n_total"]), (294, 588))
            return calculation

        def edit(state):
            return {key: state[key] for key in ("revision", "review_id", "question_fingerprint")}

        refresh_paper("published-v1")
        state = self.request(base + "/design")[1]
        self.assertEqual(state["power_sources"], [{**PAPER, "digest": "published-v1"}])
        first = estimate("published-v1")
        route = base + "/design/lock"
        status, locked = self.request(route, {**edit(state), "protocol": PROTOCOL, "power_inputs": first["inputs"]})
        self.assertEqual(status, 200, locked)
        v1, = locked["versions"]
        self.assertEqual(v1["power"], first)
        self.assertEqual(v1["know_status"], "needs attention")
        self.assertEqual(self.request(base)[1]["stages"]["design"]["status"], "done")

        refresh_paper("published-v2")
        change = {"protocol": {**PROTOCOL, "confounders": "Age, baseline severity and admission year."},
                  "reason": "Include the planned calendar-year adjustment."}
        status, error = self.request(route, {**edit(locked), **change, "power_inputs": first["inputs"]})
        self.assertEqual(status, 400, error)
        self.assertIn("current published rate", error["error"])
        current = self.request(base + "/design")[1]
        self.assertEqual(edit(current), edit(locked))
        self.assertEqual(current["versions"], [v1])

        refreshed = estimate("published-v2")
        status, draft = self.request(base + "/design/save", {**edit(current), **change, "power_inputs": refreshed["inputs"]})
        self.assertEqual(status, 200, draft)
        self.assertEqual(draft["versions"], [v1])
        self.assertEqual(draft["draft"]["power"], refreshed)
        status, error = self.request(route, {**edit(current), **change, "power_inputs": refreshed["inputs"]})
        self.assertEqual(status, 400, error)
        self.assertIn("protocol changed", error["error"])
        status, amended = self.request(route, {**edit(draft), **change, "power_inputs": refreshed["inputs"]})
        self.assertEqual(status, 200, amended)
        prior, v2 = amended["versions"]
        self.assertEqual(prior, v1)
        self.assertEqual((v2["parent"], v2["reason"], v2["power"]), (v1["fingerprint"], change["reason"], refreshed))
        self.assertEqual(self.request(base + "/design")[1]["versions"], [v1, v2])


class OpenAIReviewTests(unittest.TestCase):
    def test_responses_schema_provider_and_provenance(self):
        def transport(method, url, body, timeout):
            self.assertEqual(url, "https://api.openai.com/v1/responses")
            self.assertEqual(method, "POST")
            self.assertIs(body["store"], False)
            self.assertEqual(body["model"], "custom-model")
            fmt = body["text"]["format"]
            self.assertEqual(fmt["type"], "json_schema")
            self.assertIs(fmt["strict"], True)
            self.assertIs(fmt["schema"]["additionalProperties"], False)
            self.assertIn('<EVOLAB_DATA class="user_text">\nquestion\n</EVOLAB_DATA>', body["input"])
            return answer({"label": "reported"}, model="actual-model")
        with patch.dict(os.environ, EVOLAB_OPENAI_MODEL="custom-model"):
            self.assertEqual(openai_review.ask([{"class": "user_text", "text": "question"}],
                                              {"type": "object", "properties": {"label": {"type": "string"}}, "required": ["label"]},
                                              transport, purpose="Structure question"),
                             ({"label": "reported"}, "actual-model"))

    def test_invalid_incomplete_refused_or_unattributed_output(self):
        for response in ([], {}, {"status": "incomplete"}, answer([], "x"),
                         answer({}, "not a model)"), answer({}, ""), {"status": "completed", "model": "x",
                         "output": [{"type": "message", "content": [{"type": "refusal"}]}]}):
            with self.subTest(response=response), self.assertRaises(ValueError):
                openai_review.ask([{"class": "user_text", "text": "q"}], lifecycle.FIELD_SCHEMA,
                                  lambda *args: response, purpose="Structure question")

    def test_credentials_are_read_only_from_environment(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, OPENAI_API_KEY="", EVOLAB_AI_PROVIDER="openai"):
            path = Path(folder) / ".env.local"
            path.write_text('OPENAI_API_KEY="test-only"\n')
            with chdir(folder):
                self.assertFalse(openai_review.ai_gateway.status()["available"])
                with patch.dict(os.environ, OPENAI_API_KEY="environment-key"):
                    self.assertTrue(openai_review.ai_gateway.status()["available"])
