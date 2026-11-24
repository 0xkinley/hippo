import json
import unittest

import numpy as np
from scipy import stats

from evolab import clinical_analysis, clinical_figures, clinical_schema


LOCKED = {
    "version": 1, "fingerprint": "test-lock",
    "protocol": {"outcome": "Admission to critical care", "outcome_window": "Within seven days of index",
                 "missing_data": "Summarize missing values by group and use complete cases for models.",
                 "exposure": "Elevated admission marker", "comparison": "Admission marker in range",
                 "study_start": "2022-01-01", "study_end": "2023-12-31"},
    "collection_fields": [
        {"key": "severity", "label": "Severity recorded", "type": "binary", "role": "confounder",
         "minimum": None, "maximum": None, "unit": ""},
        {"key": "measure_before", "label": "Baseline measure", "type": "number", "role": "baseline",
         "pair": "marker", "minimum": 0, "maximum": 1000, "unit": "U/L"},
        {"key": "measure_after", "label": "Follow-up measure", "type": "number", "role": "followup",
         "pair": "marker", "minimum": 0, "maximum": 1000, "unit": "U/L"},
    ],
}


def _rows():
    rng = np.random.default_rng(123)
    rows = []
    for group, shift in (("exposed", .06), ("comparison", 0)):
        for index in range(100):
            severe = int(rng.random() < .35)
            event = int(rng.random() < .35 + shift + severe * .18)
            baseline = float(rng.uniform(10, 25))
            rows.append({"group": group, "outcome_event": event,
                         "age": min(age := int(rng.integers(20, 96)), 90), "age_90_plus": age >= 90,
                         "severity": severe if index else None, "measure_before": baseline,
                         "measure_after": baseline + float(rng.normal(2, 1)) if index else None,
                         "followup_days": 7, "event_days": int(rng.integers(1, 8)) if event else None,
                         "extra_record_field": "patient row is never a result"})
    return rows


def _analyse(rows, *, settings=None, survival=True, literature=(), study_kind="synthetic", locked=LOCKED):
    locked = {**locked, "analysis_plan": settings or {}, "time_to_event": survival}
    dataset = {"schema": clinical_schema.describe(locked), "rows": rows, "data_kind": study_kind,
               "id": "test-data", "seal": "test-seal", "flow": {"submitted": len(rows), "excluded": 0, "duplicates": 0}}
    return clinical_analysis.analyse(locked, dataset, literature=literature)


