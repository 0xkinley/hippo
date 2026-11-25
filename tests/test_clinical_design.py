import tempfile
import unittest
from unittest.mock import patch

from evolab import clinical_design, clinical_power, clinical_schema, experiment_design, lifecycle
from evolab.storage import Store, read_json, write_json


PROTOCOL = {
    "inclusion": "Adults with an eligible index admission.\nReview the first eligible admission only.",
    "exclusion": "Charts without a documented index admission time.",
    "study_start": "2022-01-01", "study_end": "2023-12-31",
    "exposure": "An elevated admission marker according to the chart's reference range.",
    "comparison": "Eligible records with an admission marker in range.",
    "outcome": "Any transfer to critical care recorded in the admission record.",
    "outcome_window": "Within seven days of the index admission.",
    "confounders": "Age and baseline severity.",
    "primary_analysis": "Adjusted logistic regression with a 95% confidence interval.",
    "secondary_analyses": "",
    "missing_data": "Tabulate missingness by group and prespecify a complete-case sensitivity analysis.",
    "ethics_status": "pending", "ethics_approval": "", "consent_status": "pending", "consent_waiver": "",
}


class ClinicalDesignTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.store = Store(work.name)
        self.project = lifecycle.create(self.store, "Is an admission marker associated with transfer?", "clinical_retrospective")
        self.identifier = self.project["id"]
        self.folder = lifecycle.project_dir(self.store, self.identifier)

    def confirm_question(self):
        self.fields = {**dict.fromkeys(lifecycle.FIELDS, ""), "population": "adults",
                       "exposure": "admission marker", "comparison": "marker within range",
                       "outcomes": "critical care transfer", "time_frame": "seven days"}
        self.project = lifecycle.confirm(self.store, self.identifier, {"fields": self.fields, "query": "admission marker"})

    def current(self):
        return clinical_design.state(self.store, lifecycle.load(self.store, self.identifier))

    def save(self, protocol, revision, locking=False, **values):
        state = self.current()
        return clinical_design.save(self.store, self.identifier,
                                    {"protocol": protocol, "revision": revision, "review_id": state["review_id"],
                                     "question_fingerprint": state["question_fingerprint"], **values},
                                    locking=locking)

    def test_confirmed_ask_prefill_and_partial_review_can_lock(self):
        initial = self.current()
        self.assertEqual((initial["revision"], initial["draft"], initial["versions"], initial["prefill"]["fields"]),
                         (0, None, [], {}))
        self.assertFalse(initial["can_lock"])
        editable = self.save({"inclusion": "Adults"}, 0)
        self.assertEqual(editable["draft"]["protocol"]["inclusion"], "Adults")
        with self.assertRaisesRegex(ValueError, "Confirm the research question"):
            self.save(PROTOCOL, 1, locking=True)
        self.confirm_question()
        lifecycle.update_stage(self.store, self.identifier, "know", {"status": "needs attention", "summary": "Partial review."})
        overview = self.current()
        self.assertTrue(overview["can_lock"])
        self.assertEqual(overview["review_id"], self.project["review_id"])
        self.assertEqual(overview["prefill"]["fields"]["outcome"], self.fields["outcomes"])
        labels = {"exposed_label": self.fields["exposure"], "comparison_label": self.fields["comparison"]}
        self.assertEqual({key: overview["prefill"]["fields"][key] for key in labels}, labels)
        self.assertEqual(overview["prefill"]["by"], "Confirmed Ask fields")
        self.assertEqual(overview["know_status"], "needs attention")
        saved = self.save(PROTOCOL, 1, locking=True)
        version = saved["versions"][0]
        self.assertEqual(version["protocol"], {**PROTOCOL, **labels})
        self.assertEqual(version["know_status"], "needs attention")
        self.assertEqual(version["review_id"], self.project["review_id"])
        self.assertEqual(version["by"], "Checked by researcher")
        self.assertEqual(len(version["fingerprint"]), 64)
        stages = lifecycle.load(self.store, self.identifier)["stages"]
        self.assertEqual(stages["design"]["status"], "done")
        self.assertEqual(stages["know"]["status"], "needs attention")
        self.assertEqual(stages["analyse"]["status"], "not started")
        self.assertTrue(any(item["item"] == "Study size" and item["status"] == "missing" for item in saved["checklist"]))

    def test_short_group_labels_are_distinct_and_locked_with_scientific_definitions(self):
        self.confirm_question()
        for edit, message in (({"exposed_label": "Very " * 10}, "between 0 and 40"),
                              ({"exposed_label": "High marker", "comparison_label": " HIGH  marker "}, "different short label"),
                              ({"exposed_label": "comparison"}, "only its own group"),
                              ({"comparison_label": "exposed"}, "only its own group")):
            with self.subTest(edit=edit), self.assertRaisesRegex(ValueError, message):
                self.save({**PROTOCOL, **edit}, 0, locking=True)
        labels = {"exposed_label": "High marker", "comparison_label": "Normal marker"}
        version = self.save({**PROTOCOL, **labels}, 0, locking=True)["versions"][0]
        schema = clinical_schema.describe(version)
        self.assertEqual(schema["group_labels"], {"exposed": "High marker", "comparison": "Normal marker"})
        self.assertEqual(schema["group_definitions"], {"exposed": PROTOCOL["exposure"], "comparison": PROTOCOL["comparison"]})
        self.assertEqual(self.save(PROTOCOL, 1, locking=True)["versions"], [version])

    def test_legacy_locked_protocol_without_labels_can_be_reopened_without_amendment(self):
        self.confirm_question()
        self.save(PROTOCOL, 0, locking=True)
        project_path = self.folder / "project.json"
        saved = read_json(project_path)
        version = saved["clinical_design"]["versions"][0]
        version["protocol"] = PROTOCOL.copy()
        del version["fingerprint"]
        version["fingerprint"] = experiment_design._hash(version)
        write_json(project_path, saved)
        reopened = self.save(PROTOCOL, 1, locking=True)
        self.assertEqual(reopened["versions"], [version])
        self.assertEqual(clinical_schema.describe(version)["group_labels"],
                         {"exposed": PROTOCOL["exposure"], "comparison": PROTOCOL["comparison"]})

    def test_incomplete_or_contradictory_fields_are_rejected_before_lock(self):
        self.confirm_question()
        for edit, message in (
            ({"study_end": "2021-12-31"}, "on or after"),
            ({"study_start": "2022-02-29"}, "valid date"),
            ({"study_end": "20231231"}, "year-month-day"),
            ({"outcome_window": ""}, "measurement window"),
            ({"ethics_status": "approved"}, "Approval or waiver reference"),
            ({"consent_status": "waived"}, "Consent waiver reference"),
            ({"consent_status": "unknown"}, "consent status"),
            ({"patient_rows": []}, "protocol fields"),
        ):
            with self.subTest(edit=edit), self.assertRaisesRegex(ValueError, message):
                self.save({**PROTOCOL, **edit}, 0, locking=True)
        self.assertEqual(self.current()["revision"], 0)

    def test_stale_search_context_cannot_lock(self):
        self.confirm_question()
        draft = self.save({"inclusion": "Adults"}, 0)
        project = lifecycle.load(self.store, self.identifier)
        project["question_structured"]["outcomes"] = "Duration of admission"
        write_json(self.folder / "project.json", project)
        with self.assertRaisesRegex(ValueError, "evidence search changed"):
            self.save(PROTOCOL, draft["revision"], locking=True, review_id=draft["review_id"],
                      question_fingerprint=draft["question_fingerprint"])
        self.assertEqual(self.current()["versions"], [])
        self.assertIn("draft", self.current()["notice"])

    def test_only_complete_dated_approval_or_waiver_enables_observed_records(self):
        self.confirm_question()
        for status, committee in (("approved", "Example Review Committee"), ("waiver", "")):
            protocol = {**PROTOCOL, "ethics_status": status, "ethics_committee": committee,
                        "ethics_date": "2025-01-09", "ethics_approval": "TEST-007"}
            with self.subTest(status=status):
                self.assertTrue(clinical_design.observed_allowed({"protocol": protocol}))
                for key in ("ethics_date", "ethics_approval", *(["ethics_committee"] if committee else [])):
                    self.assertFalse(clinical_design.observed_allowed({"protocol": {**protocol, key: ""}}))
                for date in ("2099-03-26", "2024-02-31", "20250109"):
                    self.assertFalse(clinical_design.observed_allowed({"protocol": {**protocol, "ethics_date": date}}))
                for old_status in ("exempt", "pending", ""):
                    self.assertFalse(clinical_design.observed_allowed({"protocol": {**protocol, "ethics_status": old_status}}))
        saved = self.save(protocol, 0, locking=True)["versions"][0]
        self.assertTrue(clinical_design.observed_allowed(saved))
        pending = self.save(PROTOCOL, 1, locking=True, reason="Approval changed.")["versions"][-1]
        self.assertFalse(clinical_design.observed_allowed(pending))
        self.assertTrue(clinical_design.observed_allowed(saved))

    def test_amendments_preserve_versions_and_reject_stale_edits(self):
        self.confirm_question()
        first = self.save(PROTOCOL, 0, locking=True)
        v1 = first["versions"][0]
        amended = {**PROTOCOL, "outcome_window": "Within three days of the index admission."}
        with self.assertRaisesRegex(ValueError, "reason for changing"):
            self.save(amended, 1)
        with self.assertRaisesRegex(ValueError, "changed"):
            self.save(amended, 0, reason="Update the predefined observation window.")
        draft = self.save(amended, 1, reason="Update the predefined observation window.")
        self.assertEqual(draft["versions"], [v1])
        self.assertEqual(draft["draft"]["reason"], "Update the predefined observation window.")
        second = self.save(amended, 2, locking=True)
        self.assertEqual(second["versions"][0], v1)
        self.assertEqual(second["versions"][1]["parent"], v1["fingerprint"])
        self.assertEqual(second["versions"][1]["reason"], draft["draft"]["reason"])
        self.assertEqual(self.save(amended, 3, locking=True)["versions"], second["versions"])

    def test_power_has_server_receipt_and_fingerprint_protects_it(self):
        self.confirm_question()
        inputs = {"method": "one_proportion", "rate_a": 0.2}
        assumptions = {**inputs, "alpha": 0.05}
        calculation = {"inputs": assumptions, "n_total": 100, "n_per_group": None, "refs": []}
        with patch.object(clinical_power, "sources", return_value=[]), patch.object(
                clinical_power, "estimate", return_value=calculation) as estimate:
            locked = self.save(PROTOCOL, 0, locking=True, power_inputs=inputs, power={"n_total": 1})
            estimate.assert_called_once_with(inputs, [])
        version = locked["versions"][0]
        self.assertEqual((version["power_inputs"], version["power"]["n_total"]), (assumptions, 100))
        self.assertTrue(any(item["item"] == "Study size" and item["status"] == "planned" for item in locked["checklist"]))
        path = self.folder / "project.json"
        altered = read_json(path)
        altered["clinical_design"]["versions"][0]["power"]["n_total"] = 10
        write_json(path, altered)
        with self.assertRaisesRegex(ValueError, "fingerprint"):
            self.current()

    def test_lab_projects_stay_outside_the_clinical_editor(self):
        lab = lifecycle.create(self.store, "How does a stimulus affect performance in mice?")
        with self.assertRaisesRegex(ValueError, "study from patient records"):
            clinical_design.state(self.store, lab)


if __name__ == "__main__":
    unittest.main()
