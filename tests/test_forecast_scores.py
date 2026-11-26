"""Check automatic forecast scoring with fabricated observations in disposable workspaces."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from evolab import design_workflow, forecast_scores, lab_workflow, lifecycle, virtual_mouse as vm
from evolab.storage import Store, read_json, write_json
from lab_demo import files, OUTCOME, prepare
from test_virtual_mouse import measurement, paper, query


FIXTURE = json.loads((Path(__file__).resolve().parents[1] / "evals/agents/forecast-scores.json").read_text())


class ForecastScoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)
        self.project, self.version = prepare(self.store)
        self.folder = lifecycle.project_dir(self.store, self.project["id"])
        self.directory = self.store.root / "virtual-mouse" / "forecasts"

    def freeze(self, row, *, setting=None, records=(), design_hash=None):
        design = self.version["design"]
        arm = design["arms"][row["arm"]]
        request = design_workflow._arm_query(design, arm, OUTCOME, row["day"], arm["cumulative_dose_mg_kg"], arm["coexposure"])
        forecast = {"status": "predicted", "case": row["case"], "effect": row["effect"],
                    "prediction_interval": row["interval"], "studies": [], "records": list(records),
                    "query": {**vm._context(request), **(setting or {})}}
        with patch.object(vm, "utc_now", return_value=FIXTURE["frozen_at"]):
            return vm.freeze_prediction(self.store.root, self.project["id"], design_hash or self.version["fingerprint"], forecast)

    def dataset(self, kind="real", collected=FIXTURE["collected_at"]):
        payload = {"fingerprint": self.version["fingerprint"], "data_kind": kind,
                   "files": [s for s in files(data_kind=kind) if s["kind"] == "continuous"]}
        preview = lab_workflow.inspect(self.store, self.project, payload)
        payload.update(digest=preview["digest"], observed_at=collected,
                       acknowledged=[i["id"] for i in preview["issues"] if i["severity"] == "warning"])
        return lab_workflow.confirm(self.store, self.project, payload)

    def analyse(self, dataset):
        current = lifecycle.load(self.store, self.project["id"])
        return lab_workflow.run(self.store, current, {"dataset_id": dataset["id"], "fingerprint": self.version["fingerprint"]})

    def test_score_each_frozen_visit_and_model_and_use_only_matching_feedback(self):
        frozen = {self.freeze(row): row for row in FIXTURE["forecasts"]}
        before = {fid: (self.directory / (fid + ".json")).read_bytes() for fid in frozen}
        dataset = self.dataset()
        result = self.analyse(dataset)
        self.assertEqual(len(result["forecast_scores"]), 3)
        self.assertEqual({s["forecast_id"] for s in result["forecast_scores"]}, set(frozen))
        for score in result["forecast_scores"]:
            golden = frozen[score["forecast_id"]]
            actual = golden["treated_mean"] - golden["control_mean"]
            self.assertAlmostEqual(score["observed"], actual)
            self.assertAlmostEqual(score["absolute_error"], abs(golden["effect"] - actual))
            self.assertEqual((score["covered"], score["direction_correct"], score["visit"]),
                             (golden["covered"], golden["direction_correct"], golden["visit"]))
            self.assertNotIn("cohort_members", score)
        groups = {s["model"]: s for s in result["calibration"]["performance"].values()}
        direct, additive = groups["direct-v1"], groups["additive-v1"]
        self.assertEqual((direct["checked"], direct["covered"], direct["coverage"], direct["direction_correct"]), (2, 1, .5, 1))
        self.assertAlmostEqual(direct["mean_absolute_error"], (7.199625 + 1.355875) / 2)
        self.assertAlmostEqual(direct["width_factor"], 7.199625)
        self.assertEqual((additive["checked"], additive["direction_correct"], additive["coverage"], additive["width_factor"]), (1, 1, 1, 1))
        self.assertEqual(result["calibration"]["checked"], 0)
        with tempfile.TemporaryDirectory() as other:
            self.assertNotIn("performance", vm.calibrated_context(Store(other).root))
        self.assertEqual(self.analyse(dataset)["calibration"], result["calibration"])
        with patch.object(design_workflow, "current_evidence", return_value=(self.folder, [])):
            self.assertEqual(design_workflow.simulation_state(self.store, self.project)["calibration"], result["calibration"])

        papers = [paper(i) for i in range(6)]
        for i, p in enumerate(papers):
            changes = {} if i < 3 else {"exposure": "B", "dose_mg_kg": None}
            vm.save_measurement(self.folder, papers, measurement(p["pmid"], treated_mean=50 + i, **changes))
        data = vm.records(self.folder, papers)
        raw = vm.predict(data, query())
        adjusted = vm.predict(data, query(), result["calibration"])
        self.assertEqual(adjusted["effect"], raw["effect"])
        self.assertEqual(adjusted["confidence_interval"], raw["confidence_interval"])
        width = lambda pred: pred["prediction_interval"][1] - pred["effect"]
        self.assertAlmostEqual(width(adjusted) / width(raw), direct["width_factor"])
        combined = query(coexposure="B")
        self.assertEqual(vm.predict(data, combined)["prediction_interval"],
                         vm.predict(data, combined, result["calibration"])["prediction_interval"])
        for fid in frozen:
            self.assertEqual((self.directory / (fid + ".json")).read_bytes(), before[fid])

    def test_synthetic_undated_retrospective_or_same_time_observations_cannot_score(self):
        self.freeze(FIXTURE["forecasts"][0])
        for kind, time in (("synthetic", FIXTURE["collected_at"]), ("real", None),
                           ("real", "2025-01-01T00:00:00+00:00"), ("real", FIXTURE["frozen_at"])):
            with self.subTest(kind=kind, time=time):
                result = self.analyse(self.dataset(kind, time))
                self.assertEqual(result["forecast_scores"], [])
                self.assertNotIn("performance", result["calibration"])
        self.assertFalse((self.folder / "lab/real/forecast-scores").exists())

    def test_registration_design_estimand_and_training_overlap_are_checked(self):
        row = FIXTURE["forecasts"][0]
        self.freeze(row, design_hash="0" * 64)
        for setting in ({"dose_mg_kg": 99}, {"scale": "percent_change"}, {"day": 37}, {"sex": "female"}):
            self.freeze(row, setting=setting)
        corrupt = self.freeze({**row, "day": 28})
        path = self.directory / (corrupt + ".json")
        frozen = read_json(path)
        frozen["prediction"]["effect"] = 2
        write_json(path, frozen)
        # A registered forecast whose source used any member of this measured cohort is in-sample.
        enrolled_member = vm._key([self.project["id"], "G02-A004"])
        source = "lab:prior-cohort"
        write_json(self.store.root / "virtual-mouse/calibration.json", {"old": {
            "forecast_id": "1" * 64, "measurement_id": "prior", "project_id": self.project["id"],
            "context": "old", "covered": True, "predicted": 0, "observed": 0, "raw_half_width": 1,
            "cohort_members": [enrolled_member], "measurement": {"cohort_id": source}}})
        self.freeze(row, records=[{"cohort_id": source}])
        result = self.analyse(self.dataset())
        self.assertEqual(result["forecast_scores"], [])
        self.assertNotIn("performance", result["calibration"])
        self.assertEqual(len(result["comparisons"]), 1)
        self.assertIn("used measurements", result["comparisons"][0]["calibration_note"])

    def test_catalogue_publishes_scores_atomically_and_concurrent_retries_score_once(self):
        self.freeze(FIXTURE["forecasts"][1])
        dataset = self.dataset()

        def fail_catalogue(path, value):
            if path == self.folder / "project.json":
                raise OSError("interrupted during catalogue publication")
            return write_json(path, value)

        with patch.object(lab_workflow, "write_json", side_effect=fail_catalogue), self.assertRaises(OSError):
            self.analyse(dataset)
        self.assertNotIn("performance", vm.calibrated_context(self.store.root))
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = list(pool.map(self.analyse, (dataset, dataset)))
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(first["forecast_scores"], second["forecast_scores"])
        self.assertEqual(len(first["forecast_scores"]), 1)
        self.assertEqual(next(iter(first["calibration"]["performance"].values()))["checked"], 1)

    def test_previously_checked_run_migrates_on_save_without_double_counting(self):
        self.freeze(FIXTURE["forecasts"][1])
        dataset = self.dataset()
        result = self.analyse(dataset)
        current = lifecycle.load(self.store, self.project["id"])
        both = lab_workflow.calibrate(self.store, current, result["id"])
        current["lab_runs"][0].pop("forecast_scored")
        write_json(self.folder / "project.json", current)  # Metadata from before automatic scoring.
        legacy = vm.calibrated_context(self.store.root)
        self.assertEqual(legacy["performance"], both["performance"])
        self.assertEqual(self.analyse(dataset)["calibration"], both)
        self.assertEqual(next(iter(both["performance"].values()))["checked"], 1)

    def test_boundary_zero_direction_and_existing_inflation(self):
        pred = {"query":query(), "effect":0, "prediction_interval":[-4, 8], "variance_inflation":4}
        right = forecast_scores._score(pred, 8)
        self.assertTrue(right["covered"])
        self.assertFalse(right["direction_correct"])
        self.assertEqual(right["base_error_ratio"], 2)
        left = forecast_scores._score(pred, -6)
        self.assertFalse(left["covered"])
        self.assertEqual(left["base_error_ratio"], 3)
        zero = forecast_scores._score({**pred, "prediction_interval":[-1, 0]}, 0)
        self.assertEqual((zero["covered"], zero["direction_correct"], zero["absolute_error"], zero["base_error_ratio"]),
                         (True, True, 0, None))
