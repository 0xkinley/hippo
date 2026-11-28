"""Clinical journey fixtures and regression checks using only synthetic inputs."""

import tempfile
import unittest
from unittest.mock import patch

from clinical_fixtures import APPROVED, reference
from evolab import (clinical_design, clinical_rates, clinical_workflow, frame, journey, journey_changes, know_job,
                    lifecycle, manuscript, screening, study_brief, study_types)
from evolab.storage import Store, write_json
from test_clinical_design import PROTOCOL


def seed_clinical_evidence(store):
    project = lifecycle.create(store, "Synthetic practice: is an admission marker associated with critical care transfer?",
                               study_types.CLINICAL)
    fields = {**dict.fromkeys(lifecycle.FIELDS, ""), "population": "Eligible adult admissions", "exposure": "Elevated admission marker",
              "comparison": "Admission marker in range", "outcomes": "Critical care transfer",
              "time_frame": "2022-01-01 to 2023-12-31"}
    project = lifecycle.confirm(store, project["id"], {"fields": fields, "query": "admission marker AND transfer"})
    review = store.root / "review-plans" / project["review_id"]
    evidence = lifecycle.evidence_dir(store, project)
    passage = "Critical care transfer occurred in 12 of 60 patients within seven days."
    paper = {"pmid": "101", "title": "Synthetic source for chart-review practice", "digest": "clinical-practice-fixture",
             "author": "Fixture", "journal": "Fixture", "date": "2020", "abstract": [passage]}
    decision = {"status": "included", "reason": "Matches the practice review.", "digest": paper["digest"],
                "by": "fixture (AI, check before relying)", "producer": "EvoLab screening",
                "version": screening.VERSION, "design": "Retrospective cohort"}
    row = {**paper, "abstract": passage, "species": "human", "by": decision["by"], "status": "extracted", "producer": "EvoLab extraction",
           "confidence": "high", "key_numbers": [passage], "findings": [
               {"species": "human", "cell_system": "", "endpoint": fields["outcomes"], "intervention": fields["exposure"],
                "comparator": fields["comparison"], "time_point": "Within seven days", "direction": "unclear", "quote": passage}]}
    write_json(review / "pubmed.json", {"query": project["query"], "translation": project["query"],
                                       "searched_at": "2020-01-01", "records": [paper]})
    write_json(review / "screening.json", {"query": project["query"], "decisions": {paper["pmid"]: decision}})
    write_json(evidence / "evidence.json", {"rows": [row]})
    write_json(evidence / "know-job.json", {**know_job.IDLE, "status": "done", "step": "Complete", "total": 1,
                                          "screening_version": screening.VERSION, "review_id": project["review_id"]})
    return lifecycle.update_stage(store, project["id"], "know", {"status": "done", "summary": "Practice review complete."})


class ClinicalFrameFlowTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.store = Store(directory)
        for operation in ("evolab.ai_gateway._transport", "evolab.egress.open"):
            blocked = self.enterContext(patch(operation, side_effect=AssertionError("Unexpected network access")))
            self.addCleanup(blocked.assert_not_called)
        self.identifier = seed_clinical_evidence(self.store)["id"]

    def current(self):
        return lifecycle.load(self.store, self.identifier)

    def brief_action(self, action, **fields):
        state = study_brief.state(self.store, self.current())
        return study_brief.apply(self.store, self.identifier, {"action": action, "revision": state["revision"], **fields})

    def prepare_protocol(self, protocol=PROTOCOL):
        project = self.current()
        shortlist = frame.state(self.store, project)
        pinned = frame.apply(self.store, self.identifier, {
            "action": "idea", "revision": shortlist["revision"], "title": "Timely transfer in eligible adults",
            "fields": {key: project["question_structured"][key] for key in study_types.get(study_types.CLINICAL)["question_fields"]}})
        frame.apply(self.store, self.identifier,
                    {"action": "choose", "revision": pinned["revision"], "ref": pinned["pins"][0]["ref"]})
        brief = self.brief_action("start")["draft"]["brief"]
        brief.update(route="chart_review", primary_outcome={
            "name": "Critical care transfer", "definition": "Transfer documented in the admission record",
            "timing": "Within seven days of the index admission", "measurement": "Review the recorded transfer time"},
            hypothesis="Transfer is more common in patients with an elevated admission marker.",
            smallest_meaningful_difference={"unknown": True}, approvals=["Obtain applicable chart access approval"])
        self.brief_action("edit", brief=brief)
        locked_brief = self.brief_action("lock", confirm=True)["active"]
        design = clinical_design.state(self.store, self.current())
        fields = design["prefill"]["fields"]
        self.assertEqual(fields["outcome_window"], brief["primary_outcome"]["timing"])
        self.assertEqual(fields["study_start"], "2022-01-01")
        self.assertNotIn("ethics_status", fields)
        state = clinical_design.save(self.store, self.identifier, {
            **{key: design[key] for key in ("revision", "review_id", "question_fingerprint")},
            "brief_fingerprint": locked_brief["fingerprint"], "protocol": {**protocol, **fields},
        }, locking=True)
        version = state["versions"][-1]
        self.assertEqual(version["journey_source"]["fingerprint"], locked_brief["fingerprint"])
        self.assertEqual(journey.handoff(self.store, self.current(), "design")["next_stage"], "analyse")
        return version

    def match(self):
        state = clinical_rates.state(self.store, self.current())
        self.assertEqual(len(state["rates"]), 1)
        return {"fingerprint": state["fingerprint"], "rate_id": state["rates"][0]["id"], "group": "exposed",
                "population": "Eligible patients", "outcome": "Critical care transfer",
                "window": "Within seven days", "checked": True}

    def test_signed_frame_prefill_optional_rates_practice_and_write(self):
        version = self.prepare_protocol()
        expected = clinical_rates.save_match(self.store, self.identifier, self.match())
        self.assertEqual(expected["matches"][0]["events"], 12)
        workflow = clinical_workflow.state(self.store, self.current())
        self.assertTrue(workflow["available"])
        self.assertFalse(workflow["observed_allowed"])
        package, _ = reference(version, workflow["salt"])
        saved = clinical_workflow.save_result(self.store, self.current(), {"package": package, "attested": False},
                                              min_cell=5, account="fixture")
        project = self.current()
        self.assertEqual(journey.handoff(self.store, project, "analyse")["href"], "write/" + saved["id"])
        self.assertEqual(journey.present(self.store, project)["started_from"]["analyse"][0]["fingerprint"],
                         version["fingerprint"])
        draft = manuscript.generate(self.store, project, {"run_id": saved["id"]})["draft"]
        introduction = next(section for section in draft["sections"] if section["id"] == "introduction")
        self.assertTrue(any("Transfer is more common in patients" in row["text"] for row in introduction["paragraphs"]))
        self.assertEqual(draft["data_kind"], "synthetic")
        self.assertFalse(draft["publication_ready"])

    def test_reopen_blocks_new_work_until_keep_and_preserves_old_results(self):
        version = self.prepare_protocol()
        workflow = clinical_workflow.state(self.store, self.current())
        package, _ = reference(version, workflow["salt"])
        submission = {"package": package, "attested": False}
        saved = clinical_workflow.save_result(self.store, self.current(), submission, min_cell=5, account="fixture")
        match = self.match()
        self.brief_action("reopen")
        stale = clinical_workflow.state(self.store, self.current())
        self.assertFalse(stale["available"])
        self.assertEqual([item["id"] for item in stale["runs"]], [saved["id"]])
        self.assertEqual(clinical_workflow.result_view(self.store, self.current(), saved["id"]), saved)
        with self.assertRaisesRegex(ValueError, "Review what changed"):
            clinical_workflow.save_result(self.store, self.current(), submission, min_cell=5, account="fixture")
        with self.assertRaisesRegex(ValueError, "Review what changed"):
            clinical_rates.save_match(self.store, self.identifier, match)
        with self.assertRaisesRegex(ValueError, "Review what changed"):
            manuscript.generate(self.store, self.current(), {"run_id": saved["id"]})
        stale = journey.staleness(self.store, self.current())["design"]
        journey_changes.apply(self.store, self.identifier, {"stage": "design", "action": "keep",
                              "fingerprint": version["fingerprint"], "upstream_fingerprint": stale["new_fingerprint"],
                              "reason": "Keep working on the original comparison."})
        self.assertTrue(clinical_workflow.state(self.store, self.current())["available"])
        self.assertTrue(clinical_rates.save_match(self.store, self.identifier, match)["matches"])

    def test_outdated_optional_rates_leave_the_collection_handoff_ready(self):
        self.prepare_protocol()
        clinical_rates.save_match(self.store, self.identifier, self.match())
        with patch.object(clinical_rates, "catalog", return_value=[]):
            connection = journey.present(self.store, self.current())
        self.assertTrue(connection["staleness"]["simulate"]["stale"])
        self.assertTrue(connection["handoffs"]["simulate"]["ready"])
        self.assertEqual(connection["handoffs"]["simulate"]["next_stage"], "analyse")

    def test_a_pending_observed_result_cannot_be_saved_after_frame_changes(self):
        version = self.prepare_protocol(APPROVED)
        workflow = clinical_workflow.state(self.store, self.current())
        self.assertTrue(workflow["observed_allowed"])
        package, _ = reference(version, workflow["salt"], kind="real")
        self.brief_action("reopen")
        with self.assertRaisesRegex(ValueError, "Review what changed"):
            clinical_workflow.save_result(self.store, self.current(), {"package": package, "attested": True},
                                          min_cell=5, account="fixture")
        self.assertFalse(self.current().get("clinical_runs"))
