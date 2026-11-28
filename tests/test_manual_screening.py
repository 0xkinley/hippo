import json
import os
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from evolab import ai_gateway, evidence, know_job, lifecycle, pubmed_review, review_plan, screening
from evolab.storage import Store, write_json


class ManualScreeningTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"EVOLAB_AI_PROVIDER": "off"}, clear=True))
        self.provider = self.enterContext(patch.object(ai_gateway, "_transport",
                                                      side_effect=AssertionError("Unexpected AI call")))
        self.enterContext(patch("socket.socket", side_effect=AssertionError("Unexpected socket")))
        self.server_papers = [
            {"pmid": str(n), "digest": f"saved-{n}", "title": f"Study {n}", "journal": "Fixture",
             "date": "2025", "author": "Example", "abstract": ["Mouse size increased after light exposure."]}
            for n in (1, 2)]

    def save_search(self, review_id):
        plan = review_plan.load(self.store, review_id)
        write_json(self.store.root / "review-plans" / review_id / "pubmed.json", {
            "query": plan["terms"], "records": self.server_papers, "searched_at": "2025-02-01", "translation": ""})

    def job(self, project):
        know_job.start(self.store, project["id"])
        timeout = time.monotonic() + 5
        while time.monotonic() < timeout:
            state = know_job.status(self.store, project["id"])
            if state["status"] not in know_job.ACTIVE:
                return state
            threading.Event().wait(.01)
        self.fail("Evidence job did not finish")

    def test_known_search_can_complete_by_manual_screening_and_checked_source_extraction(self):
        project = lifecycle.create(self.store, "How does light exposure affect mice?")
        project = lifecycle.confirm(self.store, project["id"], {"query": "light AND mice",
            "fields": {**dict.fromkeys(lifecycle.FIELDS, ""), "exposure": "light", "species": "mouse"}})
        self.enterContext(ai_gateway.scope(self.store.root, project["id"], "researcher"))
        rid = project["review_id"]
        self.save_search(rid)
        self.enterContext(patch.object(know_job.trial_results, "find_trials", return_value={"terms": "light", "trials": []}))
        self.enterContext(patch.object(know_job.geo_search, "search", return_value={"terms": "light", "total": 0, "matches": []}))
        first = self.job(project)
        self.assertEqual(first["status"], "needs attention")
        view = pubmed_review.view(self.store, rid)
        self.assertEqual(view["counts"]["pending"], 2)
        self.assertIn("turned off", view["screening_notice"])
        self.assertTrue(all(paper["manual_screening"] and paper["abstract"] for paper in view["rows"]))
        self.assertEqual(view["summary"], [])

        def decide(pmid, status, digest=None):
            return know_job.set_inclusion(self.store, project["id"], pmid, expected_review=rid,
                                          digest=digest or f"saved-{pmid}", manual_status=status, previous_status="pending")

        with self.assertRaisesRegex(ValueError, "changed"):
            decide("1", "included", "outdated")
        decide("1", "included")
        decide("2", "excluded")
        folder = lifecycle.evidence_dir(self.store, project)
        initial, = evidence.load_rows(folder)
        self.assertFalse(evidence.usable(initial))
        self.assertFalse(initial["findings"])
        view = pubmed_review.view(self.store, rid)
        self.assertEqual(view["counts"], {"included": 1, "excluded": 1, "pending": 0, "uncertain": 0})
        self.assertEqual(view["screened_by"], ["Screened by researcher"])
        evidence.correct(folder, "1", {"species": "mouse", "findings": [{"species": "mouse", "cell_system": "",
            "endpoint": "size", "time_point": "", "intervention": "light", "comparator": "", "direction": "increase",
            "quote": self.server_papers[0]["abstract"][0]}]}, expected_digest="saved-1")
        self.assertEqual(self.job(project)["status"], "done")
        checked, = evidence.load_rows(folder)
        self.assertTrue(evidence.usable(checked))
        self.assertEqual(checked["producer"], "hippo researcher edit")
        self.provider.assert_not_called()

    def test_failed_resynthesis_preserves_current_summary_and_invalidates_it_after_a_decision_or_source_change(self):
        rid = review_plan.draft(self.store, {"question": "How does light affect speed?"})["id"]
        self.save_search(rid)
        for pmid, status in (("1", "included"), ("2", "excluded")):
            screening.manual_decision(self.store, rid, pmid, digest=f"saved-{pmid}", status=status, previous_status="pending")

        def generate():
            reply = {"points": [{"title": "Source", "text": "Check the abstract.", "pmids": ["1"]}], "gaps": ["Unknown effect."]}
            with patch.dict(os.environ, {"EVOLAB_AI_PROVIDER": "openai"}):
                screening.run(self.store, rid, send=lambda *_: {"message": {"content": json.dumps(reply)}})

        generate()
        saved = pubmed_review.view(self.store, rid)
        screening.run(self.store, rid)
        current = pubmed_review.view(self.store, rid)
        for key in ("summary", "gaps", "summary_by"):
            self.assertTrue(saved[key])
            self.assertEqual(current[key], saved[key])
        self.assertIn("turned off", current["screening_notice"])

        screening.manual_decision(self.store, rid, "2", digest="saved-2", status="included", previous_status="excluded")
        for key in ("summary", "gaps", "summary_by"):
            self.assertFalse(pubmed_review.view(self.store, rid)[key])
        generate()
        self.server_papers[0]["digest"] = "updated-source"
        self.save_search(rid)
        screening.run(self.store, rid)
        stale = pubmed_review.view(self.store, rid)
        self.assertEqual(stale["counts"]["pending"], 1)
        for key in ("summary", "gaps", "summary_by"):
            self.assertFalse(stale[key])

    def test_partial_synthesis_cites_only_supplied_records_and_omits_review_wide_gaps(self):
        rid = review_plan.draft(self.store, {"question": "How does light affect speed?"})["id"]
        self.server_papers = [{**self.server_papers[0], "pmid": str(i), "digest": f"saved-{i}",
                               "title": f"PUBLIC_TITLE_{i:02}"} for i in range(1, 24)]
        self.save_search(rid)
        for paper in self.server_papers:
            screening.manual_decision(self.store, rid, paper["pmid"], digest=paper["digest"], status="included",
                                      previous_status="pending")

        def summarize(method, url, body, timeout):
            prompt = body["messages"][-1]["content"]
            self.assertIn("PUBLIC_TITLE_20", prompt)
            self.assertNotIn("PUBLIC_TITLE_21", prompt)
            reply = {"points": [{"title": "Supplied record", "text": "Check this paper.", "pmids": ["20"]},
                                {"title": "Unsupplied record", "text": "Unsupported claim.", "pmids": ["20", "21"]}],
                     "gaps": ["A review-wide statement based on missing papers."]}
            return {"message": {"content": json.dumps(reply)}}

        with patch.dict(os.environ, {"EVOLAB_AI_PROVIDER": "openai"}):
            screening.run(self.store, rid, send=summarize)
        view = pubmed_review.view(self.store, rid)
        self.assertIn("20 of 23 included papers", view["summary_by"])
        self.assertEqual([p["pmids"] for p in view["summary"]], [["20"]])
        self.assertEqual(view["gaps"], [])

    def test_standalone_privacy_flag_leaves_one_paper_editable_and_defers_summary(self):
        rid = review_plan.draft(self.store, {"question": "Is light relevant to speed?"})["id"]
        self.server_papers[0]["abstract"].append("Contact reader@example.com.")
        self.save_search(rid)
        reply = {"status": "excluded", "reason": "Different outcome.", "design": "animal study", "population": "animal"}
        with patch.dict(os.environ, {"EVOLAB_AI_PROVIDER": "openai"}):
            screening.run(self.store, rid, send=lambda *_: {"message": {"content": json.dumps(reply)}})
        view = pubmed_review.view(self.store, rid)
        first, second = view["rows"]
        self.assertEqual((first["status"], second["status"]), ("pending", "excluded"))
        self.assertTrue(first["manual_screening"])
        self.assertIn("privacy check", first["reason"])
        self.assertEqual(view["summary"], [])
        screening.manual_decision(self.store, rid, "1", digest=first["digest"], status="excluded", previous_status="pending")
        self.assertEqual(pubmed_review.view(self.store, rid)["screening_notice"], "")

    def test_standalone_cap_or_off_leaves_pending_citations_editable_and_summary_honest(self):
        plan = review_plan.draft(self.store, {"question": "Is light relevant to speed?"})
        rid = plan["id"]
        self.save_search(rid)
        self.enterContext(ai_gateway.scope(self.store.root, rid, "researcher", project_kind="review-plans"))
        with patch.dict(os.environ, {"EVOLAB_AI_PROVIDER": "openai", "OPENAI_API_KEY": "test-only",
                                     "EVOLAB_AI_DAILY_USD_PER_USER": "0.0000001"}):
            screening.run(self.store, rid)
        view = pubmed_review.view(self.store, rid)
        self.assertEqual(view["screening_notice"], ai_gateway.TASK_CAP_MESSAGE)
        self.assertEqual(view["summary"], [])
        self.assertEqual(view["counts"]["pending"], 2)
        for pmid, action in (("1", "included"), ("2", "uncertain")):
            screening.manual_decision(self.store, rid, pmid, digest=f"saved-{pmid}", status=action, previous_status="pending")
        # A later summary attempt must preserve the human decisions and never imply zero included papers.
        screening.run(self.store, rid)
        view = pubmed_review.view(self.store, rid)
        self.assertEqual((view["counts"]["included"], view["counts"]["uncertain"]), (1, 1))
        self.assertIn("turned off", view["screening_notice"])
        self.assertEqual(view["summary"], [])
        with self.assertRaisesRegex(ValueError, "changed"):
            screening.manual_decision(self.store, rid, "1", digest="saved-1", status="excluded", previous_status="pending")
        screening.manual_decision(self.store, rid, "1", digest="saved-1", status="pending", previous_status="included")
        self.assertEqual(pubmed_review.view(self.store, rid)["counts"]["pending"], 1)
        self.provider.assert_not_called()
