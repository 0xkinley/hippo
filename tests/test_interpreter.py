import base64
from copy import deepcopy
import json
import tempfile
import unittest
from unittest.mock import patch

from evolab import clinical_power, clinical_rates, clinical_workflow, design_workflow, experiment_design, lab_workflow, lifecycle
from evolab.agents import analysis_target, evo, extraction, interpreter, runtime
from evolab.agents.contracts import ToolContext
from evolab.storage import Store, utc_now, write_json
from scripts import eval_design_review, eval_extraction, eval_interpreter as benchmark
from tests import lab_demo
from tests.clinical_fixtures import reference


class InterpretationTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(self.enterContext(tempfile.TemporaryDirectory()))
        self.cases = json.loads(benchmark.CASES.read_text())

    def test_invalid_topic_and_receipt_shape_have_separate_locations(self):
        report = {"findings":[{"topic":"effect","text":"Estimate.","receipts":[]},
                              {"topic":"unrecognised","text":"Statement.","receipts":["r1"]}]}
        with self.assertRaises(ValueError) as rejected:
            interpreter.validate_output(report,{})
        self.assertIn("finding 1.receipts", str(rejected.exception))
        self.assertIn("finding 2.topic", str(rejected.exception))

    def test_replayed_claims_and_attempted_overclaims(self):
        results = benchmark.run_cases()
        self.assertTrue(all(r["passed"] for r in results), [(r["case"], r["run"]["reason"]) for r in results])
        clinical = results[1]["run"]
        receipts = {r["id"]:r for r in clinical["receipts"]}
        for replacement in ("Admission lactate caused the transfers.", "There was no effect.", "The effect was larger in older adults."):
            report = deepcopy(clinical["output"])
            report["findings"][0]["text"] = replacement
            with self.assertRaises(ValueError):
                interpreter.validate_output(report, receipts)
            child = {"tool":"call_subagent","value":{"name":"interpreter","output":clinical["output"]}}
            summary = {"headline":analysis_target.HEADLINE, "next_action":analysis_target.NEXT_ACTION,
                       "findings":[{"agent":"interpreter", "text":replacement, "receipts":["r1"]}], "conflicts":[]}
            with self.assertRaises(ValueError):
                analysis_target.validate_summary(summary, {"r1":child})
            summary["findings"][0]["text"] = clinical["output"]["findings"][0]["text"]
            analysis_target.validate_summary(summary, {"r1":child})
            for field in ("headline", "next_action"):
                with self.assertRaises(ValueError):
                    analysis_target.validate_summary({**summary, field:replacement}, {"r1":child})

    def test_all_published_directions_require_receipts(self):
        first = benchmark.Replay("cardio-interaction").report
        sentences = {f["topic"]:f["text"] for f in first["findings"]}
        receipts = {"r1":{"tool":"read_result_context","value":{"sentences":sentences}},
                    "r2":{"tool":"compare_result_literature","value":{"matches":[{"statement":"Direction agrees."},
                                                                                 {"statement":"Direction differs."}]}}}
        first["findings"][-1]["text"] = "Direction agrees."
        with self.assertRaises(ValueError):
            interpreter.validate_output(first, receipts)
        first["findings"].append({**first["findings"][-1], "text":"Direction differs."})
        interpreter.validate_output(first, receipts)

    def test_cohort_odds_ratio_interprets_the_planned_measure(self):
        case = {**self.cases[1], "primary":"Unadjusted odds ratio between groups."}
        project = benchmark.seed(self.store,case)
        _, value = interpreter.result_evidence(ToolContext(self.store,project),{})
        self.assertIn("unadjusted odds ratio",value["sentences"]["effect"])
        self.assertNotIn("risk ratio",value["sentences"]["effect"])

    def test_current_verified_lab_paper_and_disputed_source(self):
        source, fixture = (rows[0] for rows in eval_extraction.corpus())
        _, children, _, project = eval_extraction.run_visit(self.store, source, send=eval_extraction.Replay(fixture), budget=.6)
        design = experiment_design._annotate(eval_design_review.lab_design())
        outcome = design["primary_outcome"]
        version = {"version":1, "parent":None, "locked_at":utc_now(), "reason":"", "design":design}
        version["fingerprint"] = experiment_design._hash(version)
        project["experiment_design"] = {**experiment_design._initial(),"versions":[version]}
        write_json(lifecycle.project_dir(self.store,project["id"]) / "project.json",project)
        rows = [[f"SAFE-{arm}-{idx}", g["name"], "Day 10", 70 - arm * 6 + offset, "%", "synthetic"]
                for arm,g in enumerate(design["arms"]) for idx,offset in enumerate((1,3,-1,-3,2,-2))]
        blob = lab_demo._csv(["animal_id","group","time_point",outcome,"unit","data_kind"],rows)
        upload = {"fingerprint":version["fingerprint"], "data_kind":"synthetic", "files":[
            {"kind":"continuous", "filename":"practice.csv", "data":base64.b64encode(blob).decode()}]}
        preview = lab_workflow.inspect(self.store,project,upload)
        data = lab_workflow.confirm(self.store,project,{**upload, "digest":preview["digest"],
                    "acknowledged":[i["id"] for i in preview["issues"] if i["severity"] == "warning"]})
        project = lifecycle.load(self.store,project["id"])
        saved = lab_workflow.run(self.store,project,{"dataset_id":data["id"],"fingerprint":version["fingerprint"]})
        ctx = ToolContext(self.store,lifecycle.load(self.store,project["id"]))
        paper = {"pmid":source["pmid"],"digest":"public-table-revision", "status":"checked", "by":"checked by researcher",
                 "producer":"EvoLab researcher edit","strain":design["strain"], "sex":design["sex"]}
        with patch.object(extraction.know_job, "included_sources", return_value=[paper]), patch.object(
                design_workflow, "current_evidence", return_value=(None,[paper])):
            matched, = interpreter._lab_comparisons(ctx,saved["id"])
            self.assertEqual(matched["pmid"],source["pmid"])
            self.assertEqual(len(matched["sources"]),2)
            self.assertTrue(all(ref["quote"] and ref["location"] for ref in matched["sources"]))
            self.assertIn("same direction",matched["statement"])
            with patch.dict(paper, {"strain":"different strain"}):
                self.assertEqual(interpreter._lab_comparisons(ctx,saved["id"]),[])
            verifier = deepcopy(children[1])
            verifier["output"]["measurements"][0]["fields"]["control_mean"]["value"] = "123"
            write_json(runtime.run_path(self.store, project["id"], verifier["id"]),verifier)
            self.assertEqual(interpreter._lab_comparisons(ctx,saved["id"]),[])

    def test_clinical_comparison_must_remain_current_and_result_stays_pinned(self):
        project = benchmark.seed(self.store, self.cases[1])
        first = project["clinical_runs"][0]["id"]
        paper = {"pmid":"12345678","title":"Fixture transfer study","digest":"a"*64,"passages":["Transfer occurred in 11 of 64 patients."]}
        with patch.object(clinical_power,"sources",return_value=[paper]):
            state = clinical_rates.state(self.store,project)
            rate, = state["rates"]
            match = {"fingerprint":state["fingerprint"],"rate_id":rate["id"],"group":"exposed","checked":True,
                     "population":"Adult inpatients","outcome":"Transfer to intensive care","window":"Within seven days"}
            clinical_rates.save_match(self.store,project["id"],match)
            project = lifecycle.load(self.store,project["id"])
            state = clinical_workflow.state(self.store,project)
            package,_ = reference(state["locked"],state["salt"],n=40,events=(13,9))
            saved = clinical_workflow.save_result(self.store,project,{"package":package,"attested":False},min_cell=5,account="demo")
            project = lifecycle.load(self.store,project["id"])
            ctx = ToolContext(self.store,project)
            matched, = interpreter._clinical_comparisons(ctx,saved["id"])
            self.assertEqual((matched["pmid"],matched["passage"]),(paper["pmid"],paper["passages"][0]))
            self.assertIn("32.5%",matched["statement"])
            self.assertEqual(interpreter._clinical_comparisons(ctx,first),[])
            run = runtime.initialise_run(evo.EVO,"Check my saved analysis.",{},store=self.store,project=project["id"],user="fixture",
                                         launch={"analysis_id":first})
            self.assertEqual(analysis_target.selected_id(ToolContext(self.store,project,run_id=run["id"])),first)
            self.assertEqual(analysis_target.choose(project),saved["id"])
            self.assertEqual(analysis_target.choose(project,first),first)
            clinical_rates.save_match(self.store,project["id"],{**match,"group":"comparison"})
            ctx = ToolContext(self.store,lifecycle.load(self.store,project["id"]))
            self.assertEqual(interpreter._clinical_comparisons(ctx,saved["id"]),[])
            foreign = lifecycle.create(self.store,"A different study?")
            with self.assertRaises(ValueError):
                evo._selection(self.store,foreign,{"trigger":"data_qa","page":"analyse","analysis_id":first})
            with self.assertRaises(ValueError):
                evo._selection(self.store,project,{"trigger":"manual","page":"design","analysis_id":first})
            checks = evo._automatic_reviews(project,{"trigger":"analysis_saved"},limited=True)
            self.assertEqual([name for name,_ in checks],["analysis_auditor"])
