from copy import deepcopy
from dataclasses import replace
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from evolab import ai_gateway, clinical_design, clinical_protocol, experiment_design, lifecycle, project_agent, run_kit_artifacts
from evolab.agents import ethics, proposals, runtime
from evolab.storage import Store
from scripts import eval_ethics
from tests import lab_demo
from tests.test_clinical_design import PROTOCOL


class EthicsOfficerTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.store = Store(work.name)
        self.enterContext(patch.dict(os.environ, {"EVOLAB_AI_PROVIDER": "openai", "EVOLAB_AI_CALLS_PER_MINUTE_PER_USER": "60"},
                                     clear=True))

    def test_replayed_benchmarks_have_the_expected_pending_proposals(self):
        cases = eval_ethics.run_cases()
        self.assertEqual(len(cases), 3)
        for case in cases:
            with self.subTest(case=case["case"]):
                self.assertTrue(case["passed"], case["run"]["reason"])
                self.assertEqual({r["tool"] for r in case["run"]["receipts"]}, {"ethics_checklist", "propose"})
                if case["case"] == "ethics-lab-vague-refinement":
                    report = case["run"]["output"]
                    self.assertEqual(report["clarifications"][0]["field"], "refinement")
                    invented = {**report["clarifications"][0], "quote": "The protocol already has institutional approval."}
                    with self.assertRaisesRegex(ValueError, "researcher's recorded wording"):
                        ethics.validate_output({**report, "clarifications": [invented]},
                                               {r["id"]: r for r in case["run"]["receipts"]})

    def test_clarification_schema_and_validation_follow_the_saved_welfare_plan(self):
        case = next(c for c in json.loads(eval_ethics.CASES.read_text()) if c["case"] == "lab-vague-refinement")
        project = eval_ethics.seed(self.store, case)
        script = json.loads(eval_ethics.FIXTURE.read_text())[case["case"]]
        with ai_gateway.scope(self.store.root, project["id"], "reviewer", purposes={runtime.PURPOSE}):
            run = runtime.run_agent(ethics.make_spec(), "Review ethics.", {}, store=self.store, project=project["id"],
                                    user="reviewer", transport=eval_ethics.Replay(script))
        self.assertEqual(run["status"], "done", run["reason"])
        refs = {r["id"]: r for r in run["receipts"]}
        choices = ethics.report_schema(deepcopy(ethics.RESULT), refs)["properties"]["clarifications"]
        self.assertEqual((choices["minItems"], choices["maxItems"]), (1, 1))
        self.assertEqual(choices["items"]["properties"]["field"]["enum"], ["refinement"])
        report = run["output"]
        with self.assertRaisesRegex(ValueError, "ask the refinement question"):
            ethics.validate_output({**report, "clarifications": []}, refs)
        # Reproduce the live report's four questions, each of which has a genuine quote.
        all_questions = [{"field": field, "quote": quote, "question": ethics.WELFARE_QUESTIONS[field]}
                         for field, quote in case["welfare_wording"].items()]
        with self.assertRaisesRegex(ValueError, "clarification"):
            ethics.validate_output({**report, "clarifications": all_questions}, refs)

    def test_uncertain_or_unrecognised_plans_remain_open_for_review(self):
        for field, wording, expected in (
            ("replacement", "We will consider alternatives.", "required"),
            ("reduction", "Shared controls account for the independent units.", "none"),
            ("reduction", "No shared controls are planned for the independent units.", "optional"),
            ("reduction", "Could shared controls reduce the number of independent units?", "optional"),
            ("reduction", "We might use shared controls for the independent units.", "optional"),
            ("refinement", "The technician will monitor distress after the change in bedding.", "optional"),
        ):
            with self.subTest(field=field, wording=wording):
                self.assertEqual(ethics._welfare_clarification(field, wording), expected)

    def test_human_decision_is_idempotent_and_cannot_complete_the_clinical_gate(self):
        project = eval_ethics.seed(self.store, {"study_type": "clinical"})
        identifier = project["id"]
        locked = clinical_design.locked_version(project)
        self.assertFalse(clinical_protocol.observed_allowed(locked))
        self.enterContext(ai_gateway.scope(self.store.root, identifier, "reviewer", purposes={runtime.PURPOSE}))
        script = json.loads(eval_ethics.FIXTURE.read_text())["clinical-pending"]
        run = runtime.run_agent(ethics.make_spec(), "Check ethics and reporting.", {}, store=self.store, project=identifier,
                                user="reviewer", transport=eval_ethics.Replay(script))
        self.assertEqual(run["status"], "done")
        self.assertNotIn(eval_ethics.PRIVATE, json.dumps(run))
        before = project_agent.notebook(self.store, project)
        cards = {card["payload"]["field"]: card for card in proposals.list_proposals(self.store, identifier)}
        card = cards["consent_plan"]
        def propose(kind, payload, refs):
            return proposals.save_proposal(self.store, identifier, kind, payload, refs, run_id=run["id"])
        self.assertEqual(propose("ethics_text", card["payload"], ["r1"])["id"], card["id"])
        for kind, payload, refs in (
                ("ethics_text", {**card["payload"], "text": "Consent has been waived."}, ["r1"]),
                ("ethics_text", card["payload"], ["r2"]),
                ("ethics_text", {"field": "ethics_approval", "text": card["text"]}, ["r1"]),
                ("review_note", {"text": "The study has approval."}, ["r1"])):
            with self.subTest(kind=kind, payload=payload), self.assertRaises(ValueError):
                propose(kind, payload, refs)
        for _ in range(2):
            proposals.decide(self.store, identifier, card["id"], "apply")
        proposals.decide(self.store, identifier, cards["study_size"]["id"], "dismiss")
        notes = project_agent.notebook(self.store, project)
        self.assertEqual(len(notes), len(before) + 1)
        self.assertIn("Draft for researcher completion", notes[0]["result"])
        self.assertEqual(lifecycle.load(self.store, identifier), project)
        self.assertFalse(clinical_protocol.observed_allowed(clinical_design.locked_version(lifecycle.load(self.store, identifier))))
        # A human amendment makes old missing-field suggestions stale.
        state = clinical_design.state(self.store, project)
        clinical_design.save(self.store, identifier, {"protocol": {**locked["protocol"], "consent_status": "required"},
            "revision": state["revision"], "review_id": state["review_id"], "question_fingerprint": state["question_fingerprint"],
            "reason": "The researcher updated the planned determination."})
        with self.assertRaisesRegex(ValueError, "study changed"):
            proposals.decide(self.store, identifier, cards["ethics_followup"]["id"], "apply")
        self.assertEqual(project_agent.notebook(self.store, project), notes)

    def test_clinical_waiver_requires_documentation_and_is_never_projected_verbatim(self):
        complete = {**PROTOCOL, "ethics_status": "waiver", "ethics_date": "2020-01-01",
                    "ethics_approval": "PRIVATE_APPROVAL_REF", "consent_status": "waived", "consent_waiver": "PRIVATE_CONSENT_REF"}
        for edits, expect in (({}, set()), ({"consent_waiver": ""}, {"consent_plan"}),
                              ({"ethics_date": "2099-01-01"}, {"ethics_followup", "consent_plan"}),
                              ({"ethics_status": "approved", "ethics_committee": ""}, {"ethics_followup", "consent_plan"}),
                              ({"consent_status": "not_applicable"}, {"consent_plan"})):
            with self.subTest(edits=edits):
                items, missing = ethics._clinical({"protocol": {**complete, **edits}})
                self.assertEqual(set(missing) & {"ethics_followup", "consent_plan"}, expect)
                for sensitive in ("PRIVATE_APPROVAL_REF", "PRIVATE_CONSENT_REF", "2020-01-01", "2099-01-01"):
                    self.assertNotIn(sensitive, json.dumps(items))

    def test_lab_or_clinical_canary_copied_into_welfare_text_never_reaches_the_gateway(self):
        marker = "LAB_ROW_SENTINEL or PATIENT_ROW_SENTINEL"
        project = eval_ethics.seed(self.store, {"study_type": "lab", "welfare_wording": {"refinement": marker}})
        identifier = project["id"]
        ai_gateway.save_canaries(self.store.root, identifier, ["LAB_ROW_SENTINEL", "PATIENT_ROW_SENTINEL"])
        self.enterContext(ai_gateway.scope(self.store.root, identifier, "reviewer", purposes={runtime.PURPOSE}))
        requests = []
        fixture = json.loads(eval_ethics.FIXTURE.read_text())["lab-welfare"]
        def send(*args):
            requests.append(args[2])
            return eval_ethics.Replay(fixture)(*args)
        run = runtime.run_agent(replace(ethics.make_spec(), max_steps=2), "Check the welfare plan.", {},
                                store=self.store, project=identifier, user="reviewer", transport=send)
        self.assertTrue(requests)
        self.assertEqual(run["receipts"], [])
        for protected in ("LAB_ROW_SENTINEL", "PATIENT_ROW_SENTINEL"):
            self.assertNotIn(protected, json.dumps([requests, run]))
        self.assertEqual(proposals.list_proposals(self.store, identifier), [])

    def test_recorded_welfare_survives_validation_and_legacy_lock_is_unchanged(self):
        project, version = lab_demo.prepare(self.store)
        legacy = version["design"]
        self.assertTrue(experiment_design._same_protocol(legacy, {**legacy, **dict.fromkeys(experiment_design.WELFARE_FIELDS, "")}))
        completed = {**legacy, "replacement": "Review archived material before recruiting animals.",
                     "reduction": "Use a common control cohort for the factorial comparison.",
                     "refinement": "The welfare lead will supervise the locally agreed monitoring procedure."}
        self.assertFalse(experiment_design._same_protocol(legacy, completed))
        checked = experiment_design._validate({**completed, "pmids": ["101"]}, completed["gap"], {"101": {"pmid": "101"}})
        for key in experiment_design.WELFARE_FIELDS:
            self.assertEqual(checked[key], completed[key])
        incomplete = {**completed, "humane_endpoints": "[criterion]"}
        self.assertEqual(set(ethics._lab(incomplete)[1]), {"sample_size", "humane_endpoints"})
        view, _ = run_kit_artifacts._ethics({**version, "design": completed})
        for key in experiment_design.WELFARE_FIELDS:
            self.assertIn(completed[key], view["preview"])
        self.assertEqual(experiment_design.state(self.store, project["id"])["versions"], [version])
