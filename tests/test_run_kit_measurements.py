"""Check that kit intake recognises the locked schema and preserves provenance."""

import base64
import csv
import io
import tempfile
import unittest
from copy import deepcopy
from unittest.mock import patch

import openpyxl

from evolab import design_workflow, dox_ef_model, experiment_design, lab_data, lab_workflow, lifecycle, run_kit_artifacts, virtual_mouse
from evolab.storage import Store, read_json, write_json
from lab_demo import OUTCOME, VISITS, prepare
from test_lab_data import codes, lock


KIT = "b" * 16
OTHER_KIT = "c" * 16
ROSTER = [("M01", "Code-A"), ("M02", "Code-B"), ("M03", "Code-A"), ("M04", "Code-B")]


def kit_record(version, roster=ROSTER, identifier=KIT):
    return {"fingerprint": version["fingerprint"], "slots": dict(roster),
            "templates": [f"run-kit-{identifier}-continuous.{suffix}" for suffix in ("csv", "xlsx")],
            "groups": {"Code-A": "Vehicle", "Code-B": "Treatment"} if roster else {}}


def filled_template(version, roster=ROSTER):
    raw = lab_data.templates(version, roster=roster)["continuous"]
    header, *rows = list(csv.reader(io.StringIO(raw.decode("utf-8"))))
    outcome = header.index("Ejection fraction")
    for index, row in enumerate(rows):
        row[outcome] = str(60 - index)
    return [header, *rows]


def kit_source(rows, identifier=KIT, extension="csv"):
    if extension == "csv":
        stream = io.StringIO(newline="")
        csv.writer(stream).writerows(rows)
        data = stream.getvalue().encode("utf-8")
    else:
        workbook = openpyxl.Workbook()
        for row in rows:
            workbook.active.append(row)
        with io.BytesIO() as stream:
            workbook.save(stream)
            data = stream.getvalue()
        workbook.close()
    return {"filename": f"run-kit-{identifier}-continuous.{extension}", "data": data}


