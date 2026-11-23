import unittest

from evolab.power import estimate
from evolab import design_workflow


class DesignPowerTests(unittest.TestCase):
    def calculate(self, **overrides):
        inputs = dict(layout="two_group", means=[0, .5], sds=[1, 1], source="Researcher planning scenario")
        return estimate({**inputs, **overrides})

    def test_two_group_gpower_reference_and_attrition(self):
        # G*Power 3.1, means: difference between two independent means,
        # two-sided, d=0.5, alpha=.05, nominal power=.80, allocation 1:1.
        result = self.calculate(attrition=.2, unpowered_n=70, scenario_n=64)
        self.assertEqual(result["analyzable_n"], 64)
        self.assertEqual(result["n_per_group"], 80)
        self.assertEqual(result["enrolled_total"], 160)
        self.assertAlmostEqual(result["scenario_power"], .80146, places=4)
        self.assertIn("20 more", result["three_rs"])

    def test_one_way_reference_gpower(self):
        # https://stats.oarc.ucla.edu/other/gpower/one-way-anova-power-analysis/
        # UCLA's worked example gives total N=68 and power .951 at total N=100.
        result = self.calculate(layout="one_way", means=[550, 598, 598, 646],
                                sds=[80] * 4, method="ordinary", scenario_n=25)
        self.assertEqual(result["n_per_group"], 17)
        self.assertEqual(result["enrolled_total"], 68)
        self.assertAlmostEqual(result["scenario_power"], .951, places=3)

    def test_one_way_welch_handles_unequal_variances(self):
        params = dict(layout="one_way", means=[4., 5., 6.], sds=[1., 2., 3.], seed=32)
        result = self.calculate(**params)
        self.assertEqual(result, self.calculate(**params))
        self.assertIn("Welch", result["method"])
        self.assertGreaterEqual(result["achieved_power"], .8)
        with self.assertRaisesRegex(ValueError, "common"):
            self.calculate(**params, method="ordinary")

    def test_factorial_uses_requested_contrast_and_cell_count(self):
        # At the four-cell interaction [0,0,0,2], SD=1, ncp = sqrt(n),
        # F(df1=1, df2=4*(n-1), lambda=n), when n denotes n per cell.
        interaction = self.calculate(layout="factorial_2x2", means=[0, 0, 0, 2], sds=[1]*4)
        self.assertEqual(interaction["n_per_group"], 9)
        self.assertEqual(interaction["enrolled_total"], 36)
        factorial = dict(layout="factorial_2x2", means=[1, 3, 1, 3], sds=[1]*4)
        self.assertEqual(self.calculate(**factorial)["status"], "insufficient")
        self.assertEqual(self.calculate(**factorial, contrast="main_a")["effect"], 2)
        self.assertIsNone(self.calculate(**factorial, contrast="main_b")["n_per_group"])

    def test_conservative_estimate_is_closest_to_null_in_each_direction(self):
        for means, interval, expected in [([5, 4], [-1.6, -.4], -.4), ([4, 5], [.4, 1.6], .4)]:
            with self.subTest(interval=interval):
                result = self.calculate(means=means, effect_interval=interval, conservative=True)
                self.assertEqual(result["effect"], expected)
                self.assertGreater(result["n_per_group"], self.calculate(means=means)["n_per_group"])
        zero = self.calculate(effect_interval=[-.1, .9], conservative=True, scenario_n=20)
        self.assertIsNone(zero["n_per_group"])
        self.assertEqual(zero["scenario_power"], .05)

    def test_repeated_change_simulation_with_known_two_group_reference(self):
        # Equal single-visit SD=1 and correlation=.5 imply change SD=1.
        # The two-time group-by-time contrast then targets difference in changes.
        params = dict(layout="repeated", means=[[3., 3.], [3., 4.]], correlation=.5, scenario_n=17, seed=13)
        result = self.calculate(**params)
        analytic = self.calculate(means=[0, 1], scenario_n=17)
        self.assertAlmostEqual(result["scenario_power"], analytic["scenario_power"], delta=.023)
        self.assertEqual(result, self.calculate(**{**params, "means": [0, 1]}))
        low_corr = self.calculate(**{**params, "correlation": 0})
        self.assertGreater(low_corr["n_per_group"], result["n_per_group"])

    def test_near_null_and_extreme_effects_stay_finite(self):
        self.assertEqual(self.calculate(means=[0, 1e-8])["status"], "insufficient")
        self.assertEqual(self.calculate(means=[0, 1e12])["achieved_power"], 1.)
        self.assertEqual(self.calculate(layout="one_way", method="ordinary", means=[0, 1e12])["achieved_power"], 1.)

    def test_repeated_forecasts_use_change_variance_and_first_final_ranges(self):
        first = {"means":[10,10], "sds":[2,1], "mean_ranges":[[10,10],[9,11]], "source":"Baseline"}
        final = {"means":[12,16], "sds":[2,3], "mean_ranges":[[12,12],[15,17]], "source":"Final"}
        paired = design_workflow._paired_inputs(first, final, .5, True)
        self.assertEqual(paired["means"], [2,6])
        self.assertAlmostEqual(paired["sds"][1]**2, 7)
        self.assertEqual(paired["effect_interval"], [2,6])
        self.assertEqual(self.calculate(**paired, layout="repeated", correlation=.5)["effect"], 2)

    def test_validation(self):
        for fields in [dict(source=" "), dict(sds=[0, 1]), dict(means=[None, 1]), dict(sds=[True, 1]),
                       dict(attrition=1), dict(target_power=.01), dict(alpha=float("nan")), dict(scenario_n=False),
                       dict(conservative=True, effect_interval=[1, 2]), dict(layout="repeated", correlation=1),
                       dict(means=[0, 1, 2]), dict(layout="repeated", correlation=None),
                       dict(means=[0, 10**400]), dict(unpowered_n=-1)]:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.calculate(**fields)
