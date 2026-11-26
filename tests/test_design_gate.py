"""Exercise review-before-lock through the signed pilot routes and both design writers."""
import json
import os
import threading
import time
import unittest
from unittest.mock import patch

import test_account_controls as signed
import test_experiment_design as lab
from test_clinical_design import PROTOCOL
from test_hosting import ALICE, BOB
from evolab import ai_gateway, experiment_design, lifecycle, study_types
from evolab.agents import design_gate, design_review, evo
from evolab.storage import read_json
from scripts import eval_design_review as benchmark


class GateReplay:
    def __init__(self):
        self.entered, self.release = threading.Event(), threading.Event()
        record = benchmark.corpus()[1]["immortal-time"]
        self.children = {frozenset(spec.tools): benchmark.Replay(spec, benchmark.replay_output(spec, record))
                         for spec in (design_review.ADVOCATE, design_review.STATISTICIAN)}

    def __call__(self, method, url, payload, timeout):
        names = frozenset(t["name"] for t in payload["tools"])
        if names in self.children:
            self.entered.set()
            if not self.release.wait(5):
                raise AssertionError("The test did not release the child review.")
            return self.children[names](method, url, payload, timeout)
        if names != frozenset(evo.EVO.tools):
            raise AssertionError("Unexpected tool suite.")
        report = {"headline":"Review the exposure assignment.", "conflicts":[], "proposals":[],
                  "findings":[{"text":"An early outcome can prevent a chart from qualifying as exposed.",
                               "agent":"devils_advocate", "receipts":["r1"]}],
                  "next_action":"Review the recorded decision before locking."}
        return {"status":"completed", "model":payload["model"], "usage":{"input_tokens":500, "output_tokens":120},
                "output":[{"type":"message", "content":[{"type":"output_text", "text":json.dumps(report)}]}]}


class SignedLockTests(unittest.TestCase):
    start_server = signed.AccountControlsTests.start_server
    request = signed.AccountControlsTests.request

    def setUp(self):
        signed.AccountControlsTests.setUp(self)
        self.enterContext(patch.dict(os.environ, benchmark.REPLAY_ENV, clear=True))
        self.enterContext(patch.object(ai_gateway, "_transport", side_effect=AssertionError("Live AI disabled.")))
        self.replay = GateReplay()
        self.enterContext(patch.object(evo, "AGENT_SEND", self.replay))
        self.project = lifecycle.create(self.alice, "Does an admission marker predict transfer?", study_types.CLINICAL)
        self.pid = self.project["id"]
        fields = {**dict.fromkeys(lifecycle.FIELDS, ""), "population":"Adults", "exposure":"Treated",
                  "comparison":"Untreated", "outcomes":"Transfer", "time_frame":"Admission"}
        lifecycle.confirm(self.alice, self.pid, {"fields":fields, "query":"marker transfer"})
        self.base_path = "/api/research-projects/" + self.pid
        self.design = self.base_path + "/design"
        self.review = self.design + "/lock-review"
        self.start = self.base_path + "/agents/start"
        self.launch = {"page":"design", "trigger":"before_lock"}
        self.protocol = {**PROTOCOL, "exposure":benchmark.corpus()[1]["immortal-time"]["quote"]}
        state = self.request(ALICE, self.design)
        self.payload = {"protocol":self.protocol, **{k:state[k] for k in ("revision","review_id","question_fingerprint")}}
        saved = self.request(ALICE, self.design + "/save", self.payload)
        self.payload["revision"] = saved["revision"]

    def test_signed_real_prelock_review_acknowledgement_and_immutable_version(self):
        self.assertEqual(self.request(ALICE, self.review)["state"], "unreviewed")
        self.request(ALICE, self.design + "/lock", self.payload, status=400)
        started = self.request(ALICE, self.start, self.launch, status=202)
        try:
            self.assertTrue(self.replay.entered.wait(3))
            self.assertEqual(self.request(ALICE, self.review)["state"], "reviewing")
            self.request(ALICE, self.design + "/lock", self.payload, status=400)
            repeat = self.request(ALICE, self.start, self.launch, status=202)
            self.assertEqual(repeat["id"], started["id"])
        finally:
            self.replay.release.set()
        for _ in range(300):
            state = self.request(ALICE, self.review)
            if state["state"] != "reviewing":
                break
            time.sleep(.01)
        self.assertEqual(state["state"], "needs_decision", state)
        issue, = state["issues"]
        self.assertEqual(issue["code"], "immortal_time")
        self.assertIsNone(issue["decision"])
        decision = {"run_id":issue["run_id"], "code":issue["code"], "decision":"dismissed",
                    "reason":"The review team will document the residual bias in the stated estimand."}
        self.request(BOB, self.review, status=404)
        self.request(BOB, self.review, decision, status=404)
        self.request(BOB, self.design + "/lock", self.payload, status=404)
        for changes in ({"reason":" "}, {"run_id":started["id"]}, {"code":"another_issue"}, {"decision":"approved"}):
            self.request(ALICE, self.review, {**decision, **changes}, status=400)
        edited = {**self.payload, "protocol":{**self.protocol, "outcome_window":"During the index admission."}}
        with patch.dict(os.environ, {"EVOLAB_AI_PROVIDER":"off"}):
            self.assertEqual(self.request(ALICE, self.review)["state"], "needs_decision")
            self.request(ALICE, self.design + "/lock", self.payload, status=400)
            self.request(ALICE, self.design + "/lock", edited, status=400)
        self.assertEqual(self.request(ALICE, self.design)["versions"], [])
        accepted = self.request(ALICE, self.review, decision)
        self.assertEqual(accepted["state"], "ready")
        stored = accepted["issues"][0]["decision"]
        self.assertEqual(stored["reason"], decision["reason"])
        self.assertEqual(stored["decision"], "dismissed")
        self.assertTrue(stored["time"])
        self.assertEqual(self.request(ALICE, self.review, decision), accepted)
        self.request(ALICE, self.review, {**decision, "decision":"fixed"}, status=400)
        self.request(ALICE, self.design + "/lock", edited, status=400)
        locked = self.request(ALICE, self.design + "/lock", self.payload)
        self.assertEqual(locked["versions"][0]["protocol"]["exposure"], self.protocol["exposure"])
        history = self.request(ALICE, self.review)
        self.assertTrue(history["locked"])
        self.assertEqual(history["issues"][0]["decision"], stored)
        saved = read_json(lifecycle.project_dir(self.alice, self.pid) / "agents" / "lock-decisions.json")
        self.assertEqual(saved[issue["run_id"]][issue["code"]], stored)

    def test_interrupted_review_is_recoverable_and_offline_fallback_allows_lock(self):
        with patch.object(evo.request_jobs, "start", side_effect=OSError("Interrupted at launch")):
            self.request(ALICE, self.start, self.launch, status=500)
        recovered = self.request(ALICE, self.review)
        self.assertEqual((recovered["state"], recovered["issues"]), ("retry", []))
        self.request(ALICE, self.design + "/lock", self.payload, status=400)
        with patch.dict(os.environ, {"EVOLAB_AI_PROVIDER":"off"}):
            self.assertEqual(self.request(ALICE, self.review)["state"], "unavailable")
            locked = self.request(ALICE, self.design + "/lock", self.payload)
        self.assertEqual(len(locked["versions"]), 1)


