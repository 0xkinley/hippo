from copy import deepcopy
import json
import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from evolab import experiment_design, lifecycle
from evolab.agents import design_review as review, extraction, runtime, verified_power
from evolab.agents.contracts import ToolContext
from evolab.storage import Store, write_json
from scripts import eval_design_review as benchmark, eval_extraction as measurements
from tests import lab_demo


class DesignReviews(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(temp.name)
        env = patch.dict(os.environ, benchmark.REPLAY_ENV, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def test_both_specialists_find_planted_issues_without_invented_highs(self):
        results = benchmark.run_cases()
        self.assertEqual(len(results), 10)
        for agent in (review.STATISTICIAN, review.ADVOCATE):
            rows = [r for r in results if r["run"]["name"] == agent.name]
            self.assertEqual(len(rows), 5)
            self.assertGreaterEqual(sum(r["passed"] for r in rows), 4, [(r["case"], r["run"]["reason"]) for r in rows])
            for row in rows:
                self.assertFalse(row["metrics"]["false_high"])
                self.assertEqual(row["run"]["status"], "done")
                self.assertEqual(set(agent.tools), {r["tool"] for r in row["run"]["receipts"]})
        self.assertEqual(review.ADVOCATE.model_tier, "strong")
        with patch.dict(os.environ, {"CI":"1"}), self.assertRaisesRegex(ValueError, "CI"):
            benchmark.run_cases(live=True)
        for budget in (-.1, 2.5, float("nan")):
            with self.assertRaisesRegex(ValueError, "budget"):
                benchmark.run_cases(budget=budget)

    def test_corrected_designs_and_temporal_safeguards_do_not_raise_false_highs(self):
        edits = [
            ("lab", {"blinding":"Dosing staff are unblinded. Outcome assessors are blinded."}),
            ("lab", {"layout":"repeated", "time_points":["Baseline", "Day 10"], "question":"Is change from baseline different across groups?"}),
            ("lab", {"time_points":["Baseline", "Day 10"], "randomisation":"Animals are randomized within each cage."}),
            ("clinical", {"exposure":"Exposure requires completing at least seven days of treatment after admission.",
                          "primary_analysis":"Prespecified landmark after the exposure window."}),
            ("clinical", {"inclusion":"Only adults with an admission diagnosis of asthma."}),
            ("clinical", {"exposure":"Received treatment for at least seven days before admission."}),
            ("clinical", {"exposure":"Treated within seven days prior to admission."}),
        ]
        for kind, change in edits:
            with self.subTest(change=change):
                project = benchmark.seed(self.store, {"kind":kind, "edits":change})
                checks = review.inspect_design(ToolContext(self.store, project), {})["checks"]
                self.assertFalse(any(i["severity"] == "high" for i in checks), checks)
        project = benchmark.seed(self.store, {"kind":"clinical", "edits":{"inclusion":"Only admissions with a critical care transfer and matched controls.",
                                                                         "primary_analysis":"Estimate the odds ratio."}})
        project["clinical_design"]["draft"]["analysis_plan"]["sampling"] = "outcome_selected"
        self.assertFalse(review.inspect_design(ToolContext(self.store, project), {})["checks"])

    def test_statistician_keeps_a_corroborated_temporal_finding_when_the_model_drops_a_bound(self):
        cases, fixtures = benchmark.corpus()
        case = next(case for case in cases if case["case"] == "immortal-time")
        project = benchmark.seed(self.store, case)
        output = benchmark.replay_output(review.STATISTICIAN, fixtures[case["case"]])
        issue = output["issues"][0]
        # The saved protocol gives a lower bound. The model invented an exact interval.
        issue["observation"] = "Exposure classification always occurs exactly seven days after admission."
        run = benchmark.run(self.store, project, review.STATISTICIAN, benchmark.Replay(review.STATISTICIAN, output))
        self.assertEqual(run["status"], "done", run["reason"])
        receipt = next(r for r in run["receipts"] if r["tool"] == "inspect_study_design")
        check = next(c for c in receipt["value"]["checks"] if c["code"] == "immortal_time")
        grounded = run["output"]["issues"][0]
        self.assertEqual(grounded, {**issue, "observation": check["observation"]})
        self.assertNotIn("seven", grounded["observation"])
        # The fallback needs the corroborated code, severity, field, source quote and receipt.
        refs = {r["id"]: r for r in run["receipts"]}
        erroneous = {**output, "issues": [{**issue, "field": "outcome"}]}
        canonical = review.STATISTICIAN.canonical_output(deepcopy(erroneous), refs)
        self.assertEqual(canonical, erroneous)
        with self.assertRaisesRegex(ValueError, "design check requires"):
            review.STATISTICIAN.validate_output(canonical, refs)

    def test_unpaired_method_and_planned_cages_are_reported_in_the_correct_units(self):
        project = benchmark.seed(self.store, {"kind":"lab", "edits":{}})
        design = project["experiment_design"]["draft"]
        design.update(layout="repeated", time_points=["Baseline", "Day 10"], experimental_unit="Cage", n_per_group=92,
                      analysis_plan=[{"role":"primary", "test":"Unpaired t-test"}])
        result = review.inspect_design(ToolContext(self.store, project), {})
        self.assertIn("repeated_measures", {i["code"] for i in result["checks"]})
        self.assertEqual(result["fields"]["planned_experimental_units"], "184")
        self.assertNotIn("animal_total", result["fields"])

    def test_false_high_unranked_duplicate_or_ungrounded_issues_are_rejected(self):
        cases, fixture = benchmark.corpus()
        project = benchmark.seed(self.store, cases[0])
        receipt = {"id":"r1", "tool":"inspect_study_design", "value":review.inspect_design(ToolContext(self.store, project), {})}
        output = benchmark.replay_output(review.ADVOCATE, fixture[cases[0]["case"]])
        validate = lambda value: review.ADVOCATE.validate_output(value, {"r1":receipt})
        validate(output)
        for changes in ({"quote":"bogus"}, {"field":"raw_measurements"}, {"code":"alternative_explanation"},
                        {"severity":"low"}, {"receipts":["r9"]}, {"observation":"Costs 539 dollars."}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                validate({**output, "issues":[{**output["issues"][0], **changes}]})
        with self.assertRaisesRegex(ValueError, "distinct"):
            validate({**output, "issues":output["issues"] * 2})
        with self.assertRaisesRegex(ValueError, "Rank"):
            validate({**output, "issues":[{**output["issues"][0], "severity":"low", "code":"null_interpretation"}, *output["issues"]]})
        with self.assertRaisesRegex(ValueError, "Include"):
            validate({**output, "issues":[]})

    def test_prominent_184_and_only_planning_fields_in_gateway_requests(self):
        project, version = lab_demo.prepare(self.store, n=46)
        # Canary classifications must never be used to populate the read-only design receipt.
        project["lab_rows"] = ["LAB_ROW_PRIVATE_7FC"]
        project["patient_rows"] = ["PATIENT_ROW_PRIVATE_5ED"]
        write_json(lifecycle.project_dir(self.store, project["id"]) / "project.json", project)
        issue = {"code":"animal_numbers", "severity":"moderate", "field":"animal_total", "quote":"184",
                 "observation":"The planned animal total warrants review.", "fix":"Compare powered reduction options before enrolment.",
                 "receipts":["r1"]}
        output = benchmark.report(review.STATISTICIAN, issue, headline="Review the planned total of 184 mice.")
        replay = benchmark.Replay(review.STATISTICIAN, output)
        run = benchmark.run(self.store, project, review.STATISTICIAN, replay)
        self.assertEqual(run["status"], "done", run["reason"])
        value = json.dumps([replay.requests, run])
        self.assertNotIn("LAB_ROW_PRIVATE_7FC", value)
        self.assertNotIn("PATIENT_ROW_PRIVATE_5ED", value)
        records = {r["id"]: r for r in run["receipts"]}
        with self.assertRaisesRegex(ValueError, "headline"):
            review.STATISTICIAN.validate_output({**output, "headline":"Review animal use."}, records)
        self.assertEqual(version["design"]["n_per_group"], 46)

    def test_verified_contrast_powers_every_scenario_and_disputes_remove_the_calculation(self):
        source, fixture = (items[0] for items in measurements.corpus())
        _, children, state, project = measurements.run_visit(self.store, source, send=measurements.Replay(fixture), budget=.6)
        self.assertEqual(len(state["verified"]), 1)
        design = experiment_design._annotate({**benchmark.lab_design(), "n_per_group":92})
        design["power"] = {"inputs":{"means":[0,10000], "sds":[1,1]}, "target_power":.8}
        project["experiment_design"] = {**experiment_design._initial(), "draft":design}
        write_json(lifecycle.project_dir(self.store, project["id"]) / "project.json", project)
        ctx = ToolContext(self.store, project)
        paper = {"pmid":source["pmid"], "digest":"public-table-revision"}
        with patch.object(extraction.know_job, "included_sources", return_value=[paper]):
            report = verified_power.calculate(ctx, {})
            self.assertEqual(report["status"], "calculated")
            self.assertEqual([r["effect_percent"] for r in report["sensitivity"]], [50,75,100])
            self.assertEqual([r["n_per_group"] for r in report["sensitivity"]], [16,8,5])
            self.assertEqual([r["enrolled_total"] for r in report["sensitivity"]], [32,16,10])
            self.assertEqual(report["reductions"][0]["enrolled_total"], 32)
            self.assertEqual({c["verifier_run"] for c in report["sources"]}, {children[1]["id"]})
            self.assertAlmostEqual(float(report["sources"][1]["individual_sd"]), 3 * 10 ** .5, places=5)
            issue = {"severity":"moderate", "code":"animal_numbers", "field":"animal_total", "quote":"184",
                     "observation":"Review the planned total.", "fix":"Consider the verified sensitivity results.", "receipts":["r1"]}
            answer = {**benchmark.report(review.STATISTICIAN, issue, headline="Review the planned total of 184 mice."),
                      "power_status":report["status"], "sensitivity":report["sensitivity"], "reductions":report["reductions"]}
            replay = benchmark.Replay(review.STATISTICIAN, answer)
            result = benchmark.run(self.store, project, review.STATISTICIAN, replay)
            self.assertEqual(result["status"], "done", result["steps"])
            receipts = {r["id"]:r for r in result["receipts"]}
            with self.assertRaisesRegex(ValueError,"sensitivity"):
                review.STATISTICIAN.validate_output({**answer, "sensitivity":[]}, receipts)
            with self.assertRaisesRegex(ValueError,"reduction"):
                review.STATISTICIAN.validate_output({**answer, "reductions":[]}, receipts)
            second = deepcopy(children[1])
            second["output"]["measurements"][0]["fields"]["control_mean"]["value"] = "123"
            write_json(runtime.run_path(self.store, project["id"], second["id"]), second)
            self.assertTrue(extraction.review(self.store, project)["cards"])
            invalid = verified_power.calculate(ctx, {})
            self.assertEqual((invalid["sensitivity"], invalid["reductions"]), ([], []))

    def test_unmatched_evidence_and_cluster_assignment_never_power_independent_animals(self):
        source, fixture = (items[0] for items in measurements.corpus())
        _, _, state, project = measurements.run_visit(self.store, source, send=measurements.Replay(fixture), budget=.6)
        initial = benchmark.lab_design()
        alternate_arm = {**initial["arms"][1], "coexposure":"environmental stress"}
        scenarios = [{"arms":[initial["arms"][0], alternate_arm]}, {"time_points":["Day 20"]}, {"species":"rat"},
                     {"randomisation":"Entire cages are allocated together."}, {"experimental_unit":"Cage"},
                     {"primary_outcome":"Fractional shortening"}, {"layout":"repeated", "time_points":["Baseline","Day 10"]}]
        with patch.object(extraction, "review", return_value=state):
            for change in scenarios:
                with self.subTest(change=change):
                    project["experiment_design"] = {**experiment_design._initial(), "draft":{**initial, **change}}
                    result = verified_power.calculate(ToolContext(self.store, project), {})
                    self.assertEqual((result["status"], result["reductions"]), ("insufficient", []))

    def test_conditional_reduction_strategies_return_new_counts_under_stated_assumptions(self):
        source, fixture = (items[0] for items in measurements.corpus())
        _, _, state, project = measurements.run_visit(self.store, source, send=measurements.Replay(fixture), budget=.6)
        final = state["verified"][0]
        baseline = deepcopy(final)
        baseline["fields"].update(treated_timepoint=0, control_timepoint=0, treated_mean=71, dose=0)
        design = {**benchmark.lab_design(), "n_per_group":92, "power":{"inputs":{"correlation":.8}},
                  "time_points":["Baseline", "Day 10"], "strategy":"replication",
                  "question":"Could a pilot estimate variability in group responses?"}
        project["experiment_design"] = {**experiment_design._initial(), "draft":design}
        with patch.object(extraction, "review", return_value={"verified":[baseline,final]}):
            result = verified_power.calculate(ToolContext(self.store, project), {})
            options = {r["strategy"]:r for r in result["reductions"]}
            for strategy in ("Within-animal baseline contrast", "Prespecified blocked allocation", "Variance-estimation pilot"):
                self.assertIn(strategy, options)
                self.assertLess(options[strategy]["n_per_group"], 92)
                self.assertEqual(options[strategy]["enrolled_total"], 2*options[strategy]["n_per_group"])
            design["layout"] = "repeated"
            self.assertTrue(verified_power.calculate(ToolContext(self.store, project), {})["sensitivity"])
            design["power"] = None
            self.assertEqual(verified_power.calculate(ToolContext(self.store, project), {})["status"], "insufficient")
