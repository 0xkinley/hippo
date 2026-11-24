"""Local measurement intake tests with synthetic fixtures."""

import csv
import io
import unittest

import openpyxl

from evolab import lab_data
from evolab.storage import VIRTUAL_MOUSE_STAMP


def lock():
    return {"fingerprint": "a" * 64, "version": 1, "design": {
        "primary_outcome": "Ejection fraction", "secondary_outcomes": ["Gene A", "Protein B"],
        "time_points": ["Baseline", "Day 21"], "arms": [{"name": "Vehicle"}, {"name": "Treatment"}],
        "n_per_group": 2, "reference_control": "Reference gene and loading control",
        "assays": {"Ejection fraction": "continuous", "Gene A": "qpcr", "Protein B": "western"},
        "analysis_plan": [{"outcome": "Gene A", "assessment_time": "Day 21"},
                          {"outcome": "Protein B", "assessment_time": "Day 21"}],
    }}


def source(csv_text, *, filename="lab.csv", kind="continuous", **options):
    return {"filename": filename, "kind": kind, "data": csv_text.encode("utf-8"), **options}


def codes(preview, severity=None):
    return {issue["code"] for issue in preview["issues"] if severity is None or issue["severity"] == severity}


class LabDataTests(unittest.TestCase):
    def test_templates_use_locked_arms_visits_and_raw_assay_columns(self):
        files = lab_data.templates(lock())
        self.assertEqual(set(files), {"continuous", "qpcr", "western"})
        echo, ct, blot = [list(csv.DictReader(io.StringIO(files[key].decode()))) for key in ("continuous", "qpcr", "western")]
        self.assertEqual(len(echo), 8)
        self.assertEqual({row["group"] for row in echo}, {"Vehicle", "Treatment"})
        self.assertEqual({row["time_point"] for row in echo}, {"Baseline", "Day 21"})
        self.assertEqual({row["unit:Ejection fraction"] for row in echo}, {"%"})
        self.assertEqual({row["Ejection fraction"] for row in echo}, {""})
        self.assertEqual({row["animal_id"] for row in ct}, {row["animal_id"] for row in echo})
        self.assertEqual({row["time_point"] for row in ct + blot}, {"Day 21"})
        self.assertEqual({(row["outcome"], row["unit"]) for row in ct + blot},
                         {("Gene A", "Ct"), ("Protein B", "densitometry")})
        self.assertTrue(all(row["target"] == row["reference"] == "" for row in ct + blot))

    def test_template_outcomes_can_share_names_with_metadata(self):
        version = lock()
        outcomes = ["Animal ID", "Outcome: Animal ID", "data_kind"]
        version["design"].update(primary_outcome=outcomes[0], secondary_outcomes=outcomes[1:], assays={})
        template = lab_data.templates(version)["continuous"]
        rows = list(csv.reader(io.StringIO(template.decode())))
        headers = rows[0]
        expected = {f"outcome:{name}": f"Outcome: {name}" for name in outcomes}
        for row in rows[1:]:
            for header in expected.values():
                row[headers.index(header)] = "4"
        stream = io.StringIO(newline="")
        csv.writer(stream).writerows(rows)
        preview = lab_data.inspect(version, [source(stream.getvalue())], "synthetic")
        self.assertFalse(codes(preview, "error"))
        mapping = preview["files"][0]["mapping"]["columns"]
        self.assertEqual(mapping["animal_id"], "animal_id")
        self.assertEqual({key: mapping[key] for key in expected}, expected)

    def test_explicit_mapping_preserves_raw_wells_exclusions_and_animal_metadata(self):
        files = [
            source("Subject,Arm,Visit,Result,Exclusion\nM1,Ctl,Start,50,\nM1,Ctl,End,43,Probe fault\nM2,Tx,End,41,\n",
                   mapping={"columns": {"animal_id": "Subject", "group": "Arm", "time_point": "Visit",
                                        "outcome:Ejection fraction": "Result", "exclude_reason": "Exclusion"},
                            "labels": {"group": {"Ctl": "Vehicle", "Tx": "Treatment"},
                                       "time_point": {"Start": "Baseline", "End": "Day 21"}},
                            "units": {"Ejection fraction": "%"}}),
            source("animal_id,group,time_point,outcome,target,reference,reference_name,replicate,unit\n"
                   "M1,Vehicle,Day 21,Gene A,24,18,Housekeeping,well 1,Ct\n"
                   "M1,Vehicle,Day 21,Gene A,24.5,18.1,Housekeeping,well 2,Ct\n",
                   kind="qpcr", filename="qpcr.csv"),
        ]
        preview = lab_data.inspect(lock(), files, "synthetic")
        self.assertFalse(codes(preview, "error"))
        self.assertTrue({"missing_visit", "missing_outcome", "below_planned"} <= codes(preview, "warning"))
        self.assertEqual(preview["animals"]["M2"]["time_points"], ["Day 21"])
        warning_ids = [issue["id"] for issue in preview["issues"]]
        saved = lab_data.confirm(lock(), files, "synthetic", preview["digest"], warning_ids)
        self.assertEqual(saved["data_kind"], "synthetic")
        self.assertEqual(saved["row_count"], 5)
        self.assertEqual([row["value"] for row in saved["rows"] if row["exclude_reason"]], [43])
        assays = [row for row in saved["rows"] if row["kind"] == "qpcr"]
        self.assertEqual([(r["target"], r["reference"], r["replicate"]) for r in assays],
                         [(24, 18, "well 1"), (24.5, 18.1, "well 2")])
        self.assertEqual(assays[0]["reference_name"], "Housekeeping")

    def test_confirmation_detects_edits_and_requires_exact_warning_ids(self):
        csv_text = "Animal ID,Group,Time point,Ejection fraction\nM1,Vehicle,Baseline,48\n"
        files = [source(csv_text)]
        preview = lab_data.inspect(lock(), files, "real")
        digest = preview["digest"]
        ids = [issue["id"] for issue in preview["issues"]]
        with self.assertRaisesRegex(ValueError, "Acknowledge"):
            lab_data.confirm(lock(), files, "real", digest, ids[:-1])
        for changed_lock, changed_files in [
            (lock(), [source(csv_text.replace("48", "49"))]),
            (lock(), [source(csv_text, mapping={"units": {"Ejection fraction": "%"}})]),
            ({**lock(), "fingerprint": "b" * 64}, files),
        ]:
            with self.subTest(files=changed_files), self.assertRaisesRegex(ValueError, "changed"):
                lab_data.confirm(changed_lock, changed_files, "real", digest, ids)
        with self.assertRaisesRegex(ValueError, "changed"):
            lab_data.confirm(lock(), files, "synthetic", digest, ids)

    def test_conflicts_duplicate_measurements_and_impossible_values_block_confirmation(self):
        files = [source("animal_id,group,time_point,Ejection fraction,unit\n"
                        "M1,Vehicle,Baseline,110,%\nM1,Vehicle,Baseline,22,%\n"
                        "M1,Treatment,Day 21,40,%\nM2,bogus,Tomorrow,42,%\n")]
        preview = lab_data.inspect(lock(), files, "real")
        self.assertEqual(codes(preview, "error"),
                         {"outside_percentage", "duplicate_measurement", "conflicting_group", "unknown_group", "unknown_time"})
        self.assertEqual(next(i["sample_rows"] for i in preview["issues"] if i["code"] == "outside_percentage"), [2])
        with self.assertRaisesRegex(ValueError, "Fix the measurement errors"):
            lab_data.confirm(lock(), files, "real", preview["digest"], [])

    def test_transformed_or_wrong_assay_units_block_confirmation(self):
        for kind, outcome, unit, expected in (
            ("qpcr", "Gene A", "fold change", "raw target and reference Ct"),
            ("qpcr", "Gene A", "ΔΔCₜ", "raw target and reference Ct"),
            ("qpcr", "Gene A", "%", "raw target and reference Ct"),
            ("western", "Protein B", "Ct", "separate target and loading-control band intensities"),
            ("western", "Protein B", "target/reference ratio", "separate target and loading-control band intensities"),
        ):
            with self.subTest(kind=kind, unit=unit):
                origin = source("animal_id,group,time_point,outcome,target,reference,reference_name,unit\n"
                                f"M1,Vehicle,Day 21,{outcome},24,18,Ref,{unit}\n", kind=kind)
                preview = lab_data.inspect(lock(), [origin], "real")
                error = next(issue for issue in preview["issues"] if issue["code"] == "unexpected_unit")
                self.assertEqual((error["severity"], error["file"], error["sample_rows"]), ("error", "lab.csv", [2]))
                self.assertIn(expected, error["message"])
                warnings = [issue["id"] for issue in preview["issues"] if issue["severity"] == "warning"]
                with self.assertRaisesRegex(ValueError, "Fix the measurement errors"):
                    lab_data.confirm(lock(), [origin], "real", preview["digest"], warnings)

    def test_assay_unit_aliases_are_preserved_and_unknown_labels_need_acknowledgement(self):
        for kind, outcome, unit, warning in (
            ("qpcr", "Gene A", "Cq (cycles)", None),
            ("qpcr", "Gene A", "Cₜ", None),
            ("western", "Protein B", "Integrated density (a.u.)", None),
            ("western", "Protein B", "Scanner output", "unrecognized_assay_unit"),
            ("qpcr", "Gene A", "", "missing_unit"),
        ):
            with self.subTest(kind=kind, unit=unit):
                origin = source("animal_id,group,time_point,outcome,target,reference,reference_name\n"
                                f"M1,Vehicle,Day 21,{outcome},24,18,Ref\n", kind=kind,
                                mapping={"units": {outcome: unit}})
                preview = lab_data.inspect(lock(), [origin], "synthetic")
                self.assertFalse(codes(preview, "error"))
                self.assertEqual(codes(preview, "warning") & {"unrecognized_assay_unit", "missing_unit"},
                                 {warning} if warning else set())
                warnings = [issue["id"] for issue in preview["issues"] if issue["severity"] == "warning"]
                if warning:
                    other_warnings = [issue["id"] for issue in preview["issues"]
                                      if issue["severity"] == "warning" and issue["code"] != warning]
                    with self.assertRaisesRegex(ValueError, "Acknowledge"):
                        lab_data.confirm(lock(), [origin], "synthetic", preview["digest"], other_warnings)
                saved = lab_data.confirm(lock(), [origin], "synthetic", preview["digest"], warnings)["rows"][0]
                self.assertEqual((saved["unit"], saved["target"], saved["reference"]), (unit, 24, 18))

    def test_virtual_and_contradictory_provenance_cannot_be_saved(self):
        files = [source(f"animal_id,group,time_point,Ejection fraction,data_kind\nM1,Vehicle,Baseline,42,{VIRTUAL_MOUSE_STAMP}\n")]
        for kind in ("real", "synthetic"):
            resent = lab_data.inspect(lock(), files, kind)
            self.assertIn("virtual_input", codes(resent, "error"))
            self.assertIn("data_kind_mismatch", codes(resent, "error"))
        with self.assertRaisesRegex(ValueError, "real or synthetic"):
            lab_data.inspect(lock(), files, "simulated")

    def test_selecting_excel_worksheet_is_explicit_and_formulas_are_rejected(self):
        book = openpyxl.Workbook()
        book.active.title = "Echo"
        archive = book.create_sheet("Original")
        for sheet, value in [(book.active, 48), (archive, 43)]:
            sheet.append(["animal_id", "group", "time_point", "Ejection fraction", "unit"])
            sheet.append(["M1", "Vehicle", "Baseline", value, "%"])
        stream = io.BytesIO()
        book.save(stream)
        file = {"filename": "lab.xlsx", "kind": "continuous", "data": stream.getvalue()}
        preview = lab_data.inspect(lock(), [file], "real")
        self.assertIn("selected_sheet", codes(preview, "warning"))
        self.assertEqual(preview["files"][0]["sheets"], ["Echo", "Original"])
        other = lab_data.inspect(lock(), [{**file, "sheet": "Original"}], "real")
        self.assertEqual(other["rows"][0]["value"], 43)
        self.assertNotIn("selected_sheet", codes(other))
        self.assertNotEqual(preview["digest"], other["digest"])
        book.active["D2"] = "=34+2"
        stream = io.BytesIO()
        book.save(stream)
        with self.assertRaisesRegex(ValueError, "formula"):
            lab_data.inspect(lock(), [{**file, "data": stream.getvalue()}], "real")

    def test_malformed_files_and_missing_locked_times_raise_plain_errors(self):
        with self.assertRaisesRegex(ValueError, "distinct"):
            lab_data.inspect(lock(), [source("a,a\n1,2\n")], "real")
        with self.assertRaisesRegex(ValueError, "could not be read"):
            lab_data.inspect(lock(), [source("not an xlsx", filename="lab.xlsx")], "real")
        version = lock()
        version["design"]["time_points"] = []
        with self.assertRaisesRegex(ValueError, "assessment times"):
            lab_data.templates(version)
