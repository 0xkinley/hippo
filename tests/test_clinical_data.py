import csv
import io
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import patch

from openpyxl import load_workbook

from evolab import clinical_browser, clinical_data, clinical_design, clinical_workflow, experiment_design, lifecycle, openai_review
from evolab.storage import Store, write_json
from clinical_fixtures import APPROVED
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
        self.locked = clinical_design.save(self.store, self.identifier,
                                    {**request, "protocol": APPROVED, "collection_fields": FIELDS, **updates},
                                    locking=True)["versions"][-1]
        self.session = clinical_browser.Session(self.locked, "ab" * 32, 5)
        return self.locked

    def record(self, row, kind="real"):
        return self.session.call("record", {"data_kind": kind, "attested": kind == "real", "record": row})

    def file(self, data, format="csv", kind="real"):
        return self.session.call("file", {"data_kind": kind, "attested": kind == "real", "format": format}, data)

    def run_analysis(self, acknowledge=False):
        return self.session.call("run", {"attested": self.session.kind == "real", "acknowledge_warnings": acknowledge})

    def test_no_raw_values_leak_to_reviews_packages_disk_or_ai(self):
        self.lock(time_to_event=True, analysis_plan={"adjust_age": True})
        private = {"Patient name": "Terry Sentinel", "Hospital number": "PATIENT-SENTINEL-898",
                   "Phone": "+000-999999", "Address": "18 Sentinel Avenue", "Free notes": "ALSO-PRIVATE"}
        with patch.object(openai_review.ai_gateway, "complete", side_effect=AssertionError("Clinical intake used AI")) as ai, patch(
                "urllib.request.urlopen", side_effect=AssertionError("Clinical intake used the network")) as send:
            review = self.record({**ROW, **private})
            processed = self.run_analysis()
            ai.assert_not_called()
            send.assert_not_called()
        self.assertEqual(review["dropped_columns"], len(private))
        self.assertEqual(review["age_90_plus"], 1)
        self.assertFalse(self.data_folder.exists())
        serialized = json.dumps([review, processed, self.session.call("csv", {})])
        for raw in (*private, *private.values(), ROW["record_code"], ROW["index_date"], ROW["event_date"], ROW["followup_date"]):
            self.assertNotIn(raw, serialized)
        for key in private:
            self.assertNotIn(key, self.session.raw[0][1])
        self.assertNotIn(ROW["record_code"], json.dumps(self.session.raw))
        self.assertEqual(self.session.rows, [{"group": "exposed", "outcome_event": 1, "age": 90, "age_90_plus": True,
                                             "event_days": 1, "followup_days": 6, "severity": 3, "initial_measurement": None,
                                             "last_measurement": None}])
        self.assertEqual(next(f for f in self.session.schema["fields"] if f["key"] == "age")["role"], "confounder")

    def test_fix_list_reports_missing_ranges_duplicate_codes_and_date_order(self):
        self.lock(time_to_event=True)
        self.record(ROW)
        self.record({**ROW, "group": "", "outcome_event": 0, "severity": 40,
                     "followup_date": "2021-11-20", "event_date": "2021-11-22"})
        review = self.record({**ROW, "record_code": "TEMP-880", "index_date": "2021-11-23", "event_date": ""})
        self.assertFalse(review["can_save"])
        problems = {(item["row"], item["field"], item["code"]) for item in review["issues"]}
        self.assertTrue({(2, "group", "missing"), (2, "severity", "invalid"), (2, "followup_date", "date_order"),
                         (2, "event_date", "date_order"), (2, "event_date", "event_status"), (2, "record_code", "duplicate_code"),
                         (3, "index_date", "study_period"), (3, "event_date", "missing")} <= problems)
        with self.assertRaisesRegex(ValueError, "Fix the listed"):
            self.run_analysis()
        self.assertFalse(self.data_folder.exists())

    def test_csv_import_warns_about_future_and_after_study_end_dates(self):
        today = date.today()
        day = lambda offset: (today + timedelta(days=offset)).isoformat()
        self.lock(protocol={**APPROVED, "study_start": day(-30), "study_end": day(-1)})
        row = {**ROW, "index_date": day(-2), "event_date": day(0), "followup_date": day(1)}
        stream = io.StringIO(newline="")
        writer = csv.DictWriter(stream, fieldnames=row)
        writer.writeheader()
        writer.writerow(row)
        validation = self.file(stream.getvalue().encode())
        self.assertTrue(validation["can_save"])
        self.assertTrue(validation["warnings_require_ack"])
        self.assertEqual({(item["field"], item["code"], item["severity"]) for item in validation["issues"]}, {
            ("event_date", "after_study_end", "warning"), ("followup_date", "future_date", "warning"),
            ("followup_date", "after_study_end", "warning"),
        })
        with self.assertRaisesRegex(ValueError, "acknowledge the validation warnings"):
            self.run_analysis()
        self.run_analysis(acknowledge=True)
        self.assertEqual((self.session.rows[0]["event_days"], self.session.rows[0]["followup_days"]), (2, 3))

        review = self.record({**row, "index_date": day(1), "event_date": day(2), "followup_date": day(3)})
        self.assertFalse(review["can_save"])
        self.assertIn(("index_date", "study_period", "error"), {
            (item["field"], item["code"], item["severity"]) for item in review["issues"]
        })
        self.assertEqual({item["field"] for item in review["issues"] if item["code"] == "future_date"},
                         {"index_date", "followup_date", "event_date"})

    def test_age_warnings_use_protocol_criteria_before_top_coding(self):
        self.lock(protocol={**APPROVED, "inclusion": "Adults aged 18–95 years. Require consent or a waiver."})
        rows = [{**ROW, "record_code": f"case-{age}", "age": age} for age in (18, 95, 16, 97)]
        for row in rows:
            review = self.record(row)
        self.assertTrue(review["can_save"])
        self.assertEqual({item["row"] for item in review["issues"] if item["code"] == "age_eligibility"}, {3, 4})
        self.lock(protocol={**APPROVED, "inclusion": "Age > 18 and < 65 years."}, reason="Narrow the eligibility range.")
        for age, warning in ((18, True), (19, False), (64, False), (65, True), ("90+", True)):
            with self.subTest(age=age):
                self.session = clinical_browser.Session(self.locked, "ab" * 32, 5)
                validation = self.record({**ROW, "age": age})
                self.assertEqual(any(item["code"] == "age_eligibility" for item in validation["issues"]), warning)
        self.lock(protocol={**APPROVED, "inclusion": "Adults between 95 and 100 years old."}, reason="Check top coded ages.")
        validation = self.record({**ROW, "age": "90+"})
        self.assertFalse(any(item["code"] == "age_eligibility" for item in validation["issues"]))

    def test_ambiguous_or_non_year_constraints_do_not_guess_age_range(self):
        for criteria in ("Adults admitted within 18–65 days.", "Children aged 6–24 months.", "Age 18.5–65 years.",
                         "Children aged 6–24 (months).", "Children aged 6–24 mo.", "Patients 2 to 3 years after diagnosis.",
                         "Patients aged 18–65 or aged 75–80.", "Adults aged 30–65. An additional subgroup was 70–80 years old."):
            with self.subTest(criteria=criteria):
                self.assertIsNone(clinical_data._inclusion_age_range(criteria))
        self.assertEqual(clinical_data._inclusion_age_range("Adults 18–65 years."), (18, 65))

    def test_reimport_round_trips_corrected_rows_and_salted_fingerprint(self):
        self.lock()
        review = self.file(b"Study group,Age at index,Index date,Primary outcome occurred,Last follow-up date\nexposed,126,2022-10-01,0,2022-10-11\n")
        self.assertFalse(review["can_save"])
        self.session.call("fix", {"row": 2, "field": "age", "value": "97"})
        self.record({**ROW, "group": "comparison", "initial_measurement": 103.2})
        first = self.run_analysis()["package"]["dataset_fingerprint"]
        exported = self.session.call("csv", {})
        self.assertNotIn("index_date", exported)
        self.assertNotIn("record_code", exported)
        self.assertIn("followup_days", exported)
        self.assertIn("90+", exported)
        self.assertTrue(exported.startswith("hippo_deidentified_v1_"))
        legacy = exported.replace("hippo_deidentified_v1_", "evolab_deidentified_v1_", 1)
        self.file(legacy.encode())
        self.assertEqual(self.run_analysis()["package"]["dataset_fingerprint"], first)
        lines = exported.splitlines()
        self.file(("\n".join([lines[0], *reversed(lines[1:])])).encode())
        self.assertEqual(self.run_analysis()["package"]["dataset_fingerprint"], first)
        self.assertNotEqual(clinical_browser.dataset_fingerprint(self.session.rows, "cd" * 32), first)
        self.session.call("fix", {"row": 2, "field": "group", "value": "exposed"})
        self.assertNotEqual(self.run_analysis()["package"]["dataset_fingerprint"], first)

    def test_record_append_requires_warning_acknowledgement_and_separate_sources(self):
        self.lock()
        self.record(ROW)
        review = self.record({**ROW, "record_code": "temp-distinct"})
        self.assertTrue(review["warnings_require_ack"])
        self.assertEqual(review["issues"][0]["code"], "possible_duplicate")
        with self.assertRaisesRegex(ValueError, "acknowledge the validation warnings"):
            self.run_analysis()
        result = self.run_analysis(acknowledge=True)
        self.assertEqual(result["exact"]["flow"]["included"], 2)
        with self.assertRaisesRegex(ValueError, "before changing"):
            self.record(ROW, kind="synthetic")

    def test_rejected_file_clears_preceding_validation_and_attestation_is_required(self):
        self.lock()
        self.record(ROW)
        with self.assertRaises(ValueError):
            self.file(b"")
        with self.assertRaisesRegex(ValueError, "Fix the listed"):
            self.run_analysis()
        with self.assertRaisesRegex(ValueError, "attestation"):
            self.session.call("record", {"record": ROW, "data_kind": "real"})
        self.record(ROW)
        with self.assertRaisesRegex(ValueError, "attestation"):
            self.session.call("run", {})
        self.lock(protocol=PROTOCOL, reason="Use synthetic practice while an amended submission is pending.")
        with self.assertRaisesRegex(ValueError, "attestation"):
            self.record(ROW)
        self.assertTrue(self.record(ROW, kind="synthetic")["can_save"])

    def test_excel_and_google_forms_csv_round_trip_and_codebook(self):
        self.lock()
        _, _, csv_data = clinical_data.template(self.locked, "csv")
        _, _, xlsx_data = clinical_data.template(self.locked, "xlsx")
        _, _, guide = clinical_data.template(self.locked, "forms")
        _, _, codebook = clinical_data.template(self.locked, "codebook")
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
                review = self.file(data, suffix.lstrip("."))
                self.assertEqual(review["row_count"], 1)
                self.assertTrue(review["can_save"])
                self.assertTrue(self.run_analysis()["package"])

    def test_demo_is_deterministic_separate_and_labelled(self):
        self.lock(time_to_event=True)
        review = self.session.call("demo", {})
        self.assertTrue(review["can_save"])
        self.assertEqual(review["row_count"], 200)
        self.assertEqual(review["stamp"], clinical_data.DEMO_STAMP)
        package = self.run_analysis(acknowledge=True)["package"]
        self.session.call("demo", {})
        self.assertEqual(package, self.run_analysis(acknowledge=True)["package"])
        self.assertEqual(package["data_kind"], "synthetic")
        exported = self.session.call("csv", {"acknowledge_warnings": True})
        self.session = clinical_browser.Session(self.locked, "ab" * 32, 5)
        with self.assertRaisesRegex(ValueError, "different protocol or data source"):
            self.file(exported.encode(), kind="real")

    def test_demo_respects_short_study_and_locked_age_range(self):
        self.lock(protocol={**PROTOCOL, "inclusion": "Patients aged 18–24 years.",
                            "study_start": "2023-01-01", "study_end": "2023-01-05"}, time_to_event=True)
        review = self.session.call("demo", {})
        self.assertTrue(review["can_save"])
        self.assertFalse({"age_eligibility", "after_study_end"} & {issue["code"] for issue in review["issues"]})
        self.assertTrue(all(18 <= row["age"] <= 24 and 0 <= row["followup_days"] <= 4 for row in self.session.rows))
        self.assertEqual(self.run_analysis(acknowledge=True)["exact"]["flow"]["included"], 200)

    def test_legacy_protocol_preserves_fingerprint_and_needs_no_amendment_for_base_schema(self):
        self.assertFalse(clinical_workflow.state(self.store, self.project)["available"])
        version = self.lock(collection_fields=[], analysis_plan={}, time_to_event=False)
        project = self.project
        legacy = {key: value for key, value in version.items()
                  if key not in ("collection_fields", "analysis_plan", "time_to_event", "fingerprint")}
        legacy["fingerprint"] = experiment_design._hash(legacy)
        project["clinical_design"]["versions"] = [legacy]
        write_json(self.root / "project.json", project)
        state = clinical_workflow.state(self.store, self.project)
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