class RunKitIntakeTests(unittest.TestCase):
    def test_csv_and_excel_keep_the_same_locked_columns_and_auto_map_blinded_groups(self):
        version = lock()
        table = filled_template(version)
        lookup = {KIT: kit_record(version)}.get
        for extension in ("csv", "xlsx"):
            with self.subTest(extension=extension):
                source = kit_source(table, extension=extension)
                preview = lab_data.inspect(version, [source], "real", kit_lookup=lookup)
                self.assertFalse(codes(preview, "error"))
                self.assertEqual(preview["run_kit_id"], KIT)
                self.assertEqual(preview["files"][0]["mapping"]["labels"], {})
                self.assertEqual(len(preview["rows"]), 8)
                groups = {row["animal_id"]: row["group"] for row in preview["rows"]}
                self.assertEqual(groups, {"M01": "Vehicle", "M02": "Treatment", "M03": "Vehicle", "M04": "Treatment"})
                saved = lab_data.confirm(version, [source], "real", preview["digest"],
                                         [issue["id"] for issue in preview["issues"]], kit_lookup=lookup)
                self.assertEqual(saved["run_kit_id"], KIT)

    def test_marked_files_need_a_known_current_kit_and_unchanged_schema_and_assignments(self):
        version = lock()
        table = filled_template(version)
        original = kit_source(table)
        lookup = {KIT: kit_record(version)}.get
        older = {KIT: kit_record({**version, "fingerprint": "d" * 64})}.get
        self.assertIn("kit_template", codes(lab_data.inspect(version, [original], "real", kit_lookup=older), "error"))
        self.assertIn("kit_template", codes(lab_data.inspect(version, [original], "real"), "error"))
        changed_header = [[cell.replace("Ejection fraction", "Other outcome") for cell in table[0]], *table[1:]]
        changed_mapping = {**original, "mapping": {"labels": {"group": {"Code-A": "Treatment"}}}}
        table[1][table[0].index("group")] = "Code-B"
        for source, code in [(kit_source(changed_header), "kit_template"),
                             (changed_mapping, "kit_template"), (kit_source(table), "kit_assignment")]:
            with self.subTest(code=code):
                preview = lab_data.inspect(version, [source], "real", kit_lookup=lookup)
                self.assertIn(code, codes(preview, "error"))
                with self.assertRaisesRegex(ValueError, "Fix the measurement errors"):
                    lab_data.confirm(version, [source], "real", preview["digest"], [], kit_lookup=lookup)

    def test_parts_from_two_kits_or_unlabelled_files_are_not_linked(self):
        version = lock()
        table = filled_template(version)
        lookup = {KIT: kit_record(version), OTHER_KIT: kit_record(version, identifier=OTHER_KIT)}.get
        for other in (kit_source(table, OTHER_KIT),
                      {**kit_source(table), "filename": "measurements.csv", "kind": "continuous"}):
            preview = lab_data.inspect(version, [kit_source(table), other], "real", kit_lookup=lookup)
            self.assertIn("mixed_run_kit", codes(preview, "error"))
            self.assertNotIn("run_kit_id", preview)

    def test_preview_uses_blind_labels_and_requires_the_generated_file_format(self):
        version = lock()
        table = filled_template(version)
        record = kit_record(version)
        lookup = {KIT: record}.get
        fewer = [table[0], *[row for row in table[1:] if row[0] == ROSTER[0][0]]]
        preview = lab_data.inspect(version, [kit_source(fewer)], "real", kit_lookup=lookup)
        messages = " ".join(issue["message"] for issue in preview["issues"])
        self.assertIn("Code-B", messages)
        self.assertNotIn("Treatment", messages)
        record["templates"].pop()
        excel = lab_data.inspect(version, [kit_source(table, extension="xlsx")], "real", kit_lookup=lookup)
        self.assertIn("kit_template", codes(excel, "error"))

    def test_recognised_upload_compares_the_actual_later_data_to_its_saved_dry_run(self):
        from evolab import run_kit

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        store = Store(directory.name)
        project, version = prepare(store)
        seed = 315
        roster = run_kit_artifacts.allocations(version, seed)
        blind_roster = [(row["animal_id"], row["code"]) for row in roster]
        raw = lab_data.templates(version, roster=blind_roster)["continuous"]
        header, *rows = list(csv.reader(io.StringIO(raw.decode("utf-8"))))
        assignments = {row["animal_id"]: row["group"] for row in roster}
        control, treated = version["design"]["arms"][:2]
        for row in rows:
            group = assignments[row[header.index("animal_id")]]
            day = row[header.index("time_point")]
            effect = -6 if group == treated["name"] and day == VISITS[-1] else 0
            row[header.index(OUTCOME)] = str(62 + effect + int(row[0][-2:]) % 4)
            row[header.index("sex")] = "male"
        source = kit_source([header, *rows])
        source["data"] = base64.b64encode(source["data"]).decode("ascii")
        query = virtual_mouse._context(design_workflow._arm_query(
            version["design"], treated, OUTCOME, 28, treated["cumulative_dose_mg_kg"], treated["coexposure"]))
        first = {"group": treated["name"], "comparator": control["name"], "outcome": OUTCOME, "visit": VISITS[-1],
                 "scale": query["scale"], "query": query, "effect": -5., "prediction_interval": [-9., -1.]}
        missing = {**first, "visit": VISITS[1], "query": {**query, "day": 14},
                   "effect": None, "prediction_interval": None, "reason": "Outside the supported visit range."}
        record = {"id": KIT, "fingerprint": version["fingerprint"], "seed": seed, "templates": [source["filename"]],
                  "dry_run": {"data_kind": virtual_mouse.STAMP, "entries": [first, missing],
                              "finished": "2025-01-03T00:00:00+00:00"}}
        payload = {"fingerprint": version["fingerprint"], "data_kind": "real", "files": [source]}
        with patch.object(run_kit, "template_record", return_value=record) as lookup:
            preview = lab_workflow.inspect(store, project, payload)
            self.assertEqual(preview["run_kit_id"], KIT)
            self.assertNotIn("rows", preview)
            self.assertFalse(codes(preview, "error"))
            dataset = lab_workflow.confirm(store, project, {**payload, "digest": preview["digest"],
                "observed_at": "2025-01-02T00:00:00+00:00",
                "acknowledged": [issue["id"] for issue in preview["issues"]]})
            self.assertEqual(dataset["run_kit_id"], KIT)
            fresh = {"fingerprint": version["fingerprint"], "dataset_id": dataset["id"]}
            result = lab_workflow.run(store, lab_workflow.lifecycle.load(store, project["id"]), fresh)
            self.assertEqual(lookup.call_count, 3)

        self.assertEqual(result["data_kind"], "real")
        saved = result["run_kit_comparison"]
        self.assertEqual(saved["id"], KIT)
        self.assertEqual(saved["data_kind"], virtual_mouse.STAMP)
        self.assertIn("retrospective", saved["timing_note"])
        folder = lab_workflow.lifecycle.project_dir(store, project["id"])
        observed_record = read_json(folder / "lab" / "real" / "runs" / (result["id"] + ".json"))
        self.assertEqual(observed_record["run_kit_id"], KIT)
        self.assertNotIn("run_kit_comparison", observed_record)
        measured, = saved["entries"]
        self.assertEqual(measured["prediction_interval"], [-9., -1.])
        self.assertEqual(measured["observed"]["group_n"], 8)
        self.assertLess(measured["observed"]["effect"], -3.)
        self.assertEqual(saved["unavailable_count"], 1)
        self.assertEqual(saved["unavailable_reasons"], ["Outside the supported visit range"])
        self.assertEqual(result["comparisons"], [])
        with self.assertRaisesRegex(ValueError, "No eligible real measurements"):
            lab_workflow.calibrate(store, project, result["id"])
        changed = deepcopy(observed_record)
        changed["observed_at"] = None
        points = changed["outcomes"][0]["plot_points"]
        mismatch = next(point for point in points if point["time_point"] == VISITS[-1]
                        and point["group"] == treated["name"])
        mismatch["sex"] = ""
        with patch.object(run_kit, "template_record", return_value=record):
            view = lab_workflow._kit_comparison(store, project, changed)
            self.assertIn("unrecorded", view["timing_note"])
            self.assertIsNone(view["entries"][0]["observed"])
            self.assertIn("recorded sex of male", view["entries"][0]["observed_note"])
            # A transformed value that could not be plotted must never reach comparison arithmetic.
            mismatch.update(sex="male", value=None)
            view = lab_workflow._kit_comparison(store, project, changed)
            self.assertEqual(view["entries"][0]["observed"]["group_n"], 7)

    def test_fitted_forecast_matches_the_locked_workflow_and_keeps_its_provenance(self):
        from evolab import run_kit

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        store = Store(directory.name)
        project, version = prepare(store)
        design = version["design"]
        design["time_points"] = ["Day 35"]
        treated = design["arms"][1]
        treated.update(dose_mg_kg=4, cumulative_dose_mg_kg=20, route="i.p.", schedule="Days 0, 7, 14, 21, and 28")
        design["analysis_plan"] = experiment_design._analysis(design)
        del version["fingerprint"]
        version["fingerprint"] = experiment_design._hash(version)
        folder = lifecycle.project_dir(store, project["id"])
        write_json(folder / "project.json", project)
        output, files = run_kit._dry_run(store, project, version, lambda: False)
        dry_run = output["dry_run"]
        supported, count, _ = run_kit.split_forecasts(dry_run["entries"])
        forecast, = supported
        report = dox_ef_model.report()
        expected = dox_ef_model.prediction(report["model"], 35, [(day, 4) for day in (0, 7, 14, 21, 28)])
        fitted = forecast["model_forecast"]
        self.assertEqual(count, 8)
        self.assertEqual(forecast["effect"], expected["contrast"])
        self.assertEqual(fitted["validation"]["mae"], report["validation"]["mae"])
        self.assertIsNone(forecast["prediction_interval"])
        self.assertIn("3 training studies", output["findings"][0])
        self.assertIn("Held-out mean absolute error", output["findings"][0])
        self.assertIn("No prediction available for 8 comparisons", output["findings"][1])
        self.assertIn(str(fitted["effect"]).encode(), next(iter(files.values())))

        record = {"fingerprint": version["fingerprint"], "dry_run": {**dry_run, "finished": "2025-01-02T00:00:00+00:00"}}
        points = [{"group": group, "time_point": "Day 35", "sex": "male", "value": value}
                  for group, values in (("Saline", (65, 63)), (treated["name"], (58, 56))) for value in values]
        analysis = {"run_kit_id": KIT, "fingerprint": version["fingerprint"], "data_kind": "real",
                    "observed_at": "2025-01-03T00:00:00+00:00",
                    "outcomes": [{"outcome": OUTCOME, "plot_unit": "%", "plot_points": points}]}
        with patch.object(run_kit, "template_record", return_value=record):
            comparison = lab_workflow._kit_comparison(store, project, analysis)
        row, = comparison["entries"]
        self.assertEqual(row["predicted"], fitted["effect"])
        self.assertEqual(row["observed"]["effect"], -7)
        self.assertIsNone(row["forecast_note"])
        self.assertIsNone(row["prediction_interval"])

        legacy = deepcopy(record)
        old_forecast = next(item for item in legacy["dry_run"]["entries"] if item["status"] == "fitted")
        del old_forecast["model_forecast"]
        old_forecast.update(status="too little evidence", effect=None, reason="No comparable published effects.")
        with patch.object(run_kit, "template_record", return_value=legacy):
            view = lab_workflow._kit_comparison(store, project, analysis)
        self.assertIn("descriptive", view["entries"][0]["forecast_note"])
        self.assertEqual(view["entries"][0]["predicted"], fitted["effect"])
        self.assertNotIn("model_forecast", old_forecast)
        self.assertIsNone(old_forecast["effect"])

        combined = {**old_forecast, "effect": -5., "status": "predicted", "prediction_interval": [-9., -1.]}
        combined = run_kit.forecast_entries({"entries": [combined]}, version)[0]
        self.assertEqual(combined["effect"], -5.)
        self.assertEqual(combined["model_forecast"], fitted)
        self.assertEqual(combined["prediction_interval"], [-9., -1.])

        outside = deepcopy(version)
        outside["design"]["time_points"] = ["Day 80"]
        outside["design"]["analysis_plan"] = experiment_design._analysis(outside["design"])
        output, _ = run_kit._dry_run(store, project, outside, lambda: False)
        supported, count, reasons = run_kit.split_forecasts(output["dry_run"]["entries"])
        self.assertFalse(supported)
        self.assertEqual(count, 9)
        self.assertTrue(any("joint support" in reason for reason in reasons))
