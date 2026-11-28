"""Offline coverage for the exact locked-brief input to Design."""

import tempfile
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

from evolab import (brief_design, clinical_design, data_policy, design_workflow, experiment_design, frame, frame_jobs, hosting,
                    journey, know_job, lifecycle, study_brief, study_types)
from evolab.agents import design_review, frame_check, novelty, runtime, verified_power
from evolab.storage import Store, read_json, write_json
from test_clinical_design import PROTOCOL
from test_journey import ask, complete_search


class BriefDesignTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.store = Store(temp)
        for name in ("evolab.ai_gateway._transport", "evolab.egress.open"):
            fake = self.enterContext(patch(name, side_effect=AssertionError("Unexpected network")))
            self.addCleanup(fake.assert_not_called)
        self.worker = self.enterContext(patch.object(hosting, "start_worker", side_effect=lambda _, work, **kw: work()))

    def create(self, kind=study_types.DEFAULT):
        project = lifecycle.create(self.store, "Does light exposure change recall?", kind)
        return complete_search(self.store, ask(self.store, project))

    def current(self, project):
        return lifecycle.load(self.store, project["id"])

    def shortlist(self, project, action, **fields):
        revision = frame.state(self.store, self.current(project))["revision"]
        return frame.apply(self.store, project["id"], {"action": action, "revision": revision, **fields})

    def brief_action(self, project, action, **fields):
        revision = study_brief.state(self.store, self.current(project))["revision"]
        return study_brief.apply(self.store, project["id"], {"action": action, "revision": revision, **fields})

    def lock_brief(self, project, *, own=False, route=None, prior=False):
        clinical = project["study_type"] == study_types.CLINICAL
        if own or clinical:
            fields = {key: value for key, value in project["question_structured"].items()
                      if key in study_types.for_project(project)["question_fields"]}
            pinned = self.shortlist(project, "idea", title="Researcher idea", fields=fields)
        else:
            ref = frame.state(self.store, project)["recommendations"][0]["ref"]
            pinned = self.shortlist(project, "pin", ref=ref)
        self.shortlist(project, "choose", ref=pinned["pins"][0]["ref"])
        brief = self.brief_action(project, "start")["draft"]["brief"]
        brief.update(title="Main study plan", route=route or ("chart_review" if clinical else "animal_experiment"),
                     primary_outcome={"name": "Decision accuracy", "definition": "Correct choices on the main task",
                                      "measurement": "Score the choices using a prespecified procedure", "timing": "Day 14"},
                     secondary_outcomes=["Response latency"], approvals=["Obtain ethics review before starting"],
                     smallest_meaningful_difference={"value": 3, "unit": "score points", "unknown": False})
        brief["question"].update(exposure="Light signal", comparison="Ordinary handling",
                                 time_frame="2020-01-01 to 2021-06-01" if clinical else "Day 42")
        if not clinical:
            brief["question"].update(population="Mice aged 8 to 12 weeks", species="mouse", strain="Known strain", sex="Female")
        if prior:
            self.add_published_comparison(project, brief)
        self.brief_action(project, "edit", brief=brief)
        self.brief_action(project, "lock", confirm=True, **({"proceed_reason": "Replication"} if prior else {}))
        return self.current(project), study_brief.locked(self.store, self.current(project))

    def add_published_comparison(self, project, brief):
        current = self.current(project)
        basis = study_brief.context(self.store, current)["based_on"]
        run_id = "1234567890123456"
        source = "PMID 12345678"
        quote = "Decision accuracy improved with light signal."
        fields = {key: brief["question"][key] for key in ("species", "strain", "sex", "population", "exposure")}
        fields.update(age="8 to 12 weeks", comparator=brief["question"]["comparison"],
                      timing=brief["primary_outcome"]["timing"], outcome=brief["primary_outcome"]["name"])
        methods = {"id": "r1", "tool": "compare_novelty_methods", "value": {"citation": source, "title": "Prior comparison",
            "fields": [{"field": key, "planned": val, "reported": val, "quote": val, "location": "Methods"}
                       for key, val in fields.items()]}}
        results = {"id": "r2", "tool": "read_abstract", "value": {"pmid": "12345678", "title": "Prior comparison",
            "text": quote, "location": "Abstract / Results", "results": [quote]}}
        receipts = [methods, results]
        projected = [frame_check._receipt(receipt) for receipt in receipts]
        projected[1]["sources"].insert(0, frame_check._publication(source, "Prior comparison", quote, "Abstract / Results"))
        run = {"status": "done", "name": "frame_gap_checker", "receipts": receipts,
               "launch": {"frame_target": {"ref": basis["opportunity_ref"], "inputs_fingerprint": basis["inputs_fingerprint"]}}}
        write_json(runtime.run_path(self.store, project["id"], run_id), run)
        self.assertTrue(frame_jobs._store_result(self.store, project["id"], "check", basis["opportunity_ref"],
                                                 basis["inputs_fingerprint"], {"verdict": "already answered", "run_id": run_id,
                                                                               "receipts": projected, "by": "Test"}))
        # A fresh draft binds the updated check before making claims from its receipts.
        self.brief_action(project, "discard")
        self.brief_action(project, "start")
        saved = study_brief.context(self.store, self.current(project))["receipts"]
        proof = next(row["id"] for row in saved if row["source"] == source and row["quote"] == quote)
        brief["prior_evidence"] = [{"source": source, "quote": quote}]
        brief["known_pitfalls"] = [{"reason": "Check whether blinding was possible", "receipts": [proof]}]

    def propose(self, project, **fields):
        design_workflow.start_proposal(self.store, project, {"revision": 0, **fields})
        folder = lifecycle.project_dir(self.store, project["id"])
        job = design_workflow.proposal_status(folder)
        self.assertEqual(job["status"], "done", job)
        return design_workflow.design_state(self.store, self.current(project))

    def test_lab_prefill_and_signed_snapshot_use_the_exact_frame_output(self):
        project, version = self.lock_brief(self.create())
        fingerprint = version["fingerprint"]
        state = self.propose(project, brief_fingerprint=fingerprint)
        self.assertEqual(state["brief"]["fingerprint"], fingerprint)
        design = state["draft"]
        self.assertEqual(design["plan_id"], version["based_on"]["plan_id"])
        self.assertEqual(design["brief_fingerprint"], fingerprint)
        self.assertEqual([arm["name"] for arm in design["arms"]], ["Ordinary handling", "Light signal"])
        for field, value in {"species": "mouse", "strain": "Known strain", "sex": "Female", "age": "8 to 12 weeks",
                             "time_points": ["Day 14"], "primary_outcome": "Decision accuracy",
                             "secondary_outcomes": ["Response latency"]}.items():
            self.assertEqual(design[field], value)
            self.assertEqual(state["brief_prefill"]["fields"][field], value)
        self.assertIsNone(design["power"])
        self.assertIn("3 score points", state["brief_prefill"]["notes"]["power"])
        self.assertEqual(state["brief_prefill"]["notes"]["study_period"], "Day 42")
        self.assertEqual(state["brief_prefill"]["power_target"], {"value": 3, "unit": "score points", "unknown": False})
        self.assertEqual(design["humane_endpoints"], "")

        manual = {"mode": "manual", "means": [0.0, 0.6], "sds": [1.0, 1.1], "source": "Researcher assumptions",
                  "target_power": 0.8, "attrition": 0, "unpowered_n": 8}
        estimate = design_workflow.design_power(self.store, self.current(project), {"design": design, "power_inputs": manual})
        self.assertEqual(estimate["brief_target"], state["brief_prefill"]["power_target"])
        self.assertEqual(estimate["inputs"]["means"], manual["means"])

        folder = lifecycle.project_dir(self.store, project["id"])
        stale = {**design, "brief_fingerprint": "0" * 64}
        with self.assertRaisesRegex(ValueError, "different study brief"):
            design_workflow.save_design(self.store, self.current(project), {"revision": state["revision"], "design": stale}, True)
        result = design_workflow.save_design(self.store, self.current(project), {"revision": state["revision"], "design": design}, True)
        locked = read_json(folder / "project.json")["experiment_design"]["versions"][0]
        self.assertEqual(locked, result["versions"][0])
        self.assertEqual(locked["journey_based_on"], [fingerprint])
        self.assertEqual(locked["journey_source"]["stage"], "frame")
        self.assertEqual(experiment_design._hash({key: value for key, value in locked.items() if key != "fingerprint"}), locked["fingerprint"])

    def test_researcher_idea_does_not_create_pubmed_evidence(self):
        project, version = self.lock_brief(self.create(), own=True)
        state = self.propose(project, brief_fingerprint=version["fingerprint"])
        draft = state["draft"]
        self.assertIsNone(draft["plan_id"])
        self.assertEqual(draft["gap"]["source"], "researcher")
        self.assertEqual((draft["pmids"], draft["source_records"]), ([], []))
        result = design_workflow.save_design(self.store, self.current(project), {"revision": state["revision"], "design": draft}, True)
        self.assertEqual(result["versions"][0]["journey_based_on"], [version["fingerprint"]])

    def test_partial_review_supports_design_only_through_a_locked_brief(self):
        project = self.create()
        folder = lifecycle.evidence_dir(self.store, project)
        review = self.store.root / "review-plans" / project["review_id"]
        search = read_json(review / "pubmed.json")
        screen = read_json(review / "screening.json")
        extraction = read_json(folder / "evidence.json")
        paper = {**search["records"][0], "pmid": "30", "digest": "30-fixture", "title": "Pending extraction"}
        search["records"].append(paper)
        screen["decisions"]["30"] = {**screen["decisions"]["10"], "digest": paper["digest"]}
        extraction["rows"].append({**paper, "findings": [], "status": "needs attention", "by": "unverified"})
        write_json(review / "pubmed.json", search)
        write_json(review / "screening.json", screen)
        write_json(folder / "evidence.json", extraction)
        write_json(folder / "know-sources.json", {key: {"terms": "test", "searched_at": "2026-01-01", "matches": []}
                                                  for key in ("trials", "geo", "openml")})
        know_job._update(folder, status="needs attention", step="Extraction", errors={"Extraction": "Review PMID 30."})
        project = lifecycle.update_stage(self.store, project["id"], "know", {"status": "needs attention"})
        self.assertEqual(know_job.status(self.store, project["id"])["coverage"], {"verified": 2, "included": 3})

        project, brief = self.lock_brief(project)
        self.assertTrue(journey.handoff(self.store, project, "frame")["ready"])
        with self.assertRaisesRegex(ValueError, "Finish the evidence search"):
            design_workflow.start_proposal(self.store, project, {"revision": 0, "plan_id": brief["based_on"]["plan_id"]})
        self.worker.assert_not_called()

        state = self.propose(project, brief_fingerprint=brief["fingerprint"])
        options = {"revision": state["revision"], "design": state["draft"]}
        result = design_workflow.save_design(self.store, self.current(project), options, True)
        self.assertEqual(result["versions"][0]["journey_based_on"], [brief["fingerprint"]])
        self.assertEqual(know_job.status(self.store, project["id"])["status"], "needs attention")

    def test_reopened_or_foreign_brief_cannot_start_design(self):
        project, version = self.lock_brief(self.create())
        other, other_version = self.lock_brief(self.create())
        self.assertNotEqual(version["fingerprint"], other_version["fingerprint"])
        with self.assertRaisesRegex(ValueError, "current locked study brief"):
            self.propose(project, brief_fingerprint=other_version["fingerprint"], plan_id=version["based_on"]["plan_id"])
        self.brief_action(project, "reopen")
        with self.assertRaisesRegex(ValueError, "current locked study brief"):
            self.propose(self.current(project), brief_fingerprint=version["fingerprint"])
        self.worker.assert_not_called()
        self.assertEqual(experiment_design.state(self.store, other["id"])["revision"], 0)

    def test_legacy_plan_client_remains_available_and_is_logged(self):
        project = self.create()
        plan = frame.state(self.store, project)["recommendations"][0]["plan_id"]
        with (patch.object(experiment_design, "DESIGN_SEND", side_effect=OSError("Offline provider")),
              self.assertLogs("evolab.experiment_design", level="INFO") as log):
            state = self.propose(project, plan_id=plan)
        self.assertEqual(state["draft"]["plan_id"], plan)
        self.assertNotIn("brief_fingerprint", state["draft"])
        self.assertIn("requested proposals with plan_id", log.output[0])
        self.assertNotIn(plan, log.output[0])

    def test_chart_mapping_preserves_dates_requirements_and_fingerprint(self):
        project, version = self.lock_brief(self.create(study_types.CLINICAL))
        state = clinical_design.state(self.store, project)
        fields = state["brief_prefill"]["fields"]
        self.assertEqual(fields["inclusion"], "Adults")
        self.assertEqual((fields["exposure"], fields["comparison"]), ("Light signal", "Ordinary handling"))
        self.assertEqual((fields["study_start"], fields["study_end"]), ("2020-01-01", "2021-06-01"))
        self.assertEqual((fields["outcome"], fields["outcome_window"]), ("Decision accuracy\nCorrect choices on the main task", "Day 14"))
        self.assertEqual(fields["secondary_analyses"], "Response latency")
        self.assertNotIn("ethics_approval", fields)
        self.assertNotIn("consent_status", fields)
        self.assertTrue(state["brief_prefill"]["notes"]["approvals"])
        payload = {key: state[key] for key in ("revision", "review_id", "question_fingerprint")}
        payload.update(protocol={**PROTOCOL, **fields}, brief_fingerprint=version["fingerprint"])
        state = clinical_design.save(self.store, project["id"], payload, locking=True)
        saved = state["versions"][-1]
        self.assertEqual((saved["brief_fingerprint"], saved["journey_based_on"]), (version["fingerprint"], [version["fingerprint"]]))
        self.assertEqual(saved["protocol"]["ethics_status"], "pending")

    def test_only_explicit_current_replacement_reseeds_and_archives_an_unlocked_chart_draft(self):
        project, first = self.lock_brief(self.create(study_types.CLINICAL))
        project_id = project["id"]
        state = clinical_design.state(self.store, project)
        context = {key: state[key] for key in ("revision", "review_id", "question_fingerprint")}
        old_protocol = {**PROTOCOL, "ethics_approval": "Old planning reference", "consent_waiver": "Old consent details"}
        first_draft = clinical_design.save(self.store, project_id, {**context, "protocol": old_protocol,
                                                                  "brief_fingerprint": first["fingerprint"]})["draft"]
        reopened = self.brief_action(project, "reopen")["draft"]["brief"]
        reopened["primary_outcome"]["name"] = "New primary outcome"
        self.brief_action(project, "edit", brief=reopened)
        second = self.brief_action(project, "lock", confirm=True)["active"]
        current = clinical_design.state(self.store, self.current(project))
        self.assertFalse(current["can_lock"])
        replacement = {**context, "brief_fingerprint": second["fingerprint"], "replace_from_brief": True}
        with self.assertRaisesRegex(ValueError, "changed. Reopen"):
            clinical_design.save(self.store, project_id, replacement)
        replacement["revision"] = current["revision"]
        with self.assertRaisesRegex(ValueError, "Update from Frame"):
            clinical_design.save(self.store, project_id, replacement, locking=True)
        normal = {key: value for key, value in replacement.items() if key != "replace_from_brief"}
        with self.assertRaisesRegex(ValueError, "belongs to a different study brief"):
            clinical_design.save(self.store, project_id, {**normal, "protocol": old_protocol})
        updated = clinical_design.save(self.store, project_id, replacement)
        self.assertEqual(updated["draft_history"][-1]["draft"], first_draft)
        self.assertFalse(updated["versions"])
        draft = updated["draft"]
        self.assertEqual(draft["brief_fingerprint"], second["fingerprint"])
        self.assertTrue(draft["protocol"]["outcome"].startswith("New primary outcome"))
        self.assertEqual((draft["protocol"]["ethics_approval"], draft["protocol"]["consent_waiver"]), ("", ""))
        self.assertIsNone(draft["power"])

    def test_tabular_brief_cannot_be_used_as_animal_design(self):
        project, version = self.lock_brief(self.create(), own=True, route="user_data")
        self.assertEqual(brief_design.present(self.store, project)["brief"]["builder"], "tabular")
        with self.assertRaisesRegex(ValueError, "Design tool for the route"):
            self.propose(project, brief_fingerprint=version["fingerprint"])
        self.worker.assert_not_called()

    def test_overlap_and_review_compare_the_brief_prior_receipts_with_actual_design(self):
        project, version = self.lock_brief(self.create(), own=True, prior=True)
        state = self.propose(project, brief_fingerprint=version["fingerprint"])
        self.assertEqual(state["overlaps"]["draft"], {"pmid": "12345678", "label": "Prior comparison",
                                                      "scope": "brief_main_comparison", "from_brief": True})
        context = SimpleNamespace(project=self.current(project), store=self.store, run_id=None)
        review = design_review.inspect_design(context, {})
        self.assertEqual(review["fields"]["brief_pitfalls"], "Check whether blinding was possible")
        self.assertIn("3 score points", review["fields"]["brief_power_target"])
        self.assertEqual(review["brief_meaningful_difference"], {"value": 3, "unit": "score points", "unknown": False})
        novelty_inputs = novelty.design_context(context, {})
        self.assertEqual(novelty_inputs["brief_prior_citations"], ["PMID 12345678"])
        data_policy.inspect_value(novelty_inputs, "user_text", lambda text: False)
        changed = deepcopy(state["draft"])
        changed["arms"][1]["intervention"] = "Different light exposure"
        result = design_workflow.save_design(self.store, self.current(project), {"revision": state["revision"], "design": changed}, False)
        self.assertIsNone(result["overlaps"]["draft"])

    def test_timed_source_sensitivity_cannot_reduce_enrolment_on_an_incompatible_scale(self):
        project, version = self.lock_brief(self.create(), own=True)
        self.propose(project, brief_fingerprint=version["fingerprint"])
        project = self.current(project)
        project["experiment_design"]["draft"]["n_per_group"] = 120
        context = SimpleNamespace(project=project, store=self.store)
        fit_inputs = {"means": [0.0, 4.0], "sds": [1.0, 1.0], "source": "Verified source", "receipts": []}
        with (patch.object(verified_power.extraction, "review", return_value={"verified": []}),
              patch.object(verified_power, "_contexts", return_value={("10", 14.0, "ms"): fit_inputs})):
            report = verified_power.calculate(context, {})
        self.assertEqual(report["status"], "calculated")
        self.assertTrue(report["sensitivity"])
        self.assertFalse(report["reductions"])
        self.assertTrue(any("target contrast and units" in text for text in report["assumptions"]))
