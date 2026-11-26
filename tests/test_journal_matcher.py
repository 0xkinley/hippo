from copy import deepcopy
import json
import os
import tempfile
import time
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

from evolab import ai_gateway, data_policy, egress, pubmed_review, request_jobs
from evolab.agents import evo, journals, runtime, validation
from evolab.agents.contracts import ToolContext
from evolab.storage import Store
from scripts import eval_journals as benchmark


class JournalMatcherTests(unittest.TestCase):
    def test_write_trigger_returns_the_shortlist_in_the_child_and_only_a_summary_to_evo(self):
        case = json.loads(benchmark.CASES.read_text())[0]
        replay = benchmark.Replay(case)
        parent_inputs = []
        finding = {"text": journals.FULL, "agent": journals.NAME, "receipts": ["r1"]}

        def transport(method, url, payload, timeout):
            if journals.SEARCH in {t["name"] for t in payload["tools"]}:
                return replay(method, url, payload, timeout)
            self.assertEqual(method, "POST")
            self.assertFalse(payload["store"])
            parent_inputs.append(payload["input"])
            report = {"headline": "Manuscript review", "findings": [finding], "conflicts": [], "proposals": [],
                      "next_action": "Review the findings and receipts in Write."}
            return {"status": "completed", "model": payload["model"], "usage": {"input_tokens": 450, "output_tokens": 90},
                    "output": [{"type": "message", "content": [{"type": "output_text", "text": json.dumps(report)}]}]}

        store = Store(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"EVOLAB_AI_PROVIDER": "openai"}, clear=True))
        self.enterContext(patch.object(egress, "open", side_effect=AssertionError("Unexpected network access")))
        self.enterContext(patch.object(pubmed_review, "_get", replay.lookup))
        project, draft = benchmark.seed(store, case, replay)
        self.enterContext(patch.object(evo, "AGENT_SEND", transport))
        self.enterContext(ai_gateway.scope(store.root, project["id"], "fixture", purposes={runtime.PURPOSE}, literature_search=True))
        start = evo.start(store, project, "fixture", {"page": "write", "trigger": "match_journals",
                                                     "draft_id": draft["id"], "revision": draft["revision"]})
        self.assertEqual("running", start["status"])
        run = runtime.load_run(store, project["id"], start["id"])
        deadline = time.monotonic() + 15
        while request_jobs.status(store, run["launch"]["job"])["status"] == "running" and time.monotonic() < deadline:
            time.sleep(.01)
        parent, = evo.feed(store, project)["runs"]
        child, = parent["children"]
        self.assertEqual((parent["status"], child["status"]), ("done", "done"), (parent["reason"], child["reason"]))
        self.assertEqual(parent["final_output"]["findings"], [finding])
        self.assertEqual(parent["receipts"][0]["id"], finding["receipts"][0])
        self.assertEqual(parent["receipts"][0]["value"]["run_id"], child["id"])
        self.assertEqual(child["spec"], journals.NAME)
        matches = child["final_output"]["journals"]
        self.assertEqual({m["pmid"] for m in matches}, set(case["expected_pmids"]))
        policy = next(m for m in matches if m["pmid"] == case["anchor"])
        self.assertEqual(policy["policy_url"], journals.APM)
        self.assertIn("200–450", policy["word_limit"])
        receipts = {r["id"]: r for r in child["receipts"]}
        for m in matches:
            receipt = receipts[m["receipts"][0]]
            self.assertEqual(receipt["tool"], journals.SEARCH)
            self.assertIn({k: v for k, v in m.items() if k != "receipts"}, receipt["value"]["candidates"])
        parent_input, = parent_inputs
        transfer, = [m["output"] for m in parent_input if m.get("type") == "function_call_output"]
        self.assertEqual(json.loads(ElementTree.fromstring(transfer).text)["result"],
                         {"name": journals.NAME, "run_id": child["id"], "status": "done", "output": {"headline": journals.FULL}})
        wire = json.dumps(parent_input, ensure_ascii=False)
        for value in [benchmark.PRIVATE, project["question"], journals.APM, *(m[k] for m in matches for k in ("pmid", "title", "word_limit"))]:
            with self.subTest(parent_excludes=value):
                self.assertNotIn(value, wire)

    def test_matched_and_insufficient_evidence_replays_require_search_receipts(self):
        results = benchmark.run_cases()
        self.assertTrue(all(r["passed"] for r in results), [(r["case"], r["run"]["reason"]) for r in results])
        run = results[0]["run"]
        self.assertEqual([3, 0], [r["metrics"]["verified_journals"] for r in results])
        receipts = {r["id"]: r for r in run["receipts"]}
        for key, forged in (("journal", "Invented publication"), ("pmid", "111"),
                            ("guideline", "Checklist required."), ("word_limit", "Maximum 3000 words."),
                            ("policy_url", journals.JAMA), ("receipts", ["r1"])):
            with self.subTest(key=key), self.assertRaises(ValueError):
                changed = deepcopy(run["output"])
                changed["journals"][0][key] = forged
                journals.validate_output(changed, receipts)
        duplicate = deepcopy(run["output"])
        duplicate["journals"][2] = duplicate["journals"][0]
        with self.assertRaises(ValueError):
            journals.validate_output(duplicate, receipts)
        forged = deepcopy(run["output"])
        forged["journals"][0]["impact_factor"] = 10
        with self.assertRaises(ValueError):
            validation.check_final(forged, journals.SPEC, receipts)
        with self.assertRaises(ValueError):
            journals.validate_output({**run["output"], "receipts": ["r1"]}, receipts)
        with self.assertRaises(ValueError):
            journals.validate_output({"headline": journals.LIMITED, "status": "limited",
                                      "journals": [], "receipts": ["r1"]}, {"r1": receipts["r1"]})

    def test_candidate_type_and_publisher_policy_for_both_manuscript_types(self):
        base = {"journal": "PLOS One", "types": ["Journal Article"], "notices": [],
                "indexing": ["Humans", "Cohort Studies"]}
        self.assertTrue(journals._eligible(base, True))
        self.assertFalse(journals._eligible(base, False))
        self.assertTrue(journals._eligible({**base, "indexing": ["Animals", "Mice"]}, False))
        for types in (["Review", "Journal Article"], ["Retracted Publication", "Journal Article"],
                      ["Journal Article", "Randomized Controlled Trial"]):
            self.assertFalse(journals._eligible({**base, "types": types}, True))
        self.assertFalse(journals._eligible({**base, "notices": [["RetractionIn", "111"]]}, True))
        for clinical, expected in ((True, "STROBE"), (False, "ARRIVE")):
            policy = journals._policy("PLoS One", clinical)
            self.assertIn(expected, policy["guideline"])
            self.assertEqual(journals.PLOS, policy["policy_url"])
            self.assertIn("no manuscript word-count limit", policy["word_limit"])
            data_policy.inspect_value(policy, "patient_aggregate", lambda _: False)
        self.assertIn("3000", journals._policy("JAMA", True)["word_limit"])
        self.assertEqual("", journals._policy("JAMA", False)["policy_url"])
        self.assertIn("unverified", journals._policy("JAMA Internal Medicine", True)["word_limit"])

    def test_public_lookup_rejects_unselected_and_changed_papers(self):
        case = json.loads(benchmark.CASES.read_text())[0]
        replay = benchmark.Replay(case)
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp)
            project, _ = benchmark.seed(store, case, replay)
            with ai_gateway.scope(store.root, project["id"], "fixture", literature_search=True):
                ctx = ToolContext(store, project)
                profile = journals.profile(ctx, {})
                with patch.object(pubmed_review, "_get", side_effect=AssertionError("Unapproved network lookup")):
                    with self.assertRaisesRegex(ValueError, "profile"):
                        journals.search(ctx, {"pmid": case["anchor"]})
                    ctx = ToolContext(store, project, evidence={"r1": {"id": "r1", "tool": journals.PROFILE,
                                                                      "data_class": "user_text", "value": profile}})
                    with self.assertRaisesRegex(ValueError, "profile"):
                        journals.search(ctx, {"pmid": "29602691"})
                replay.papers[case["anchor"]]["title"] = "Revised title"
                with patch.object(pubmed_review, "_get", replay.lookup):
                    with self.assertRaisesRegex(ValueError, "changed"):
                        journals.search(ctx, {"pmid": case["anchor"]})
                self.assertEqual(["efetch.fcgi"], [endpoint for endpoint, _ in replay.lookups])
                self.assertNotIn(benchmark.PRIVATE, json.dumps(replay.lookups))

    def test_non_pubmed_source_is_ineligible_as_search_anchor(self):
        ref = {"pmid": "PPR:1234", "title": "Public preprint", "digest": "verified"}
        ctx = ToolContext(None, {"question": "Private question"})
        with patch("evolab.agents.writing_target.selected", return_value=({"title": "Manuscript", "source_records": [ref]}, None)), \
             patch("evolab.manuscript_text.sources", return_value={ref["pmid"]: ref}):
            self.assertEqual([], journals._seeds(ctx)[0])
