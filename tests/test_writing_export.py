"""Exercise the saved-draft pre-export job, including the budget-limited route."""
import json
import os
import tempfile
import time
import unittest
from unittest.mock import patch

from evolab import ai_gateway, egress, manuscript, request_jobs
from evolab.agents import claims, evo, panel, runtime, writing_target
from evolab.storage import Store
from scripts import eval_claims, eval_panel


class BeforeExportReplay:
    def __init__(self, limited):
        fixture = json.loads((eval_claims.FIXTURE.parent / "before-export.json").read_text())
        self.claim = eval_claims.Replay()
        self.claim.turns = iter(fixture["claim_turns"])
        self.panel = eval_panel.Replay("clinical")
        self.parent_findings = fixture["parent_findings"][:1] if limited else fixture["parent_findings"]
        self.parent_calls = 0

    def __call__(self, method, url, payload, timeout):
        tools = {tool["name"] for tool in payload["tools"]}
        if claims.PAGE in tools or "Review every page of the requested manuscript" in payload["instructions"]:
            return self.claim(method, url, payload, timeout)
        if panel.DRAFT_TOOL in tools or any(f"You are the {label}." in payload["instructions"] for label, _ in panel.LENSES.values()):
            return self.panel(method, url, payload, timeout)
        if tools or method != "POST" or payload["store"] is not False:
            raise AssertionError("Unexpected repair or provider request during the pre-export replay.")
        self.parent_calls += 1
        report = {"headline": "Manuscript review", "findings": self.parent_findings, "conflicts": [], "proposals": [],
                  "next_action": "Review the findings and receipts in Write."}
        return self.panel._response(payload, [{"type": "message", "content": [{"type": "output_text", "text": json.dumps(report)}]}])


class BeforeExportTests(unittest.TestCase):
    def launch(self, limited):
        store = Store(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"EVOLAB_AI_PROVIDER": "openai", "EVOLAB_AI_MODEL_STRONG": "gpt-4.1",
                                                  "EVOLAB_AI_CALLS_PER_MINUTE_PER_USER": "100",
                                                  "EVOLAB_AI_DAILY_USD_PER_USER": ".55" if limited else "2"}, clear=True))
        self.enterContext(patch.object(egress, "open", side_effect=AssertionError("Unexpected network access")))
        project = eval_panel.seed(store, "clinical")
        draft = manuscript.state(store, project)["draft"]
        self.enterContext(ai_gateway.scope(store.root, project["id"], "fixture", purposes={runtime.PURPOSE}))
        replay = BeforeExportReplay(limited)
        self.enterContext(patch.object(evo, "AGENT_SEND", replay))
        start = evo.start(store, project, "fixture", {"page": "write", "trigger": "before_export",
                                                     "draft_id": draft["id"], "revision": draft["revision"]})
        self.assertEqual(start["status"], "running", start)
        root = runtime.load_run(store, project["id"], start["id"])
        deadline = time.monotonic() + 15
        while request_jobs.status(store, root["launch"]["job"])["status"] == "running" and time.monotonic() < deadline:
            time.sleep(.01)
        root = runtime.load_run(store, project["id"], start["id"])
        children = [runtime.load_run(store, project["id"], rid) for rid in root["children"]]
        self.assertEqual(root["status"], "done", [(r["name"], r["reason"], r["warnings"]) for r in [root, *children]])
        self.assertEqual(root["launch"]["draft_signature"], writing_target.signature(draft))
        self.assertTrue(all(child["status"] == "done" and child["model_tier"] == "strong" for child in children))
        self.assertEqual(replay.parent_calls, 1)
        self.assertEqual(root["output"]["findings"], replay.parent_findings)
        receipts = {r["id"]: r for r in root["receipts"]}
        self.assertEqual(len(receipts), len(children))
        for finding in replay.parent_findings:
            receipt = receipts[finding["receipts"][0]]
            self.assertEqual(receipt["tool"], "call_subagent")
            self.assertEqual(receipt["value"]["name"], finding["agent"])
            self.assertEqual(receipt["value"]["output"]["headline"], finding["text"])
        state = manuscript.state(store, project)["writing_reviews"]
        self.assertEqual(state["claims"]["discussion"]["status"], "needs_decision")
        return {c["name"] for c in children}, state, replay

    def test_before_export_runs_claim_checker_and_three_reviewers(self):
        names, state, replay = self.launch(limited=False)
        self.assertEqual(names, {claims.NAME, *panel.NAMES})
        self.assertEqual(state["panel"]["state"], "ready")
        self.assertEqual(len(state["panel"]["issues"]), 5)
        calls = [json.loads(request) for request in replay.panel.requests]
        self.assertEqual(len(calls), 6)
        self.assertEqual(sum(bool(request["tools"]) for request in calls), 3)
        self.assertEqual(sum(request["model"] == "gpt-4.1" and not request["tools"] for request in calls), 3)

    def test_limited_budget_completes_only_the_claim_checker(self):
        names, state, replay = self.launch(limited=True)
        self.assertEqual(names, {claims.NAME})
        self.assertEqual(state["panel"]["reviews"], [])
        self.assertEqual(replay.panel.requests, [])
