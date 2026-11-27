"""Audit the same estimand on a fixed analysis and keep all row data out of model traffic."""
from copy import deepcopy
import json
import math
import tempfile
import unittest

from scipy import stats
from statsmodels.discrete.discrete_model import Logit

from evolab import analysis_audit as calc
from evolab import clinical_analysis, lab_analysis
from evolab.agents import analysis_target, audit, validation
from evolab.agents.contracts import ToolContext
from evolab.storage import Store
from scripts import eval_audit
from tests.test_lab_analysis import analyse, locked, measured


class AnalysisAuditorTests(unittest.TestCase):
    def test_replay_required_plants_clean_control_and_immutable_primary(self):
        records = eval_audit.run_cases()
        self.assertEqual(len(records), 4)
        for record in records:
            with self.subTest(case=record["case"]):
                self.assertTrue(record["passed"], record["run"]["steps"])
                self.assertTrue(record["metrics"]["primary_unchanged"])
                self.assertNotIn("plot_points", json.dumps(record["run"]["receipts"]))
                self.assertNotIn(eval_audit.CANARY, json.dumps(record["run"]))

    def test_report_schema_excludes_clear_diagnostics_and_damaged_sensitivity_text(self):
        saved = eval_audit.ROOT / "evals/agents/live-runs/2026-11-27/123106Z-21e1"
        for case in ("balanced-control", "planted-outlier"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as tmp:
                store = Store(tmp)
                project = eval_audit._lab(store, case)
                check, alternative = audit.tool_definitions()
                evidence = {}
                ctx = ToolContext(store, project, evidence=evidence)
                for key, tool, args in (("r1", check, {}), ("r2", alternative, {"method": calc.HC3}),
                                        ("r3", alternative, {"method": calc.CLASSICAL})):
                    evidence[key] = {"id": key, "tool": tool.name, "value": tool.handler(ctx, args).value}
                spec = audit.make_spec()
                schema = spec.synthesis_schema(deepcopy(spec.output_schema), evidence)
                failed = json.loads((saved / f"audit-audit-{case}.json").read_text())["run"]["final_draft"]
                self.assertTrue(validation.schema_problems(failed, schema))
                verdict, statements = audit._report(list(evidence.values()))
                findings = [{"text": text, "agent": spec.name, "receipts": [key]} for text, key in statements]
                repaired = {**failed, "findings": findings}
                self.assertEqual(schema["properties"]["verdict"]["enum"], [verdict])
                self.assertEqual(validation.schema_problems(repaired, schema), [])
                audit.validate_final(repaired, evidence)
                repaired["findings"][-1]["receipts"] = ["r1"]
                with self.assertRaises(ValueError):
                    audit.validate_final(repaired, evidence)

    def test_same_estimand_for_two_arm_factorial_block_and_repeated_pairs(self):
        for layout, options in (("two_group", {}), ("one_way", {}), ("factorial_2x2", {"factorial_contrast":"main_a"}),
                                ("two_group", {"block_adjustment": True}), ("repeated", {"visits":["Day 0", "Day 14"]})):
            with self.subTest(layout=layout, options=options):
                design = locked(layout, **options)
                if options.get("block_adjustment"):
                    design["analysis_plan"][0].update(method_id="blocked_linear_model",
                        test="Linear model with treatment and prespecified replication block")
                rows = []
                for arm, group in enumerate(design["arms"]):
                    for i in range(12):
                        start = 40 + ((i * 17) % 7)
                        for visit in design["time_points"]:
                            change = arm * 2 + (i % 5) * .3 if visit == "Day 14" else 0
                            rows.append(measured(group["name"], i, start + change, visit=visit, block=str(i % 3)))
                outcome = analyse(design, rows)["outcomes"][0]
                estimate, p, _ = calc.lab_sensitivity(design, outcome, calc.lab_methods(design)[0])
                self.assertTrue(math.isfinite(p))
                if layout == "one_way":
                    self.assertIsNone(estimate)
                else:
                    self.assertAlmostEqual(estimate, 2)

    def test_closed_tools_reject_another_id_unsupported_or_duplicate_method(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp)
            ctx = ToolContext(store, eval_audit._lab(store, "balanced-control"))
            check, alternative = audit.tool_definitions()
            for tool in (check, alternative):
                with self.assertRaises(ValueError):
                    validation.validate({"analysis_id":"deadbeefdeadbeef"}, tool.input_schema)
            with self.assertRaises(ValueError):
                alternative.handler(ctx, {"method":calc.HC3})
            base = {"id":"r1", "tool":check.name, "value":check.handler(ctx, {}).value}
            records = {"r1":base}
            ctx = ToolContext(store, ctx.project, evidence=records)
            with self.assertRaises(ValueError):
                alternative.handler(ctx, {"method":calc.EXACT})
            records["r2"] = {"id":"r2","tool":alternative.name,"value":alternative.handler(ctx, {"method":calc.HC3}).value}
            with self.assertRaises(ValueError):
                alternative.handler(ctx, {"method":calc.HC3})
            output = deepcopy(json.loads(eval_audit.FIXTURE.read_text())["balanced-control"]["response"])
            audit.validate_final(output, records)
            output["verdict"] = "fragile"
            with self.assertRaises(ValueError):
                audit.validate_final(output, records)

    def test_legacy_trajectory_rank_and_subset_primaries_cannot_certify_mean_contrasts(self):
        for layout, other_method, other_label in (
                ("repeated", "Linear mixed model with an animal random intercept", "Group-by-visit interaction"),
                ("two_group", "Mann–Whitney U", "Ordering probability"),
                ("one_way", "Welch one-way ANOVA", "Pairwise contrast")):
            with self.subTest(layout=layout):
                design = locked(layout, visits=["Day 0", "Day 7", "Day 14"] if layout == "repeated" else None)
                rows = [measured(arm["name"], i, 40 + i % 5 + visit + (i % 3) * visit + group, visit=time)
                        for group, arm in enumerate(design["arms"]) for i in range(12)
                        for visit, time in enumerate(design["time_points"])]
                outcome = analyse(design, rows)["outcomes"][0]
                primary = lab_analysis._main_test(outcome)
                primary.update(test=other_method, label=other_label)
                self.assertEqual(calc.lab_checks(design, outcome)[0]["status"], "unavailable")
                with self.assertRaisesRegex(ValueError, "no compatible independent"):
                    calc.lab_sensitivity(design, outcome, calc.lab_methods(design)[0])

    def test_missing_legacy_replication_blocks_fail_closed(self):
        design = locked("two_group", strategy="replication")
        rows = [measured(arm["name"], i, 40 + (i % 7) + group, block=str(i % 3))
                for group, arm in enumerate(design["arms"]) for i in range(12)]
        outcome = analyse(design, rows)["outcomes"][0]
        for absent in ("", None):
            with self.subTest(absent=absent):
                historic = deepcopy(outcome)
                historic["plot_points"][0]["block"] = absent
                self.assertEqual(calc.lab_checks(design, historic)[0]["status"], "unavailable")
                with self.assertRaisesRegex(ValueError, "every replication block"):
                    calc.lab_sensitivity(design, historic, calc.HC3)

    def test_adjusted_model_uses_released_browser_diagnostic_and_protected_package_is_insufficient(self):
        for scenario in ("balanced-logistic", "protected-outcome"):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as tmp:
                store = Store(tmp)
                ctx = ToolContext(store, eval_audit._clinical(store, scenario))
                check, alt = audit.tool_definitions()
                value = check.handler(ctx, {}).value
                evidence = {"r1":{"id":"r1","tool":check.name,"value":value}}
                ctx = ToolContext(store, ctx.project, evidence=evidence)
                if scenario == "protected-outcome":
                    self.assertEqual(value["allowed_methods"], [])
                    self.assertIsNone(value["primary"]["effect"])
                    self.assertIsNone(value["primary"]["p"])
                    self.assertEqual(audit._report(list(evidence.values()))[0], "insufficient")
                    with self.assertRaises(ValueError):
                        alt.handler(ctx, {"method":calc.LOGISTIC})
                else:
                    self.assertEqual(value["allowed_methods"], [calc.LOGISTIC])
                    result = alt.handler(ctx, {"method":calc.LOGISTIC}).value
                    self.assertEqual(result["effect"], value["primary"]["effect"])
                    self.assertIsNone(result["p"])
                    self.assertIn(result["status"], ("changes","agrees"))

    def test_exact_and_asymptotic_checks_and_grouped_hazard_boundaries(self):
        table = [[24, 40], [36, 30]]
        result = {"comparison":{"table":table, "risk_ratio":{"estimate":1.},
                                "test":{"method":"Fisher’s exact test","p":.1}}}
        self.assertEqual(calc.clinical_methods(result), [calc.SCORE])
        estimate, p, _ = calc.clinical_sensitivity(result, calc.SCORE)
        self.assertAlmostEqual(estimate, (24/64)/(36/66))
        self.assertAlmostEqual(calc.clinical_sensitivity(result, calc.SCORE, "odds_ratio")[0], (24*30)/(36*40))
        self.assertAlmostEqual(p, stats.chi2_contingency(table, correction=False).pvalue)
        result["comparison"]["test"]["method"] = "Pearson chi-square test"
        self.assertAlmostEqual(calc.clinical_sensitivity(result, calc.EXACT)[1], stats.fisher_exact(table).pvalue)
        def curve(counts):
            return {"points":[{"day":index, "at_risk":n, "events":events} for index, (n, events) in enumerate(counts)]}
        groups = {"exposed":curve([(100,40),(60,6)]), "comparison":curve([(100,10),(90,45)])}
        self.assertEqual(calc._hazard_check({"groups":groups})["status"], "flagged")
        groups["comparison"]["protected"] = True
        self.assertEqual(calc._hazard_check({"groups":groups})["status"], "unavailable")
        result["comparison"]["table"] = [["<5", 40], [36,30]]
        self.assertEqual(calc.clinical_methods(result), [])

    def test_clinical_estimand_distinguishes_primary_measures_and_unknowns(self):
        for wording, sampling, expected, measure in (
                ("Adjusted logistic regression.", "cohort", "adjusted", "odds_ratio"),
                ("Unadjusted risk ratio between groups.", "cohort", "marginal", "risk_ratio"),
                ("Estimate the odds ratio without adjustment.", "cohort", "marginal", "odds_ratio"),
                ("Adjusted risk ratio using log-binomial regression.", "cohort", "other", None),
                ("Adjusted risk ratio.", "cohort", "other", None),
                ("Estimate the relative risk.", "outcome_selected", "other", None),
                ("Compare median pain scores between groups.", "cohort", "other", None),
                ("Adjusted conditional logistic regression for matched pairs.", "outcome_selected", "other", None),
                ("Adjusted and unadjusted odds ratios.", "cohort", "other", None)):
            with self.subTest(wording=wording):
                plan = {"protocol":{"primary_analysis":wording}, "analysis_plan":{"sampling":sampling}}
                self.assertEqual(analysis_target.clinical_estimand(plan), expected)
                if measure:
                    self.assertEqual(analysis_target.clinical_ratio(plan), measure)

    def test_browser_sandwich_agreement_matches_independent_reference_at_threshold(self):
        # Same complete cases and exposure coefficient, but the Wald decision
        # changes with empirical rather than inverse-information covariance.
        cells = [(True, 0, 15, 2), (True, 1, 30, 5), (False, 0, 30, 4), (False, 1, 15, 8)]
        rows, design, outcome = [], [], []
        for exposed, severity, total, events in cells:
            for i in range(total):
                event = int(i < events)
                rows.append({"group":"exposed" if exposed else "comparison", "severity":severity, "outcome_event":event})
                design.append([1, int(exposed), severity])
                outcome.append(event)
        model = clinical_analysis._adjusted(rows, [{"key":"severity","label":"Severity","type":"binary"}], {"adjust":True})
        robust = Logit(outcome, design).fit(disp=False, cov_type="HC0")
        self.assertLess(model["p"], .05)
        self.assertGreater(robust.pvalues[1], .05)
        self.assertFalse(next(item["passed"] for item in model["checks"] if item["name"] == audit.ROBUST_LOGISTIC_CHECK))