class ClinicalAnalysisTests(unittest.TestCase):
    def test_unavailable_comparisons_explain_the_reason_and_requirement(self):
        comparison = clinical_analysis._comparison({"exposed": {"events": 1, "total": 2},
                                                    "comparison": {"events": 0, "total": 0}}, "auto", True)
        self.assertIsNone(comparison["test"]["p"])
        self.assertIn("no evaluable outcomes; record outcomes in both groups", comparison["reason"])
        one_pair = clinical_analysis._paired_test([1], [2], "paired_t")
        self.assertIsNone(one_pair["p"])
        self.assertEqual(one_pair["reason"], "Only 1 complete pair; at least 2 needed.")

    def test_real_form_schema_yields_aggregate_table_and_missingness(self):
        result = _analyse(_rows())
        self.assertEqual(result["flow"]["submitted"], 200)
        self.assertEqual(result["flow"]["included"], 200)
        self.assertEqual(result["source"]["dataset_fingerprint"], "test-seal")
        self.assertEqual(result["source"]["design_fingerprint"], LOCKED["fingerprint"])
        self.assertEqual({item["key"] for item in result["table1"]}, {"age", "severity", "measure_before"})
        missing = {item["key"]: item["groups"]["exposed"] for item in result["missingness"]}
        self.assertEqual(missing["severity"], {"missing": 1, "total": 100})
        self.assertEqual(missing["event_days"], {"missing": 0, "total": result["incidence"]["exposed"]["events"]})
        self.assertEqual(missing["followup_days"]["missing"], 0)
        self.assertFalse({"record_code", "index_date", "followup_date", "event_date"} & missing.keys())
        age = next(item for item in result["table1"] if item["key"] == "age")
        self.assertGreater(age["groups"]["exposed"]["age_90_plus"], 0)
        encoded = json.dumps(result, allow_nan=False)
        self.assertNotIn("extra_record_field", encoded)
        self.assertNotIn("patient row is never a result", encoded)
        self.assertNotIn('"rows"', encoded)

    def test_wilson_incidence_and_relative_effects_match_reference_calculations(self):
        rows = _rows()
        result = _analyse(rows)
        first, second = result["incidence"].values()
        self.assertEqual(result["comparison"]["table"], [[first["events"], 100 - first["events"]],
                                                         [second["events"], 100 - second["events"]]])
        count = sum(row["outcome_event"] for row in rows if row["group"] == "exposed")
        self.assertAlmostEqual(first["rate"], count / 100)
        expected = stats.binomtest(count, 100).proportion_ci(method="wilson")
        np.testing.assert_allclose(first["interval"], expected)
        self.assertAlmostEqual(result["comparison"]["risk_ratio"]["estimate"], first["rate"] / second["rate"])
        test = stats.chi2_contingency(result["comparison"]["table"], correction=False)
        self.assertAlmostEqual(result["comparison"]["test"]["p"], test.pvalue)
        sparse = _analyse([row for row in rows[:5] + rows[-5:]])["comparison"]
        self.assertEqual(sparse["test"]["method"], "Fisher’s exact test")
        self.assertAlmostEqual(sparse["test"]["p"], stats.fisher_exact(sparse["table"]).pvalue)
        locked_pearson = _analyse(rows[:5] + rows[-5:], settings={"comparison_test": "chi_square"})["comparison"]
        self.assertIsNone(locked_pearson["test"]["p"])
        self.assertIn("locked Pearson", locked_pearson["test"]["reason"])
        locked_fisher = _analyse(rows, settings={"comparison_test": "fisher"})["comparison"]
        self.assertEqual(locked_fisher["test"]["method"], "Fisher’s exact test")

    def test_zero_events_and_outcome_selected_sampling(self):
        rows = [{"group": group, "outcome_event": event}
                for group, statuses in (("exposed", [0, 0, 1]), ("comparison", [0, 0, 0])) for event in statuses]
        result = _analyse(rows)
        rr = result["comparison"]["risk_ratio"]
        self.assertTrue(rr["unbounded"]["estimate"])
        self.assertTrue(rr["unbounded"]["upper"])
        self.assertIsNone(rr["estimate"])
        self.assertGreater(rr["interval"][0], 0)
        self.assertEqual(result["incidence"]["comparison"]["interval"][0], 0)
        result = _analyse(rows, settings={"sampling": "outcome_selected"})
        self.assertIsNone(result["incidence"]["comparison"]["rate"])
        self.assertIsNone(result["survival"])
        self.assertIsNone(result["comparison"]["risk_ratio"])
        self.assertIsNotNone(result["comparison"]["odds_ratio"])
        self.assertNotIn("incidence", [item["id"] for item in clinical_figures.available(result)])
        no_events = _analyse([{**row, "outcome_event": 0} for row in rows])
        self.assertIsNone(no_events["comparison"]["odds_ratio"])
        self.assertIsNone(no_events["comparison"]["risk_ratio"])
        self.assertIsNone(no_events["comparison"]["test"]["p"])
        json.dumps(no_events, allow_nan=False)

    def test_prespecified_adjustment_and_separation_checks(self):
        rows = _rows()
        fitted = _analyse(rows)["comparison"]["adjusted"]
        self.assertEqual(fitted["n"], 198)
        self.assertEqual(fitted["excluded"], 2)
        self.assertEqual(fitted["confounders"], [{"key": "severity", "label": "Severity recorded"}])
        self.assertTrue(all(item["passed"] for item in fitted["checks"]))
        self.assertLess(fitted["interval"][0], fitted["estimate"])
        self.assertGreater(fitted["interval"][1], fitted["estimate"])
        separation = _analyse([{**row, "severity": row["outcome_event"]} for row in rows])["comparison"]["adjusted"]
        self.assertIsNone(separation["estimate"])
        self.assertIn("Separation", separation["reason"])
        collinear = _analyse([{**row, "severity": 1} for row in rows])["comparison"]["adjusted"]
        self.assertIsNone(collinear["estimate"])
        self.assertIn("redundant", collinear["reason"])
        skipped = _analyse(rows, settings={"adjust": False})["comparison"]["adjusted"]
        self.assertIsNone(skipped["estimate"])
        self.assertNotIn("n", skipped)

    def test_paired_tests_and_tied_event_before_censoring(self):
        rows = _rows()
        result = _analyse(rows)
        self.assertEqual(len(result["paired"]), 2)
        pair = result["paired"][0]
        differences = [row["measure_after"] - row["measure_before"] for row in rows[:100] if row["measure_after"] is not None]
        self.assertEqual(pair["n"], len(differences))
        self.assertEqual(pair["excluded"], 1)
        self.assertAlmostEqual(pair["estimate"], np.mean(differences))
        self.assertAlmostEqual(pair["p"], stats.ttest_1samp(differences, 0).pvalue)
        self.assertGreaterEqual(pair["p_adjusted"], pair["p"])
        w = _analyse(rows, settings={"paired_test": "wilcoxon"})["paired"][0]
        self.assertAlmostEqual(w["p"], stats.wilcoxon(differences).pvalue)
        tied = _analyse([
            {"group": "exposed", "outcome_event": 1, "event_days": 1, "followup_days": 1},
            {"group": "exposed", "outcome_event": 0, "followup_days": 1},
            {"group": "exposed", "outcome_event": 1, "event_days": 2, "followup_days": 2},
        ])["survival"]["groups"]["exposed"]
        self.assertEqual(tied["points"][0]["at_risk"], 3)
        self.assertAlmostEqual(tied["points"][0]["event_free"], 2 / 3)
        self.assertEqual(tied["points"][1]["at_risk"], 1)
        self.assertEqual(tied["points"][1]["event_free"], 0)

    def test_literature_and_each_rendered_figure_use_aggregate_results_only(self):
        papers = [
            {"pmid": "1234", "title": "Example published results", "events": 1, "total": 300,
             "group": "exposed", "verified_match": True, "mutable_extra": "ignored"},
            {"pmid": "5678", "title": "Unreviewed match", "events": 0, "total": 10, "group": "comparison"},
            {"pmid": "9101", "title": "Broken count", "events": 10, "total": 1, "group": "comparison"},
        ]
        result = _analyse(_rows(), literature=papers)
        records = result["literature"]["records"]
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]["relationship"], "Measured interval lies higher")
        self.assertIn("checked", records[1]["relationship"])
        self.assertNotIn("mutable_extra", records[0])
        plans = clinical_figures.available(result)
        self.assertEqual({item["id"] for item in plans}, set(clinical_figures.TITLES))
        for plot in plans:
            with self.subTest(plot=plot["id"]):
                assets = clinical_figures.render(result, plot["id"])
                self.assertIn(b"SYNTHETIC", assets["legend"])
                self.assertIn(b"SYNTHETIC", assets["svg"])
                self.assertIn(b"SYNTHETIC", assets["png"])
                self.assertTrue(assets["pdf"].startswith(b"%PDF"))

    def test_locked_fingerprint_and_real_synthetic_boundary(self):
        with self.assertRaisesRegex(ValueError, "different locked"):
            clinical_analysis.analyse(LOCKED, {"schema": {"protocol_fingerprint": "changed"}})
        with self.assertRaisesRegex(ValueError, "synthetic demonstration"):
            _analyse(_rows(), study_kind="simulated")


if __name__ == "__main__":
    unittest.main()