class LabLockTests(unittest.TestCase):
    def test_lab_writer_binds_highs_to_reviewed_draft_and_persists_fixed_reason(self):
        fixture = lab.ExperimentDesignTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        env = self.enterContext(patch.dict(os.environ, benchmark.REPLAY_ENV, clear=True))
        initial = fixture.propose()
        record = benchmark.corpus()[1]["no-blinding"]
        saved = fixture.write(experiment_design.save, initial, {**initial["draft"], "blinding": record["quote"],
            "randomisation":"A computer allocates animals within each cage.", "exclusions":"Prespecified exclusions.",
            "reference_control":"Matched vehicle.", "humane_endpoints":"Prespecified stopping points."})
        project = lifecycle.load(fixture.store, fixture.pid)
        review = benchmark.run(fixture.store, project, design_review.ADVOCATE,
                               benchmark.Replay(design_review.ADVOCATE, benchmark.replay_output(design_review.ADVOCATE, record)))
        self.assertEqual(review["status"], "done", review["reason"])
        env["EVOLAB_AI_PROVIDER"] = "off"
        for design in (saved["draft"], {**saved["draft"], "title":"Updated title"}):
            with self.assertRaises(ValueError):
                fixture.write(experiment_design.lock, saved, design)
        ack = {"run_id":review["id"], "code":"blinding", "decision":"fixed", "reason":"Outcome scoring now uses coded traces."}
        amended = fixture.write(experiment_design.save, saved, {**saved["draft"], "title":"Clarified title"})
        current = lifecycle.load(fixture.store, fixture.pid)
        inherited = design_gate.status(fixture.store, current)
        self.assertEqual(inherited["state"], "needs_decision")
        self.assertTrue(inherited["issues"][0]["earlier_draft"])
        with self.assertRaisesRegex(ValueError, "decision"):
            fixture.write(experiment_design.lock, amended, amended["draft"])
        updated = design_gate.acknowledge(fixture.store, fixture.pid, ack)
        self.assertEqual(design_gate.acknowledge(fixture.store, fixture.pid, ack), updated)
        self.assertEqual(updated["state"], "unavailable")
        corrected = fixture.write(experiment_design.save, amended, {**amended["draft"], "blinding": "Outcome readers use coded traces."})
        project = lifecycle.load(fixture.store, fixture.pid)
        self.assertEqual(design_gate.status(fixture.store, project)["issues"], [])
        with self.assertRaisesRegex(ValueError, "current saved draft"):
            design_gate.acknowledge(fixture.store, fixture.pid, ack)
        version = fixture.write(experiment_design.lock, corrected, corrected["draft"])["versions"][0]
        self.assertEqual(version["design"]["blinding"], "Outcome readers use coded traces.")
