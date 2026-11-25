import base64
import csv
import io
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import patch

from openpyxl import load_workbook

from evolab import clinical_data, clinical_design, experiment_design, lifecycle, openai_review
from evolab.storage import Store, read_json, write_json
from test_clinical_design import PROTOCOL


FIELDS = [
    {"key": "severity", "label": "Baseline severity", "role": "confounder", "type": "integer",
     "unit": "score", "minimum": 0, "maximum": 10},
    {"key": "initial_measurement", "label": "Initial measurement", "role": "baseline", "type": "number",
     "unit": "IU/L", "minimum": 0, "maximum": 1500, "pair": "marker"},
    {"key": "last_measurement", "label": "Last measurement", "role": "followup", "type": "number",
     "unit": "IU/L", "minimum": 0, "maximum": 1500, "pair": "marker"},
]
ROW = {"record_code": "TEMP-879", "group": "exposed", "outcome_event": "Yes", "age": 97,
       "index_date": "2022-11-23", "event_date": "2022-11-24", "followup_date": "2022-11-29", "severity": 3}


class ClinicalDataTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.store = Store(workspace.name)
        project = lifecycle.create(self.store, "Is an admission marker associated with transfer?", "clinical_retrospective")
        self.identifier = project["id"]
        self.root = lifecycle.project_dir(self.store, self.identifier)
        self.data_folder = self.root / "clinical-data"
        ask_fields = {**dict.fromkeys(lifecycle.FIELDS, ""), "population": "adults", "exposure": "admission marker",
                      "comparison": "marker in range", "outcomes": "critical care transfer", "time_frame": "seven days"}
        lifecycle.confirm(self.store, self.identifier, {"fields": ask_fields, "query": "admission marker"})

    @property
    def project(self):
        return lifecycle.load(self.store, self.identifier)

    def lock(self, **updates):
        state = clinical_design.state(self.store, self.project)
        request = {key: state[key] for key in ("revision", "review_id", "question_fingerprint")}
        return clinical_design.save(self.store, self.identifier,
                                    {**request, "protocol": PROTOCOL, "collection_fields": FIELDS, **updates},
                                    locking=True)["versions"][-1]

    def payload(self, **inputs):
        return {"fingerprint": clinical_data.state(self.store, self.project)["fingerprint"], "data_kind": "real", **inputs}

    def preview(self, payload):
        return clinical_data.preview(self.store, self.project, payload)

    def save(self, payload, **options):
        return clinical_data.confirm(self.store, self.identifier, {**payload, **options, "preview_token": self.preview(payload)["preview_token"]})

    def load(self, dataset_id):
        return clinical_data.load_dataset(self.store, self.project, dataset_id)

    def test_no_raw_values_leak_to_metadata_responses_disk_or_ai(self):
        self.lock(time_to_event=True, analysis_plan={"adjust_age": True})
        private = {"Patient name": "Terry Sentinel", "Hospital number": "PATIENT-SENTINEL-898",
                   "Phone": "+000-999999", "Address": "18 Sentinel Avenue", "Free notes": "ALSO-PRIVATE"}
        request = self.payload(records=[{**ROW, **private}])
        with patch.object(openai_review.ai_gateway, "complete", side_effect=AssertionError("Clinical intake used AI")) as ai, patch(
                "urllib.request.urlopen", side_effect=AssertionError("Clinical intake used the network")) as send:
            review, metadata = self.preview(request), self.save(request)
            self.load(metadata["id"])
            state = clinical_data.state(self.store, self.project)
            ai.assert_not_called()
            send.assert_not_called()
        self.assertEqual(review["dropped_columns"], len(private))
        self.assertEqual(review["age_90_plus"], 1)
        contents = (self.data_folder / f"{metadata['id']}.json").read_text()
        for raw in (*private, *private.values(), ROW["record_code"], ROW["index_date"], ROW["event_date"], ROW["followup_date"]):
            self.assertNotIn(raw, contents + json.dumps([review, metadata, state]))
        self.assertNotIn("rows", metadata)
        self.assertNotIn("rows", state["datasets"][0])
        dataset = self.load(metadata["id"])
        self.assertEqual(dataset["rows"], [{"group": "exposed", "outcome_event": 1, "age": 90, "age_90_plus": True,
                                            "event_days": 1, "followup_days": 6, "severity": 3, "initial_measurement": None,
                                            "last_measurement": None}])
        self.assertEqual(next(field for field in dataset["schema"]["fields"] if field["key"] == "age")["role"], "confounder")

    def test_fix_list_reports_missing_ranges_duplicate_codes_and_date_order(self):
        self.lock(time_to_event=True)
        request = self.payload(records=[ROW, {**ROW, "group": "", "outcome_event": 0, "severity": 40,
                                               "followup_date": "2021-11-20", "event_date": "2021-11-22"},
                                        {**ROW, "record_code": "TEMP-880", "index_date": "2021-11-23", "event_date": ""}])
        review = self.preview(request)
        self.assertFalse(review["can_save"])
        problems = {(item["row"], item["field"], item["code"]) for item in review["issues"]}
        self.assertTrue({(2, "group", "missing"), (2, "severity", "invalid"), (2, "followup_date", "date_order"),
                         (2, "event_date", "date_order"), (2, "event_date", "event_status"), (2, "record_code", "duplicate_code"),
                         (3, "index_date", "study_period"), (3, "event_date", "missing")} <= problems)
        with self.assertRaisesRegex(ValueError, "Fix the listed"):
            self.save(request)
        self.assertFalse(self.data_folder.exists())

    def test_csv_import_warns_about_future_and_after_study_end_dates(self):
        today = date.today()
        day = lambda offset: (today + timedelta(days=offset)).isoformat()
        self.lock(protocol={**PROTOCOL, "study_start": day(-30), "study_end": day(-1)})
        row = {**ROW, "index_date": day(-2), "event_date": day(0), "followup_date": day(1)}
        stream = io.StringIO(newline="")
        writer = csv.DictWriter(stream, fieldnames=row)
        writer.writeheader()
        writer.writerow(row)
        request = self.payload(filename="review.csv", data=base64.b64encode(stream.getvalue().encode()).decode())
        validation = self.preview(request)
        self.assertTrue(validation["can_save"])
        self.assertTrue(validation["warnings_require_ack"])
        self.assertEqual({(item["field"], item["code"], item["severity"]) for item in validation["issues"]}, {
            ("event_date", "after_study_end", "warning"), ("followup_date", "future_date", "warning"),
            ("followup_date", "after_study_end", "warning"),
        })
        with self.assertRaisesRegex(ValueError, "acknowledge the validation warnings"):
            self.save(request)
        saved = self.load(self.save(request, acknowledge_warnings=True)["id"])
        self.assertEqual((saved["rows"][0]["event_days"], saved["rows"][0]["followup_days"]), (2, 3))

        review = self.preview(self.payload(records=[{**row, "index_date": day(1), "event_date": day(2), "followup_date": day(3)}]))
        self.assertFalse(review["can_save"])
        self.assertIn(("index_date", "study_period", "error"), {
            (item["field"], item["code"], item["severity"]) for item in review["issues"]
        })
        self.assertEqual({item["field"] for item in review["issues"] if item["code"] == "future_date"},
                         {"index_date", "followup_date", "event_date"})

    def test_age_warnings_use_protocol_criteria_before_top_coding(self):
        self.lock(protocol={**PROTOCOL, "inclusion": "Adults aged 18–95 years. Require consent or a waiver."})
        rows = [{**ROW, "record_code": f"case-{age}", "age": age} for age in (18, 95, 16, 97)]
        review = self.preview(self.payload(records=rows))
        self.assertTrue(review["can_save"])
        self.assertEqual({item["row"] for item in review["issues"] if item["code"] == "age_eligibility"}, {3, 4})
        self.lock(protocol={**PROTOCOL, "inclusion": "Age > 18 and < 65 years."}, reason="Narrow the eligibility range.")
        for age, warning in ((18, True), (19, False), (64, False), (65, True), ("90+", True)):
            with self.subTest(age=age):
                validation = self.preview(self.payload(records=[{**ROW, "age": age}]))
                self.assertEqual(any(item["code"] == "age_eligibility" for item in validation["issues"]), warning)
        self.lock(protocol={**PROTOCOL, "inclusion": "Adults between 95 and 100 years old."}, reason="Check top coded ages.")
        validation = self.preview(self.payload(records=[{**ROW, "age": "90+"}]))
        self.assertFalse(any(item["code"] == "age_eligibility" for item in validation["issues"]))

    def test_ambiguous_or_non_year_constraints_do_not_guess_age_range(self):
        for criteria in ("Adults admitted within 18–65 days.", "Children aged 6–24 months.", "Age 18.5–65 years.",
                         "Children aged 6–24 (months).", "Children aged 6–24 mo.", "Patients 2 to 3 years after diagnosis.",
                         "Patients aged 18–65 or aged 75–80.", "Adults aged 30–65. An additional subgroup was 70–80 years old."):
            with self.subTest(criteria=criteria):
                self.assertIsNone(clinical_data._inclusion_age_range(criteria))
        self.assertEqual(clinical_data._inclusion_age_range("Adults 18–65 years."), (18, 65))

    def test_preview_binds_exact_payload_and_lock(self):
        self.lock()
        request = self.payload(records=[{**ROW, "full name": "Removed one"}])
        token = self.preview(request)["preview_token"]
        self.assertFalse(self.data_folder.exists())
        with self.assertRaisesRegex(ValueError, "Validate this exact"):
            clinical_data.confirm(self.store, self.identifier, {**request, "records": [{**ROW, "full name": "Removed two"}],
                                                                 "preview_token": token})
        first = self.save(request)
        self.assertEqual(first, self.save(request))
        self.lock(protocol={**PROTOCOL, "outcome_window": "Three days"}, reason="Update follow-up window.")
        with self.assertRaisesRegex(ValueError, "locked protocol changed"):
            self.preview(request)
        with self.assertRaisesRegex(ValueError, "earlier protocol"):
            self.load(first["id"])
        self.assertFalse(clinical_data.state(self.store, self.project)["datasets"][0]["current"])

    def test_form_append_requires_warning_approval_and_keeps_original_immutable(self):
        self.lock()
        original = self.save(self.payload(records=[ROW]))
        request = self.payload(records=[{**ROW, "record_code": "temp-distinct"}], append_to=original["id"])
        review = self.preview(request)
        self.assertTrue(review["warnings_require_ack"])
        self.assertEqual(review["issues"][0]["code"], "possible_duplicate")
        with self.assertRaisesRegex(ValueError, "different people"):
            self.save(request)
        new = self.save(request, acknowledge_warnings=True)
        self.assertEqual(new["row_count"], 2)
        self.assertEqual(new["parent_id"], original["id"])
        self.assertEqual(self.load(original["id"])["row_count"], 1)
        with self.assertRaisesRegex(ValueError, "separate datasets"):
            self.preview({**request, "data_kind": "synthetic"})

    def test_read_after_tampering_fails_immutable_check(self):
        self.lock()
        saved = self.save(self.payload(records=[ROW]))
        path = self.data_folder / f"{saved['id']}.json"
        dataset = read_json(path)
        dataset["rows"][0]["outcome_event"] = 0
        write_json(path, dataset)
        with self.assertRaisesRegex(ValueError, "fingerprint check"):
            self.load(saved["id"])

    def test_excel_and_google_forms_csv_round_trip_and_codebook(self):
        self.lock()
        _, _, csv_data = clinical_data.template(self.store, self.project, "csv")
        _, _, xlsx_data = clinical_data.template(self.store, self.project, "xlsx")
        _, _, guide = clinical_data.template(self.store, self.project, "forms")
        _, _, codebook = clinical_data.template(self.store, self.project, "codebook")
        self.assertIn(b"Google Forms", guide)
        self.assertIn(b"IU/L", codebook)
        headings = list(csv.reader(io.StringIO(csv_data.decode())))[0]
        workbook = load_workbook(io.BytesIO(xlsx_data))
        sheet = workbook.active
        self.assertEqual([cell.value for cell in sheet[1]], headings)
        self.assertIn("Codebook", workbook.sheetnames)
        sheet.append([datetime.fromisoformat(ROW[key]) if key.endswith("_date") else ROW.get(key) for key in headings])
        binary = io.BytesIO()
        workbook.save(binary)
        workbook.close()
        csv_response = io.StringIO(newline="")
        writer = csv.writer(csv_response)
        writer.writerow(["Timestamp", "Study group", "Primary outcome occurred", "Age at index", "Index date", "Last follow-up date"])
        writer.writerow(["11/24/2022 17:00:01", "comparison", "No", "90+", "11/24/2022", "11/25/2022"])
        for suffix, data in ((".csv", csv_response.getvalue().encode()), (".xlsx", binary.getvalue())):
            with self.subTest(suffix=suffix):
                request = self.payload(filename=f"person-name{suffix}", data=base64.b64encode(data).decode())
                metadata = self.save(request)
                self.assertEqual(metadata["source"], "file")
                self.assertEqual(metadata["row_count"], 1)
                self.assertNotIn("person-name", json.dumps(self.load(metadata["id"])))

    def test_demo_is_deterministic_separate_and_labelled(self):
        self.lock(time_to_event=True)
        demo = self.payload(demo=True, data_kind="synthetic")
        review = self.preview(demo)
        self.assertTrue(review["can_save"])
        self.assertEqual(review["row_count"], 200)
        metadata = self.save(demo, acknowledge_warnings=True)
        self.assertEqual(metadata, self.save(demo, acknowledge_warnings=True))
        self.assertEqual(metadata["stamp"], clinical_data.DEMO_STAMP)
        self.assertEqual({row["group"] for row in self.load(metadata["id"])["rows"]}, {"exposed", "comparison"})
        with self.assertRaisesRegex(ValueError, "separate labelled"):
            self.preview({**demo, "data_kind": "real"})

    def test_legacy_protocol_preserves_fingerprint_and_needs_no_amendment_for_base_schema(self):
        self.assertFalse(clinical_data.state(self.store, self.project)["available"])
        version = self.lock(collection_fields=[], analysis_plan={}, time_to_event=False)
        project = self.project
        legacy = {key: value for key, value in version.items()
                  if key not in ("collection_fields", "analysis_plan", "time_to_event", "fingerprint")}
        legacy["fingerprint"] = experiment_design._hash(legacy)
        project["clinical_design"]["versions"] = [legacy]
        write_json(self.root / "project.json", project)
        state = clinical_data.state(self.store, self.project)
        self.assertEqual(state["fingerprint"], legacy["fingerprint"])
        self.assertEqual(len(state["schema"]["fields"]), 7)
        self.assertEqual(self.lock(collection_fields=[]), legacy)

    def test_protocol_rejects_identifier_fields_and_incomplete_pairs(self):
        for fields in ([{**FIELDS[0], "key": "hospital_number"}], FIELDS[:-1],
                       [{**FIELDS[0], "label": "Hospital No"}], [{**FIELDS[0], "key": "medicalrecordnumber"}],
                       [{**FIELDS[0], "label": "Study arm"}], [{**FIELDS[0], "type": "text"}]):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.lock(collection_fields=fields)
        with self.assertRaisesRegex(ValueError, "requires a cohort"):
            self.lock(analysis_plan={"sampling": "outcome_selected"}, time_to_event=True)


if __name__ == "__main__":
    unittest.main()
