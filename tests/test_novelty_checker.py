"""Evidence and disclosure contracts for the 7.2 novelty checker."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from evolab import experiment_design, study_types
from evolab.agents import novelty
from evolab.agents.contracts import ToolContext
from scripts.eval_novelty import run_cases


class NoveltyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.results = run_cases()
        cls.cardio = cls.results[0]["run"]
        cls.sources = {r["id"]: r for r in cls.cardio["receipts"]}

    def test_published_priors_and_changed_questions(self):
        self.assertTrue(all(r["passed"] for r in self.results), [(r["case"], r["metrics"]) for r in self.results])
        controls = self.results[1::2]
        self.assertEqual({r["metrics"]["citation"] for r in controls}, {
            "PMID 39989369", "PMID 30955357", "PMID 34784347", "PMID 42047187", "PMID 38441893",
        })
        for control, variant in zip(controls, self.results[2::2]):
            prior, changed = control["run"], variant["run"]
            self.assertEqual(prior["output"]["verdict"], "already_tested")
            self.assertEqual(changed["output"]["verdict"], "novel")
            self.assertEqual(len(prior["output"]["variations"]), 2)
            self.assertEqual(len(changed["output"]["closest_studies"][0]["differences"]), 1)
            targeted = next(r for r in changed["receipts"] if r["id"] == "r2")
            broader = next(r for r in changed["receipts"] if r["id"] == "r5")
            self.assertEqual(targeted["value"]["papers"], [])
            self.assertEqual("PMID " + broader["value"]["papers"][0]["pmid"], control["metrics"]["citation"])
            self.assertNotEqual(next(r for r in prior["receipts"] if r["tool"] == "pubmed_search")["arguments"]["query"],
                                next(r for r in changed["receipts"] if r["tool"] == "pubmed_search")["arguments"]["query"])

    def test_daniel_replication_for_real_locked_demo(self):
        self.assertEqual(self.cardio["output"]["verdict"], "replication")
        self.assertEqual(self.sources["r1"]["value"]["status"], "locked")
        study = self.sources["r7"]["value"]
        self.assertEqual(study["citation"], "PMID 42977987")
        rows = {v["field"]: v for v in study["fields"]}
        self.assertEqual(set(rows), set(novelty.FIELDS))
        for key, reported in {"age":"12 weeks", "sex":"Male", "strain":"C57BL/6 N", "coexposure":"CSS",
                              "timing":"day 27", "exposure":"DOX", "outcome":"ejection fraction"}.items():
            self.assertEqual(rows[key]["reported"], reported)
            self.assertIn(reported, rows[key]["quote"])
            self.assertTrue(rows[key]["location"].startswith("Materials and methods / "))
        self.assertEqual(rows["timing"]["planned"], "Week 4")
        self.assertEqual(rows["n"]["match"], "unknown")

    def test_unrelated_or_misattributed_methods_cannot_support_comparison(self):
        ctx = ToolContext(None, {}, evidence=self.sources)
        args = deepcopy(self.sources["r7"]["arguments"])
        for corrupt in ({"quote": "unrelated text"}, {"location":"Results"}, {"value":"female"}):
            with self.subTest(corrupt=corrupt), self.assertRaises(ValueError):
                one = deepcopy(args)
                one["observations"][2].update(corrupt)
                novelty.compare_methods(ctx, one)
        # A substring of the true dose is not itself a quote from the Methods.
        one = deepcopy(args)
        dose = next(row for row in one["observations"] if row["field"] == "dose")
        dose.update(value="4 mg/kg", quote="4 mg/kg")
        with self.assertRaises(ValueError):
            novelty.compare_methods(ctx, one)
        evidence = deepcopy(self.sources)
        evidence["r6"]["value"]["sections"][0]["location"] = "Results / Comparison of methods"
        with self.assertRaises(ValueError):
            novelty.compare_methods(ToolContext(None, {}, evidence=evidence), args)
        evidence["r9"] = deepcopy(evidence["r6"])
        evidence["r9"]["value"]["source"] = "PMC1111"
        with self.assertRaises(ValueError):
            novelty.compare_methods(ToolContext(None, {}, evidence=evidence), {**args, "methods":["r6","r9"]})

    def test_final_must_disclose_match_and_differences(self):
        for fields in ({"verdict":"novel"}, {"closest_studies":[]},
                       {"closest_studies":[{"citation":"PMID 123", "differences":[], "receipts":["r7"]}]}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                novelty.validate_final({**self.cardio["output"], **fields}, self.sources)
        omitted = deepcopy(self.cardio["output"])
        omitted["closest_studies"][0]["differences"].remove("timing")
        with self.assertRaises(ValueError):
            novelty.validate_final(omitted, self.sources)
        evidence = deepcopy(self.sources)
        evidence["r3"]["arguments"]["include_preprints"] = False
        with self.assertRaises(ValueError):
            novelty.validate_final(self.cardio["output"], evidence)
        evidence = deepcopy(self.sources)
        evidence["r4"]["arguments"]["query"] = "unrelated"
        with self.assertRaises(ValueError):
            novelty.validate_final(self.cardio["output"], evidence)

    def test_variations_are_concrete_distinct_and_actually_searched(self):
        report = self.cardio["output"]
        changes = report["variations"]
        for change in (
            [],
            changes[:1],
            [changes[0], changes[0]],
            [{**changes[0], "value":"weeks later"}, changes[1]],
            [{**changes[0], "receipts":["r2"]}, changes[1]],
            [{**changes[0], "search_result":"records_to_review"}, changes[1]],
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                novelty.validate_final({**report, "variations":change}, self.sources)

    def test_sample_size_or_missing_methods_alone_cannot_establish_novelty(self):
        run = self.results[2]["run"]
        sources = {r["id"]: deepcopy(r) for r in run["receipts"]}
        study = next(r for r in sources.values() if r["tool"] == "compare_novelty_methods")
        for row in study["value"]["fields"]:
            if row["match"] == "mismatch":
                row.update(match="unknown", reported="", quote="", location="")
            if row["field"] == "n":
                row.update(match="mismatch", planned="10", reported="20")
        report = deepcopy(run["output"])
        report["closest_studies"][0]["differences"] = ["n"]
        with self.assertRaisesRegex(ValueError, "sample size"):
            novelty.validate_final(report, sources)

    def test_unreviewed_trial_or_leading_preprint_blocks_novelty(self):
        run = self.results[2]["run"]
        for tool, value in (
            ("trials_search", {"trials":[{"nct_id":"NCT12345678"}]}),
            ("europepmc_search", {"papers":[{"source":"PPR", "reference":"PPR123", "title":"A related preprint"}]}),
        ):
            evidence = {r["id"]: deepcopy(r) for r in run["receipts"]}
            receipt = next(r for r in evidence.values() if r["tool"] == tool)
            receipt["value"] = value
            with self.subTest(tool=tool), self.assertRaises(ValueError):
                novelty.validate_final(run["output"], evidence)

    def test_selected_gap_resolved_server_side_or_rejected_if_stale(self):
        import tempfile
        from evolab import lifecycle
        from evolab.storage import Store

        plan = "a" * 64
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            project = lifecycle.create(store, "Does rehabilitation improve exercise capacity?")
            project["experiment_design"] = {**experiment_design._initial(), "draft":{
                "plan_id":"b" * 64, "primary_outcome":"An old outcome", "arms":[]}}
            ctx = ToolContext(store, project, run_id="1" * 16)
            comparison = {"species":"mouse", "cell_system":"", "intervention":"Walking",
                          "comparator":"Rest", "time_point":"Week 4","cells":[{"count":0,"review":{
                              "plan_id":plan,"related_pmids":["11"]}}]}
            matrix = {"rows":[comparison], "columns":["Exercise capacity"]}
            rows = [{"pmid":"11","status":"checked","by":"checked by researcher","producer":"EvoLab researcher edit"}]
            def load_run(store, project_id, identifier):
                return {"parent_run":"2" * 16} if identifier == ctx.run_id else {"launch":{"gap_id":plan}}
            with patch.object(novelty.runtime, "load_run", side_effect=load_run), \
                 patch.object(novelty.design_workflow, "current_evidence", return_value=(store.root, rows)), \
                 patch.object(novelty.design_workflow, "design_context", return_value=matrix):
                selected = novelty.design_context(ctx, {})
                self.assertEqual(selected["status"], "gap")
                self.assertEqual(selected["fields"]["outcome"], "Exercise capacity")
                self.assertEqual(selected["fields"]["exposure"], "Walking")
                self.assertNotIn(plan, str(selected))
                project["experiment_design"]["draft"]["plan_id"] = plan
                self.assertEqual(novelty.design_context(ctx, {})["status"], "draft")
                comparison["cells"][0]["gap_resolved"] = True
                with self.assertRaises(ValueError):
                    novelty.design_context(ctx, {})
                comparison["cells"].clear()
                with self.assertRaises(ValueError):
                    novelty.design_context(ctx, {})

    def test_parallel_design_uses_reference_arm_and_projects_only_fields(self):
        arms = [experiment_design._arm("Usual care", "Usual care"), experiment_design._arm("Rehabilitation", "Exercise")]
        project = {"question":"Does exercise change cardiac function?", "study_type":study_types.DEFAULT,
                   "lab_rows":[["PRIVATE-LAB-CANARY"]], "experiment_design":{**experiment_design._initial(), "draft":{
                       "primary_outcome":"Cardiac function", "arms":arms, "time_points":["Month 3"],
                       "private_notes":"PRIVATE-DRAFT-CANARY"}}}
        summary = novelty.design_context(ToolContext(None,project), {})
        self.assertEqual(summary["fields"]["exposure"], "Exercise")
        self.assertEqual(summary["fields"]["comparator"], "Usual care")
        self.assertNotIn("PRIVATE", str(summary))
        clinical = {"question":"Does rehabilitation improve walking?", "study_type":study_types.CLINICAL,
                    "clinical_design":{"revision":1, "versions":[], "draft":{"protocol":{
                        "exposure":"Rehabilitation", "inclusion":"Adults attending clinic", "outcome":"Walking speed",
                        "ethics_approval":"PRIVATE-ETHICS-CANARY"}}}, "patient_rows":[["PRIVATE-PATIENT-CANARY"]]}
        summary = novelty.design_context(ToolContext(None, clinical), {})
        self.assertEqual(summary["fields"]["population"], "Adults attending clinic")
        self.assertNotIn("PRIVATE", str(summary))
