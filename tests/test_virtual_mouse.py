import hashlib
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from evolab import virtual_mouse as vm
from evolab.storage import write_json


def paper(pmid, **changes):
    return {"pmid": str(pmid), "digest": "source-"+str(pmid), "species": "mouse", "strain": "A",
            "sex": "female", "by": "checked by researcher", "status": "checked", "producer": "EvoLab researcher edit",
            "publication_types": ["Journal Article"], "findings": [], **changes}


def query(**changes):
    return {"species": "mouse", "endpoint": "Ejection fraction", "exposure": "A", "comparator": "Vehicle",
            "coexposure": "", "scale": "percentage_points", "day": 28, "dose_mg_kg": 10.0, "unit": "%",
            "sex": "female", "strain": "A", **changes}


def measurement(pmid, **changes):
    return {**query(), "pmid": str(pmid), "record_type": "arms", "locator": "Table 1",
            "control_mean": 60, "treated_mean": 50, "control_sd": 3, "treated_sd": 4,
            "control_n": 10, "treated_n": 10, **changes}


class VirtualMouseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.project = "012345abcdef"
        self.folder = self.root / "research" / self.project
        self.folder.mkdir(parents=True)
        self.papers = [paper(i) for i in range(1, 6)]
        self.data = lambda: vm.records(self.folder, self.papers)

    def save(self, i, **changes):
        return vm.save_measurement(self.folder, self.papers, measurement(i, **changes))

    def direct(self):
        self.save(1)
        self.save(2, treated_mean=48)
        self.save(3, treated_mean=49)
        return vm.predict(self.data(), query())

    def test_scale_and_variance_conversions(self):
        a = self.save(1)
        self.assertEqual(a["effect"], -10)
        self.assertAlmostEqual(a["variance"], 2.5)
        expr = self.save(1, endpoint="X expression", scale="log2_fold", unit="units", control_mean=2, treated_mean=4)
        self.assertAlmostEqual(expr["effect"], 1)
        self.assertAlmostEqual(expr["variance"], (9/40 + 16/160) / math.log(2)**2)
        relative = self.save(2, endpoint="Mass", scale="percent_change", unit="g", control_mean=20, treated_mean=10)
        self.assertEqual(relative["effect"], -50)
        self.assertAlmostEqual(relative["variance"], 100**2 * (1.6/400 + 100*.9/20**4))
        fc = self.save(2, record_type="fold_change", value=4, endpoint="X expression", scale="log2_fold")
        self.assertEqual(fc["effect"], 2)
        self.assertIsNone(fc["variance"])
        pct = self.save(3, record_type="percent_change", value=-17, n=12, endpoint="Mass", scale="percent_change", se=3)
        self.assertEqual(pct["variance"], 9)
        with self.assertRaisesRegex(ValueError, "percentage-point|percentage means"):
            self.save(4, unit="mg")
        with self.assertRaises(ValueError):
            self.save(4, treated_sd=float("nan"))

    def test_sources_stale_and_duplicate_publications(self):
        source = vm.save_measurement(self.folder, self.papers, {"pmid":"1", "record_type":"source_only",
                                    "locator":"Figure 2B", "endpoint":"EF", "day":27})
        self.assertEqual(source["endpoint"], "EF")
        self.assertEqual(self.data()["quantitative"], [])
        self.assertEqual(self.data()["measurement_sources"][0]["day"], 27)
        self.assertEqual(self.save(1), self.save(1))
        with self.assertRaisesRegex(ValueError, "revision"):
            self.save(1, treated_mean=49)
        previous = self.save(1)
        changed = self.save(1, treated_mean=49, revision=previous["revision"])
        self.assertEqual(changed["effect"], -11)
        self.papers[0]["digest"] = "updated"
        self.assertFalse(self.data()["quantitative"])
        self.papers[1].update(publication_types=["Preprint"], publication_updates=[{"relation":"UpdateIn","pmid":"3"}])
        self.papers[3].update(species="rat")
        self.papers[4].update(publication_flags=["Retracted Publication"])
        for i in [2,4,5]:
            with self.assertRaisesRegex(ValueError, "eligible mouse"):
                self.save(i)

    def test_prediction_records_preserve_source_calculation_inputs(self):
        source = self.save(1, coexposure="B")
        old = vm.predict(self.data(), query(coexposure="B", day=45))["records"][0]
        self.save(1, coexposure="B", treated_mean=49, revision=source["revision"])
        for field in ("revision", "locator", "by", "record_type", "scale", "unit", "control_mean", "control_sd",
                      "control_n", "treated_mean", "treated_sd", "treated_n", "exposure", "coexposure", "comparator"):
            self.assertEqual(old[field], source[field])
        self.assertEqual(old["effect"], old["treated_mean"] - old["control_mean"])
        self.assertEqual(old["variance"], old["treated_sd"]**2 / old["treated_n"] + old["control_sd"]**2 / old["control_n"])
        fold_query = query(endpoint="X expression", scale="log2_fold")
        self.save(2, **fold_query, record_type="fold_change", value=4, se=.5, n=14)
        fold = vm.predict(self.data(), fold_query)["records"][0]
        self.assertEqual((fold["value"], fold["se"], fold["n"], fold["effect"]), (4, .5, 14, 2))
        self.save(3, exposure="C", record_type="source_only")
        pointer = vm.predict(self.data(), query(exposure="C"))["records"][0]
        self.assertEqual(pointer["record_type"], "source_only")
        self.assertIsNone(pointer["effect"])
        self.assertFalse({"treated_mean", "control_mean", "value", "se"} & pointer.keys())

    def test_explicit_numeric_abstract_and_direction_only_context(self):
        source = {"endpoint":"Ejection fraction", "intervention":"A", "comparator":"Vehicle", "species":"mouse",
                  "direction":"decrease", "time_point":"4 weeks",
                  "quote":"Ejection fraction: control 60% (SD 3, n=10); treated 50% (SD 4, n=10)."}
        self.papers[0]["findings"] = [source, dict(source, endpoint="Cardiac output", quote="Cardiac output decreased.")]
        actual = self.data()
        self.assertEqual(actual["quantitative"][0]["effect"], -10)
        self.assertEqual(actual["quantitative"][0]["day"], 28)
        self.assertEqual(actual["direction_only"][0]["direction"], "decrease")
        self.papers[0]["findings"] = [dict(source, quote="Mean EF was 60 ± 3 vs 50 ± 4; n=20.")]
        self.assertFalse(self.data()["quantitative"])

    def test_meta_analysis_hand_worked_equal_sampling_variances(self):
        # Three estimates 1, 3, 5 with unit sampling variance give Q=8, C=2, DL tau²=3.
        p = vm.pool_effects([1.,3.,5.], [1.,1.,1.])
        self.assertAlmostEqual(p["tau2"], 3.)
        self.assertAlmostEqual(p["i2"], 75.)
        self.assertAlmostEqual(p["effect"], 3.)
        self.assertAlmostEqual(p["prediction_interval"][1], 3 + 4.3026527297*math.sqrt(3 + 4/3), places=7)
        self.assertGreater(p["prediction_interval"][1], p["confidence_interval"][1])

    def test_meta_analysis_against_independent_published_dl_example(self):
        # Statsmodels' six-study example, "Using one-step chi2, DerSimonian-Laird estimate".
        # https://www.statsmodels.org/stable/examples/notebooks/generated/metaanalysis1.html
        effects = [.094524, .277356, .366546, .664385, .461808, .185165]
        ses = [.182680, .176279, .225573, .102748, .208310, .153729]
        p = vm.pool_effects(effects, [s*s for s in ses])
        self.assertAlmostEqual(p["effect"], .358486, places=6)
        for observed, printed in zip(p["confidence_interval"], [.087388, .629583]):
            self.assertAlmostEqual(observed, printed, places=5)
        # Independent PI from the printed random-effects SE, normalized first-study weight,
        # and tabulated t(5) critical value, using Cochrane Handbook 10.10.4.3.
        se = .105462
        tau2 = se**2 / .157529 - ses[0]**2
        half = 2.5705818366 * math.sqrt(tau2 + se**2)
        for observed, expected in zip(p["prediction_interval"], [.358486-half, .358486+half]):
            self.assertAlmostEqual(observed, expected, places=5)

    def test_independence_softer_matches_and_range_guards(self):
        self.save(1, cohort_id="same animals")
        self.save(2, cohort_id="same animals")
        self.save(1, day=29, locator="Figure 2")
        self.assertEqual(vm.predict(self.data(),query())["status"], "too little evidence")
        self.save(3, strain="B", day=27)
        result = vm.predict(self.data(),query())
        self.assertEqual(result["status"], "predicted")
        self.assertEqual(len(result["studies"]), 2)
        self.assertTrue(any("strain" in w.lower() for w in result["warnings"]))
        for q in [query(day=30), query(dose_mg_kg=9)]:
            self.assertEqual(vm.predict(self.data(),q)["status"], "outside the evidence")
        for q in [query(comparator="Unrelated control"), query(exposure="B")]:
            self.assertEqual(vm.predict(self.data(),q)["status"], "too little evidence")
        self.assertEqual(vm.predict(self.data(),query(species="rat"))["status"], "missing inputs")

    def test_joint_ranges_unknown_doses_and_safe_source_corrections(self):
        original = self.save(1, day=27, dose_mg_kg=9)
        self.save(2, day=29, dose_mg_kg=11)
        self.assertEqual(vm.predict(self.data(), query(day=27, dose_mg_kg=11))["status"], "outside the evidence")
        self.assertEqual(vm.predict(self.data(), query(day=28, dose_mg_kg=10))["status"], "predicted")
        updated = self.save(1, id=original["id"], revision=original["revision"], locator="Revised table", day=26)
        self.assertEqual(updated["id"], original["id"])
        self.assertEqual(len(self.data()["measurement_sources"]), 2)
        self.save(3, exposure="B", dose_mg_kg=None, dose_status="unreported")
        self.save(4, exposure="B", dose_mg_kg=None, dose_status="not applicable")
        self.assertEqual(vm.predict(self.data(), query(exposure="B",dose_mg_kg=None))["status"], "too little evidence")
        self.assertEqual(self.data()["eligible_pmids"], ["1","2","3","4","5"])

    def test_directional_relative_and_fold_readings_keep_their_source_and_precision(self):
        base = {"intervention":"A", "comparator":"Vehicle", "species":"mouse","direction":"increase","time_point":"week 4"}
        weight = {**base,"endpoint":"Mass","quote":"Mass increased by 25% compared with Vehicle (n=6)."}
        self.papers[0]["findings"] = [weight, {**base,"endpoint":"X expression",
                                      "quote":"X expression was 2-fold that of vehicle."}]
        converted = self.data()["quantitative"]
        self.assertEqual([r["effect"] for r in converted], [25,1])
        self.assertTrue(all(r["variance"] is None for r in converted))
        self.papers[0]["findings"].append(dict(weight, time_point="week 8"))
        self.assertEqual(len(self.data()["direction_only"]), 2)

    def test_additive_only_in_absence_of_exact_combination(self):
        self.save(1)
        self.save(2)
        self.save(3, exposure="B", dose_mg_kg=None)
        self.save(4, exposure="B", dose_mg_kg=None)
        combined = query(coexposure="B")
        pred = vm.predict(self.data(), combined)
        self.assertEqual(pred["case"],"additive")
        self.assertEqual(pred["effect"], -20)
        self.assertIn("no interaction", pred["assumption"])
        self.assertGreater(pred["prediction_interval"][1]-pred["effect"],
                           pred["components"][0]["prediction_interval"][1]-pred["components"][0]["effect"])
        # A single direct source must not be overwritten by a synthetic assumption.
        self.save(1, coexposure="B", record_type="source_only")
        self.assertEqual(vm.predict(self.data(), combined)["status"], "too little evidence")
        self.save(4, coexposure="B")
        self.save(5, coexposure="B")
        self.assertEqual(vm.predict(self.data(), combined)["case"], "direct")

    def test_simulated_animals_are_seeded_physically_bounded_and_marked(self):
        p = self.direct()
        first = vm.cohort({"Treatment": p}, 8, 42, control_label="Vehicle")
        self.assertEqual(first, vm.cohort({"Treatment": p}, 8, 42, control_label="Vehicle"))
        self.assertNotEqual(first, vm.cohort({"Treatment": p}, 8, 43, control_label="Vehicle"))
        self.assertEqual(len(first), 16)
        self.assertEqual(len({row["animal_id"] for row in first}), 16)
        self.assertTrue(all(row["data_kind"] == vm.STAMP and 0 <= row["Ejection fraction"] <= 100 for row in first))
        with self.assertRaisesRegex(ValueError, "supported"):
            vm.cohort({"A":dict(p, control_sd=None)}, 8, 1)

    def test_calibration_checks_frozen_forecasts_and_independent_measured_artifacts(self):
        p = self.direct()
        with patch("evolab.virtual_mouse.utc_now", return_value="2020-01-01T00:00:00+00:00"):
            frozen = vm.freeze_prediction(self.root, self.project, "a"*64, p)
        self.assertIsNone(vm.freeze_prediction(self.root,self.project,"a"*64,{**p,"effect":p["effect"]+.25}))
        def observed(cohort):
            row = dict(measurement(1), measured=True, observed_at="2021-02-03T00:00:00+00:00", treated_mean=25,
                       measurement_id=cohort)
            target = self.folder / ("measured-" + cohort + ".json")
            write_json(target, {"data_kind":"real", "checked":True,"design_fingerprint":"a"*64,"measurements":[row]})
            return {"artifact":target.name, "data_digest":hashlib.sha256(target.read_bytes()).hexdigest()}
        for i in range(5):
            cohort = f"cohort-{i}"
            ref = observed(cohort)
            summary = vm.record_calibration(self.root, frozen, ref, measurement_id=cohort)
            self.assertEqual(vm.record_calibration(self.root, frozen, ref, measurement_id=cohort), summary)
        self.assertEqual((summary["checked"], summary["covered"]), (5,0))
        updated = vm.predict({"quantitative": [r for r in self.data()["quantitative"] if r["by"] == "Researcher transcription"]},
                             query(), summary)
        self.assertGreater(updated["prediction_interval"][1], p["prediction_interval"][1])
        self.assertEqual(len([r for r in self.data()["quantitative"] if r["by"].startswith("Your lab")]), 5)
        ref = observed("wrong")
        with self.assertRaisesRegex(ValueError, "digest"):
            vm.record_calibration(self.root, frozen, {**ref,"data_digest":"wrong"}, measurement_id="wrong")
        target = self.folder / "simulated.json"
        write_json(target, {"data_kind":vm.STAMP, "checked":True})
        with self.assertRaisesRegex(ValueError, "real analysis"):
            vm.record_calibration(self.root, frozen, {"artifact":target.name,
                   "data_digest":hashlib.sha256(target.read_bytes()).hexdigest()}, measurement_id="f")
