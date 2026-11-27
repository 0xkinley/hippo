"""End-to-end Write review, evidence-backed section acceptance and durable human decisions."""
from contextlib import ExitStack
import os
import tempfile
import time
import unittest
from unittest.mock import patch

from evolab import ai_gateway, egress, manuscript, request_jobs
from evolab.agents import claim_gate, claims, evo, runtime
from evolab.storage import Store
from scripts import eval_claims


class ClaimGateTests(unittest.TestCase):
    BAD = "Recovery was universal at discharge."

    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.store = Store(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ,{"EVOLAB_AI_PROVIDER":"openai","EVOLAB_AI_CALLS_PER_MINUTE_PER_USER":"100"},clear=True))
        stack.enter_context(patch.object(egress,"open",side_effect=AssertionError("Unexpected network request")))
        self.project, self.draft, self.replay = eval_claims.demo(self.store,stack)
        stack.enter_context(patch.object(evo,"AGENT_SEND",self.replay))
        stack.enter_context(ai_gateway.scope(self.store.root,self.project["id"],"fixture",purposes={runtime.PURPOSE}))

    def launch(self, expected):
        launch = evo.start(self.store,self.project,"fixture",{"page":"write","trigger":"check_claims","section_id":"discussion",
                                                            "draft_id":self.draft["id"],"revision":self.draft["revision"]})
        self.assertEqual(launch["status"],"running",launch)
        root = runtime.load_run(self.store,self.project["id"],launch["id"])
        deadline = time.monotonic()+15
        while request_jobs.status(self.store,root["launch"]["job"])["status"] == "running" and time.monotonic() < deadline:
            time.sleep(.01)
        run = runtime.load_run(self.store,self.project["id"],launch["id"])
        self.assertEqual(run["status"],expected, (run["reason"],run["warnings"]))
        return run

    def check(self,expected="done"):
        self.launch(expected)
        state = manuscript.state(self.store,self.project)
        section = state["writing_reviews"]["claims"]["discussion"]
        self.assertEqual(section["status"],"needs_decision")
        issue, = section["claims"]
        self.assertEqual(issue["label"],"unsupported")
        return issue

    def test_invalid_child_report_requires_retry_with_provider_available(self):
        invalid = {"output":{"headline":claims.HEADLINE,"receipts":["r42"]}}
        self.replay.turns = iter([invalid,invalid])
        parent = self.launch("incomplete")
        child = runtime.load_run(self.store,self.project["id"],parent["children"][0])
        self.assertEqual(child["status"],"failed")
        review = manuscript.state(self.store,self.project)["writing_reviews"]["claims"]["discussion"]
        self.assertEqual(review["status"],"retry")
        with self.assertRaisesRegex(ValueError,"Check the saved section"):
            self.accept(self.draft["revision"])
        for status in ("stopped","interrupted"):
            self.assertEqual(claim_gate._review_state(parent,[{**child,"status":status}],True),"retry")
        with patch.dict(os.environ,{"EVOLAB_AI_PROVIDER":"off"}):
            accepted = self.accept(self.draft["revision"])["draft"]
            self.assertEqual(manuscript._section(accepted,"discussion")["status"],"accepted")

    def test_a_budget_stop_after_assessment_preserves_the_known_blocker(self):
        def exhaust_funds(*args):
            response = self.replay(*args)
            if len(self.replay.wire) == 2:
                os.environ["EVOLAB_AI_DAILY_USD_PER_USER"] = "0"
            return response

        with patch.dict(os.environ), patch.object(evo, "AGENT_SEND", exhaust_funds):
            issue = self.check(expected="incomplete")
            child = runtime.load_run(self.store,self.project["id"],issue["run_id"])
            self.assertEqual(child["status"],"incomplete")
            self.assertEqual(child["reason"], ai_gateway.CAP_DISABLED_MESSAGE)
            self.assertIsNone(child["output"])
            with self.assertRaisesRegex(ValueError,"Edit each flagged"):
                self.accept(self.draft["revision"])

    def accept(self,revision,section="discussion"):
        return manuscript.accept(self.store,self.project,{"section":section,"revision":revision,"acknowledge_originality":True})

    def test_dismissal_checks_current_revision_section_and_reason(self):
        with self.assertRaisesRegex(ValueError,"Check the saved section"):
            self.accept(self.draft["revision"])
        issue = self.check()
        revision = self.draft["revision"]
        with self.assertRaisesRegex(ValueError,"Edit each flagged"):
            self.accept(revision)
        payload = {"draft_id":self.draft["id"],"section":"discussion","revision":revision,"claim_id":issue["id"],
                   "reason":"We verified discharge in the signed follow-up report."}
        for changed in ({"revision":revision-1},{"section":"methods"},{"reason":"   "},{"draft_id":"previous"}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                claim_gate.dismiss(self.store,self.project,{**payload,**changed})
        state = claim_gate.dismiss(self.store,self.project,payload)
        kept, = state["writing_reviews"]["claims"]["discussion"]["claims"]
        self.assertEqual(kept["dismissal"]["reason"],payload["reason"])
        self.assertEqual(kept["dismissal"]["run_id"],issue["run_id"])
        with self.assertRaisesRegex(ValueError,"already has a recorded dismissal"):
            claim_gate.dismiss(self.store,self.project,{**payload,"reason":"Changed my mind."})
        accepted = self.accept(revision)["draft"]
        self.assertEqual(manuscript._section(accepted,"discussion")["status"],"accepted")
        with self.assertRaisesRegex(ValueError,"draft changed"):
            self.accept(revision)

    def test_changed_section_offline_and_capped_keep_known_findings_until_edited(self):
        issue = self.check()
        old_revision = self.draft["revision"]
        new = manuscript.save(self.store,self.project,{"section":"introduction","text":"Research context for the analysis.",
                                                      "revision":old_revision})["draft"]
        with self.assertRaisesRegex(ValueError,"draft changed"):
            self.accept(old_revision)
        # Move the flagged sentence off its original paragraph ID without correcting it.
        moved = manuscript.save(self.store,self.project,{"section":"discussion","revision":new["revision"],
              "text":"Further study is warranted.\n\nA follow-up was planned. "+self.BAD})
        self.assertNotEqual(moved["writing_reviews"]["claims"]["discussion"]["claims"][0]["paragraph_id"],issue["paragraph_id"])
        current = moved["draft"]["revision"]
        for env in ({"EVOLAB_AI_PROVIDER":"off"},{"EVOLAB_AI_DAILY_USD_PER_USER":"0"}):
            with self.subTest(env=env), patch.dict(os.environ,env):
                self.assertFalse(ai_gateway.agent_readiness(evo.AGENT_SEND)["available"])
                view = manuscript.state(self.store,self.project)["writing_reviews"]["claims"]["discussion"]
                self.assertEqual(view["status"],"needs_decision")
                with self.assertRaisesRegex(ValueError,"Edit each flagged"):
                    self.accept(current)
        with patch.dict(os.environ,{"EVOLAB_AI_PROVIDER":"off"}):
            changed = manuscript.save(self.store,self.project,{"section":"discussion","revision":current,
                                                              "text":"Discharge outcomes await follow-up."})["draft"]
            accepted = self.accept(changed["revision"])["draft"]
            self.assertEqual(manuscript._section(accepted,"discussion")["status"],"accepted")


if __name__ == "__main__":
    unittest.main()
