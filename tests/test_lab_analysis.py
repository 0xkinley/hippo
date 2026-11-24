import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import warnings

import numpy as np

from evolab import experiment_design, lab_analysis


VISITS = ["Baseline", "Day 7", "Day 14"]
ARMS = ("Vehicle", "Drug", "Stress", "Both")


def locked(layout="two_group", *, outcomes=None, visits=None, **options):
    assays = outcomes or {"EF": "continuous"}
    groups = {"two_group": ARMS[:2], "one_way": ARMS[:3], "factorial_2x2": ARMS, "repeated": ARMS[:2]}[layout]
    design = {
        "layout": layout, "arms": [{"name": group, "factor_a": i % 2, "factor_b": i // 2,
                                    "intervention": "Drug" if i % 2 else "",
                                    "coexposure": "Stress" if i // 2 else ""} for i, group in enumerate(groups)],
        "primary_outcome": next(iter(assays)), "secondary_outcomes": list(assays)[1:],
        "assays": assays, "time_points": visits or ["Day 14"], "alpha": .05, "n_per_group": 4,
        "experimental_unit": "Individual animal",
        **options,
    }
    design["analysis_plan"] = experiment_design._analysis(design)
    return design


def measured(group, number, value, *, outcome="EF", kind="continuous", visit="Day 14", **extras):
    row = {"animal_id": f"{group}-{number}", "group": group, "time_point": visit, "outcome": outcome,
           "kind": kind, "sex": "female", "cage": "C1", "unit": "%" if kind == "continuous" else "",
           "exclude_reason": "", **extras}
    if kind == "continuous":
        row["value"] = value
    else:
        row["target"], row["reference"] = value
    return row


def analyse(design, rows, kind="real"):
    data = lab_analysis.analyse(design, {"rows": rows, "data_kind": kind}, design_fingerprint="example-lock")
    json.dumps(data, allow_nan=False)
    return data


class LabAnalysisTests(unittest.TestCase):
    def test_unavailable_locked_tests_explain_sample_count_and_variance(self):
        for layout, groups in (("two_group", ARMS[:2]), ("one_way", ARMS[:3]), ("factorial_2x2", ARMS)):
            with self.subTest(layout=layout):
                rows = [measured(group, 1, 10) for group in groups]
                outcome = analyse(locked(layout), rows)["outcomes"][0]
                self.assertEqual(outcome["status"], "unavailable")
                self.assertEqual(outcome["unavailable_reason"], "Only 1 animal per group. At least 2 needed.")
                self.assertIn(outcome["unavailable_reason"], outcome["tests"][0]["text"])
                if layout == "two_group":
                    self.assertIsNone(outcome["tests"][1]["p"])
                    self.assertIn("Tied measurements need at least 2 animals per group", outcome["tests"][1]["text"])
                repeated_values = rows + [measured(group, 2, 10) for group in groups]
                outcome = analyse(locked(layout), repeated_values)["outcomes"][0]
                self.assertIn("variation. Check the measurements for repeats or rounding.", outcome["unavailable_reason"])

    def test_assay_presence_uses_file_kinds_even_when_no_rows_match_an_outcome(self):
        design = locked(outcomes={"EF": "continuous", "Gene": "qpcr", "Protein": "western"})
        rows = [measured(group, i, value) for group in ARMS[:2] for i, value in enumerate([9, 10])]
        data = {"data_kind": "synthetic", "rows": rows, "files": [{"kind": "continuous"}, {"kind": "qpcr"}]}
        _, gene, protein = lab_analysis.analyse(design, data)["outcomes"]
        self.assertTrue(gene["assay_uploaded"])
        self.assertIn("Include rows mapped", gene["unavailable_reason"])
        self.assertFalse(protein["assay_uploaded"])
        self.assertNotIn("unavailable_reason", protein)
        self.assertEqual(protein["tests"], [])

    def test_welch_and_exact_tied_permutation_match_reference(self):
        rows = [measured(group, i, value) for group, sample in zip(ARMS, ([1, 2, 2, 4, 4], [4, 7, 8, 9, 10]))
                for i, value in enumerate(sample)]
        result = analyse(locked(), rows)["outcomes"][0]
        welch, mann = result["tests"]
        self.assertAlmostEqual(welch["statistic"], 4.195906791483445)
        self.assertAlmostEqual(welch["p"], .004889149540973596)
        self.assertAlmostEqual(welch["effect"], 5.0)
        self.assertEqual((result["plot_unit"], result["effect_unit"]), ("%", "percentage points"))
        self.assertIn("Estimated difference +5 percentage points", welch["text"])
        self.assertLess(welch["interval"][0], welch["effect"])
        self.assertGreater(welch["interval"][1], welch["effect"])
        self.assertEqual(welch["effect_size"]["name"], "Hedges’ g")
        self.assertIsNotNone(welch["effect_size"]["interval"])
        self.assertEqual(mann["statistic"], 24.0)
        self.assertAlmostEqual(mann["p"], 6 / 252)
        self.assertIn(welch["display_numbers"]["p"], welch["text"])
        self.assertEqual([x["n"] for x in result["group_summaries"]], [5, 5])

    def test_welch_and_ordinary_anova_keep_the_locked_family(self):
        rows = [measured(group, i, value) for group, sample in zip(ARMS, ([4, 5, 6, 7], [6, 8, 8, 9, 11], [5, 7, 9, 12, 14, 16]))
                for i, value in enumerate(sample)]
        reference = [("welch_anova_games_howell", 5.743871013941401, .02871493801776552, "Games–Howell", .06176806),
                     ("anova_tukey", 3.3444753946146704, .07007739566670745, "Tukey HSD/Tukey–Kramer", .35118499)]
        for method, f, p, posthoc, p_pair in reference:
            with self.subTest(method=method):
                design = locked("one_way", one_way_method=method)
                outcome = analyse(design, rows)["outcomes"][0]
                main, contrast_1, contrast_2, pair, *_ = outcome["tests"]
                self.assertAlmostEqual(main["statistic"], f)
                self.assertAlmostEqual(main["p"], p)
                self.assertGreaterEqual(contrast_1["p_adjusted"], contrast_1["p"])
                self.assertGreaterEqual(contrast_2["p_adjusted"], contrast_2["p"])
                self.assertEqual(pair["test"], posthoc)
                self.assertAlmostEqual(pair["p_adjusted"], p_pair, places=7)
                self.assertEqual(pair["interval_adjustment"], "simultaneous")
                self.assertEqual(contrast_1["interval_adjustment"], "unadjusted")
                self.assertIn("Unadjusted 95% confidence interval", contrast_1["text"])

    def test_factorial_interaction_first_and_holm_simple_effects(self):
        groups = ([18, 20, 22, 20], [17, 20, 22, 21], [19, 23, 20, 22], [9, 10, 12, 13])
        rows = [measured(group, i, value) for group, sample in zip(ARMS, groups)
                for i, value in enumerate(sample)]
        result = analyse(locked("factorial_2x2"), rows)["outcomes"][0]
        interaction, *simple = result["tests"]
        self.assertEqual(interaction["contrast"], "interaction")
        self.assertEqual(interaction["effect"], -10.0)
        self.assertAlmostEqual(interaction["statistic"], 100 / 3.5)
        self.assertAlmostEqual(interaction["effect_size"]["value"], (100 / 3.5) / (100 / 3.5 + 12))
        self.assertTrue(interaction["text"].startswith("At Day 14, the estimated effect of Drug was larger with Stress."))
        self.assertIn("estimated effect of Drug was +0 percentage points without Stress and -10 percentage points with it",
                      interaction["text"])
        self.assertEqual(len(simple), 4)
        self.assertTrue(all(t["p_adjusted"] >= t["p"] for t in simple))

        no_interaction = [measured(group, i, value)
                          for group, sample in zip(ARMS, [*groups[:3], groups[2]])
                          for i, value in enumerate(sample)]
        result = analyse(locked("factorial_2x2"), no_interaction)["outcomes"][0]
        self.assertEqual(len(result["tests"]), 1)
        self.assertEqual(result["tests"][0]["p"], 1.0)

        planned = analyse(locked("factorial_2x2", factorial_contrast="main_a"), rows)["outcomes"][0]
        self.assertEqual(planned["tests"][0]["role"], "secondary_outcome")
        self.assertEqual(planned["tests"][1]["role"], "primary")
        self.assertEqual(planned["tests"][1]["effect"], -5.0)

    def test_unavailable_factorial_analysis_preserves_locked_main_effect(self):
        design = locked("factorial_2x2", factorial_contrast="main_a")
        for rows in ([], [measured(group, i, 20 + i // 2) for group in ARMS for i in range(2)]):
            result = analyse(design, rows)["outcomes"][0]
            self.assertEqual(result["status"], "unavailable")
            interaction, primary = result["tests"]
            self.assertEqual((interaction["contrast"], interaction["role"]), ("interaction", "secondary_outcome"))
            self.assertEqual((primary["contrast"], primary["role"]), ("main_a", "primary"))
            self.assertIsNone(primary["p"])

    def test_factorial_multivisit_plan_pins_a_secondary_trajectory(self):
        residuals = [[0, -1, 2, -2, 1], [0, 1, -1, -2, 2], [2, -2, 0, 1, -1]]
        design = locked("factorial_2x2", visits=VISITS)
        self.assertEqual(design["analysis_plan"][0]["method_id"], "factorial_anova")
        self.assertEqual(design["analysis_plan"][0]["longitudinal"]["method_id"], "linear_mixed_model")
        rows = [measured(group, subject, 40 + offset + time * g + residuals[time][subject],
                         visit=visit)
                for g, group in enumerate(ARMS) for subject, offset in enumerate([-4, -2, 0, 2, 4])
                for time, visit in enumerate(VISITS)]
        tests = analyse(design, rows)["outcomes"][0]["tests"]
        self.assertEqual(tests[0]["test"], "Two-way ANOVA")
        trajectory = next(t for t in tests if t["label"] == "Group-by-visit interaction")
        self.assertEqual(trajectory["role"], "secondary_outcome")
        self.assertGreater(trajectory["statistic"], 0)
        self.assertGreaterEqual(trajectory["p_adjusted"], trajectory["p"])

    def test_repeated_first_to_final_uses_animal_random_intercepts(self):
        residuals = [[0, -1, 2, -2, 1], [0, 1, -1, -2, 2], [2, -2, 0, 1, -1]]
        rows = [measured(group, subject, 40 + offset + time * slope + residuals[time][subject],
                         visit=visit)
                for group, slope in zip(ARMS[:2], [2, 5])
                for subject, offset in enumerate([-4, -2, 0, 2, 4])
                for time, visit in enumerate(VISITS)]
        result = analyse(locked("repeated", visits=VISITS), rows)["outcomes"][0]
        effect, *visits = result["tests"]
        expected_change = (50 - 40) - (44 - 40)
        self.assertAlmostEqual(effect["effect"], expected_change)
        # In this balanced design, remove the animal and visit means to isolate the
        # within-animal error. The random intercept cancels from a first-to-final change.
        errors = np.asarray(residuals)
        within = errors - errors.mean(axis=0) - errors.mean(axis=1, keepdims=True) + errors.mean()
        residual_variance = np.square(within).sum() / ((errors.shape[0] - 1) * (errors.shape[1] - 1))
        se = np.sqrt(4 * residual_variance / errors.shape[1])
        margin = 1.959963984540054 * se
        self.assertAlmostEqual(effect["residual_variance"], residual_variance, places=5)
        self.assertAlmostEqual(effect["statistic"], expected_change / se, places=5)
        np.testing.assert_allclose(effect["interval"], [expected_change - margin, expected_change + margin], atol=1e-5)
        self.assertGreater(effect["random_intercept_variance"], 0)
        self.assertLess(effect["p"], .05)
        self.assertEqual([t["time_point"] for t in visits], VISITS)
        self.assertTrue(all(t["p_adjusted"] >= t["p"] for t in visits))
        self.assertIsNone(result["assumptions"]["normality"]["p"])
        self.assertIn("repeat within animals", result["assumptions"]["normality"]["note"])

    def test_mixed_model_rejects_unreliable_hessian(self):
        design = locked("repeated", visits=VISITS)
        rows = [measured(group, subject, 40 + subject * 2 + time * slope, visit=visit)
                for group, slope in zip(ARMS[:2], [2, 5]) for subject in range(3)
                for time, visit in enumerate(VISITS)]

        def failed_fit(*args, **kwargs):
            warnings.warn("The Hessian matrix at the estimated parameter values is not positive definite.")
            return SimpleNamespace(converged=True, fe_params=np.zeros(6), cov_params=lambda: np.eye(6))

        with patch("statsmodels.regression.mixed_linear_model.MixedLM.fit", side_effect=failed_fit):
            result = analyse(design, rows)["outcomes"][0]
        self.assertEqual(result["status"], "unavailable")
        self.assertIn("did not converge reliably", result["assumptions"]["mixed_model"])

    def test_individual_animal_model_rejects_grouped_treatment_unit(self):
        for unit in ("Cage", "Litter", "Technical replicate", "", None):
            with self.subTest(unit=unit), self.assertRaisesRegex(ValueError, "individual animal"):
                analyse(locked(experimental_unit=unit), [])

    def test_blocked_design_matches_within_block_contrast(self):
        rows = [measured(group, b * 2 + i, 20 + 10 * b + effect + deviation, block=f"Block {b}")
                for group, effect in zip(ARMS, [0, -4]) for b in range(2)
                for i, deviation in enumerate([-1, 1])]
        result = analyse(locked(strategy="replication"), rows)["outcomes"][0]["tests"][0]
        self.assertAlmostEqual(result["effect"], -4.0)
        self.assertLess(result["p"], .01)

    def test_qpcr_and_western_transform_raw_animal_rows(self):
        design = locked(outcomes={"Gene": "qpcr", "Protein": "western"})
        rows = []
        for group, a in zip(ARMS[:2], [0, 2]):
            for i, shift in enumerate([0, .1, .2]):
                rows += [measured(group, i, (22 - a + shift * 2, 20 + shift), kind="qpcr", outcome="Gene", replicate="a"),
                         measured(group, i, (22 - a + shift * 2, 20 + shift), kind="qpcr", outcome="Gene", replicate="b"),
                         measured(group, i, (2 + a + shift, 2), kind="western", outcome="Protein")]
        gene, protein = analyse(design, rows)["outcomes"]
        self.assertEqual(gene["analysis_unit"], "ΔCt")
        self.assertAlmostEqual(gene["tests"][0]["effect"], -2)
        fold = lab_analysis.qpcr_readout(gene)
        self.assertEqual(fold["comparison"], "Drug versus Vehicle")
        self.assertAlmostEqual(fold["estimates"][0]["value"], 4)
        mouse = next(p for p in gene["plot_points"] if p["animal_id"] == "Drug-1")
        self.assertEqual(mouse["technical_replicates"], 2)
        self.assertAlmostEqual(mouse["value"], 4.0)
        self.assertEqual(gene["group_summaries"][0]["n"], 3)
        self.assertEqual(protein["analysis_unit"], "log ratio")
        self.assertAlmostEqual(protein["group_summaries"][0]["mean"], 1.0)
        self.assertIn("Holm", protein["tests"][0]["adjustment"])

    def test_qpcr_fold_readout_tracks_both_strata_and_requires_an_observed_reference(self):
        design = locked("factorial_2x2", outcomes={"Gene": "qpcr"})
        rows = [
            measured(group, i, (20 + mean + shift, 20), kind="qpcr", outcome="Gene")
            for group, mean in zip(ARMS, [2, 1, 4, 5])
            for i, shift in enumerate([-.2, 0, .2])
        ]
        gene = analyse(design, rows)["outcomes"][0]
        readout = lab_analysis.qpcr_readout(gene)
        self.assertEqual(readout["comparison"], "Drug")
        self.assertEqual(readout["visit"], "Day 14")
        self.assertEqual([row["label"] for row in readout["estimates"]], ["without Stress", "with Stress"])
        for row, expected in zip(readout["estimates"], [2, .5], strict=True):
            self.assertAlmostEqual(row["value"], expected)
        no_control = analyse(design, [row for row in rows if row["group"] != ARMS[0]])["outcomes"][0]
        self.assertIsNone(lab_analysis.qpcr_readout(no_control))

    def test_ambiguous_repeats_block_inference_and_outliers_are_retained(self):
        rows = [measured(group, i, value) for group, sample in zip(ARMS, ([1, 1.1, .9, 100], [1, 1, 1.2, 1.1]))
                for i, value in enumerate(sample)]
        result = analyse(locked(), rows, "synthetic")
        self.assertEqual(result["reviewer"]["verdict"], "reject")
        outcome = result["outcomes"][0]
        self.assertEqual(outcome["assumptions"]["influential_points"][0]["animal_id"], "Vehicle-3")
        self.assertEqual(len(outcome["plot_points"]), 8)
        self.assertEqual(outcome["status"], "analysed")

        exclude = {**rows[-1], "exclude_reason": "Measurement was obtained outside the locked protocol."}
        result = analyse(locked(), [*rows[:-1], exclude, rows[0]])
        self.assertEqual(result["outcomes"][0]["exclusions"][0]["exclude_reason"], exclude["exclude_reason"])
        self.assertEqual(result["outcomes"][0]["tests"], [])
        self.assertIn("pseudoreplication", [item["code"] for item in result["reviewer"]["findings"]])

    def test_legacy_method_is_read_without_changing_protocol(self):
        design = locked()
        del design["analysis_plan"][0]["method_id"]
        del design["analysis_plan"][0]["summary_statistic"]
        source_hash = experiment_design._hash(design)
        result = analyse(design, [])
        self.assertEqual(result["outcomes"][0]["status"], "unavailable")
        self.assertEqual(result["outcomes"][0]["summary_statistic"], "mean_sd")
        self.assertEqual(experiment_design._hash(design), source_hash)
        data = [measured("Vehicle", 0, 2, data_kind="simulated")]
        with self.assertRaisesRegex(ValueError, "analysed separately"):
            analyse(design, data)
