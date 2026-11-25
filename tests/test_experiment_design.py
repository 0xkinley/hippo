import copy
import json
import tempfile
import unittest
from unittest.mock import patch

from evolab import design_workflow, evidence, full_text_evidence
from evolab import experiment_design as design, lifecycle, opportunity_plan
from evolab.storage import Store, read_json, write_json


class ExperimentDesignTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(self.temp.name)
        project = lifecycle.create(self.store, "How do two exposures affect recall?")
        self.pid = project["id"]
        self.folder = lifecycle.project_dir(self.store, self.pid)
        lifecycle.update_stage(self.store, self.pid, "know", {"status":"done", "summary":"Reviewed evidence ready."})
        self.rows = [{"pmid": "101", "status": "checked", "by": "checked by researcher", "producer": "EvoLab researcher edit",
                      "species": "mouse", "strain": "", "sex": "", "age": "", "findings": [], "title": "Mouse recall study"}]
        self.matrix = {"columns": ["Recall"], "rows": [{"species": "mouse", "intervention": "Noise + Light",
            "comparator": "Light", "time_point": "Follow-up", "cells": [{"count": 0, "review": {
                "priority": "check", "reason": "The wording differs in the related paper.", "related_pmids": ["101"],
                "steps": ["Read the original source."]}}]}]}
        self.plan_id = next(iter(opportunity_plan.attach(self.folder, self.matrix)))

    def propose(self, proposals=None):
        params = {"plan_id": self.plan_id, "revision": design.state(self.store, self.pid)["revision"]}
        def fake(method, url, request, timeout):
            self.assertEqual(request["text"]["format"]["type"], "json_schema")
            value = {"proposals": proposals or [{"strategy": "factorial", "pmids": ["101"]},
                                                 {"strategy": "parallel", "pmids": ["101"]}]}
            return {"status": "completed", "model": "model-test", "output": [{"type": "message",
                    "content": [{"type": "output_text", "text": json.dumps(value)}]}]}
        return design.propose(self.store, self.pid, params, self.matrix, self.rows, send=fake)

    def write(self, method, saved, raw, **kwargs):
        payload = {"design": raw, "revision": saved["revision"], **kwargs}
        power_result = payload.pop("power_result", None)
        return method(self.store, self.pid, payload, self.matrix, self.rows, power_result=power_result)

    def test_checked_citations_candidate_layouts_and_provenance(self):
        saved = self.propose()
        self.assertEqual(len(saved["candidates"]), 2)
        d = saved["draft"]
        self.assertIn("model-test", d["by"])
        self.assertEqual(d["gap"]["row"], 0)
        self.assertEqual(d["gap"]["endpoint"], "Recall")
        self.assertIn("wording", d["gap"]["reason"])
        self.assertEqual({(a["factor_a"], a["factor_b"]) for a in d["arms"]}, {(0, 0), (0, 1), (1, 0), (1, 1)})
        self.assertEqual(d["pmids"], ["101"])
        self.assertEqual(d["arrive"][1]["status"], "missing")
        self.assertIsNone(d["n_per_group"])
        self.assertEqual(d["arrive"][-1]["status"], "pending")
        self.assertEqual(len(d["arrive"]), 10)
        self.assertIn("interaction", d["analysis_plan"][0]["test"])
        self.assertEqual(lifecycle.load(self.store, self.pid)["stages"]["design"]["status"], "in progress")

    def test_invalid_provider_choices_fall_back_and_forged_citations_fail(self):
        saved = self.propose([{"strategy": "parallel", "pmids": ["999"]}, {"strategy": "replication", "pmids": ["101"]}])
        self.assertTrue(saved["notice"])
        self.assertIn("rule-based", saved["draft"]["by"])
        with self.assertRaisesRegex(ValueError, "citations"):
            self.write(design.save, saved, {**saved["draft"], "pmids": ["999"]})
        self.matrix["rows"][0]["cells"][0]["count"] = 1
        with self.assertRaisesRegex(ValueError, "current empty"):
            self.write(design.lock, saved, saved["draft"])

    def test_many_related_papers_limit_ai_citations_and_disclose_coverage(self):
        refs = {str(100 + i): {"title": f"Related source {i}."} for i in range(21)}
        def send(method, url, body, timeout):
            self.assertNotIn("Related source 20.", body["input"])
            choices = body["text"]["format"]["schema"]["properties"]["proposals"]["items"]["properties"]
            self.assertEqual(choices["pmids"]["items"]["enum"], list(refs)[:20])
            proposals = [{"strategy": strategy, "pmids": ["100"]} for strategy in ("parallel", "replication")]
            return {"status": "completed", "model": "test-model", "output": [{"type": "message", "content": [
                {"type": "output_text", "text": json.dumps({"proposals": proposals})}]}]}

        _, by, notice = design._recommend({}, refs, ["parallel", "replication"], send)
        self.assertIn("test-model", by)
        self.assertIn("20 of the 21", notice)

    def test_new_proposal_rejects_a_gap_resolved_in_the_active_search(self):
        project = {**lifecycle.load(self.store, self.pid), "search_version": 2}
        know_folder = lifecycle.evidence_dir(self.store, project)
        context = {"species": "mouse", "intervention": "Light", "comparator": "Control", "direction": "unclear"}
        rows = [{**self.rows[0], "pmid": pmid, "digest": pmid + "-v1", "confidence": "high", "findings": [
            {**context, "endpoint": endpoint, "time_point": visit},
        ]} for pmid, endpoint, visit in (("101", "Width", ""), ("102", "Mass", "Follow-up"))]
        report = evidence.gap_map(rows)
        gap = next(gap for gap in report["untested"] if gap["endpoint"] == "Mass" and not gap["time_point"])
        opportunity_plan.attach(know_folder, report["matrix"])
        row = next(row for row in report["matrix"]["rows"] if not row["time_point"])
        plan_id = row["cells"][report["matrix"]["columns"].index("Mass")]["review"]["plan_id"]
        full_text_evidence.save(know_folder, report, rows, {"gap": gap, "pmid": "101", "locator": "Figure 2",
                                                           "timing": "unclear"})

        with patch.object(design_workflow, "_finished_review"), patch.object(
                design_workflow, "current_evidence", return_value=(self.folder, rows)), patch.object(design, "propose") as propose:
            with self.assertRaisesRegex(ValueError, "full-text citation"):
                design_workflow.start_proposal(self.store, project, {"plan_id": plan_id, "revision": 0})
        propose.assert_not_called()
        self.assertFalse((self.folder / "design-job.json").exists())

    def test_lock_preserves_history_requires_deviation_and_detects_tampering(self):
        initial = self.propose()
        d = initial["draft"]
        d["by"] = "invented label"
        d["n_per_group"] = 1000
        d["secondary_outcomes"] = ["Accuracy"]
        first = self.write(design.lock, initial, d)
        v1 = first["versions"][0]
        self.assertEqual(v1["design"]["by"], "Checked by researcher")
        self.assertIsNone(v1["design"]["n_per_group"])
        self.assertIn("Holm", v1["design"]["analysis_plan"][1]["multiplicity"])
        self.assertEqual(lifecycle.load(self.store, self.pid)["stages"]["design"]["status"], "done")
        with self.assertRaisesRegex(ValueError, "Reload"):
            self.write(design.save, initial, d)
        project = lifecycle.load(self.store, self.pid)
        project["stages"]["analyse"] = {"status": "done", "summary": "Previous analysis saved."}
        write_json(self.folder / "project.json", project)
        d2 = {**v1["design"], "primary_outcome": "Recall score"}
        with self.assertRaisesRegex(ValueError, "why the design"):
            self.write(design.lock, first, d2)
        edited = self.write(design.save, first, d2, reason="Specify scoring scale before measurement")
        second = self.write(design.lock, edited, edited["draft"])
        self.assertEqual(second["versions"][0], v1)
        self.assertEqual(len(second["versions"]), 2)
        self.assertEqual(second["versions"][1]["parent"], v1["fingerprint"])
        self.assertIn("scoring", second["versions"][1]["reason"])
        stages = lifecycle.load(self.store, self.pid)["stages"]
        self.assertEqual(stages["simulate"]["status"], "not started")
        self.assertEqual(stages["analyse"]["status"], "not started")
        unchanged = self.write(design.lock, second, second["versions"][1]["design"])
        self.assertEqual(len(unchanged["versions"]), 2)
        project = read_json(self.folder / "project.json")
        project["experiment_design"]["versions"][0]["design"]["alpha"] = 0.4
        write_json(self.folder / "project.json", project)
        with self.assertRaisesRegex(ValueError, "fingerprint"):
            design.state(self.store, self.pid)

    def test_power_lives_with_its_original_design_and_is_invalidated_by_edits(self):
        initial = self.propose()
        result = {"n_per_group": 12, "source": "Planning assumptions entered by researcher", "alpha": 0.05}
        saved = self.write(design.save, initial, initial["draft"], power_result=result)
        self.assertEqual(saved["draft"]["n_per_group"], 12)
        with_deviation = {**saved["draft"], "alpha": 0.01}
        changed = self.write(design.save, saved, with_deviation)
        self.assertIsNone(changed["draft"]["n_per_group"])
        self.assertEqual(changed["draft"]["arrive"][1]["status"], "missing")

    def test_factorial_unique_arms_and_scalar_validation(self):
        saved = self.propose()
        d = copy.deepcopy(saved["draft"])
        d["arms"][1]["factor_a"] = 0
        with self.assertRaisesRegex(ValueError, "combination"):
            self.write(design.save, saved, d)
        for changes in [{"alpha": float("nan")}, {"secondary_outcomes": [d["primary_outcome"]]}]:
            with self.assertRaises(ValueError):
                self.write(design.save, saved, {**saved["draft"], **changes})

    def test_locked_plan_names_the_analysis_scale_for_each_assay_and_final_visit(self):
        saved = self.propose()
        raw = {**saved["draft"], "time_points": ["Baseline", "Day 12"], "secondary_outcomes": ["Target RNA", "Target protein"],
               "assays": {"Target RNA": "qpcr", "Target protein": "western"}}
        result = self.write(design.lock, saved, raw)["versions"][-1]["design"]
        self.assertEqual(result["analysis_plan"][0]["assessment_time"], "Day 12")
        self.assertIn("ΔCt", result["analysis_plan"][1]["transformation"])
        self.assertIn("log", result["analysis_plan"][2]["transformation"])
        self.assertIn("reference", result["arrive"][5]["detail"])
        self.assertEqual(result["source_records"][0]["pmid"], "101")

    def test_figure_summary_is_locked_per_outcome(self):
        initial = self.propose()
        original = self.write(design.lock, initial, initial["draft"])
        v1 = original["versions"][0]
        outcome = v1["design"]["primary_outcome"]
        for summaries in ({"Other": "median_iqr"}, {outcome: "mode"}):
            with self.assertRaisesRegex(ValueError, "supported figure summary"):
                self.write(design.save, original, {**v1["design"], "summary_statistics": summaries})
        unchanged = self.write(design.lock, original, {**v1["design"], "summary_statistics": {outcome: "mean_sd"}})
        self.assertEqual(unchanged["versions"], [v1])
        edited = {**v1["design"], "summary_statistics": {outcome: "median_iqr"}}
        with self.assertRaisesRegex(ValueError, "why the design changed"):
            self.write(design.lock, unchanged, edited)
        amended = self.write(design.lock, unchanged, edited, reason="Prespecify median with quartiles")
        self.assertEqual(amended["versions"][0], v1)
        self.assertEqual(amended["versions"][1]["design"]["analysis_plan"][0]["summary_statistic"], "median_iqr")

    def test_explicitly_clear_a_previous_power_calculation(self):
        initial = self.propose()
        result = {"n_per_group": 8, "source": "Planning assumption"}
        saved = self.write(design.save, initial, initial["draft"], power_result=result)
        first = self.write(design.lock, saved, saved["draft"], clear_power=True)
        self.assertIsNone(first["versions"][0]["design"]["n_per_group"])

    def test_recheck_when_evidence_changes_during_an_edit(self):
        initial = self.propose()
        with self.assertRaisesRegex(ValueError, "current empty"):
            design.lock(self.store, self.pid, {"revision":initial["revision"], "design":initial["draft"]},
                        self.matrix, self.rows, recheck=lambda: [])
        self.assertEqual(design.state(self.store, self.pid), initial)

    def test_switching_candidate_does_not_reuse_another_deviation_reason(self):
        initial = self.propose()
        first = self.write(design.lock, initial, initial["draft"])
        revised = {**first["versions"][0]["design"], "title": "Updated title"}
        saved = self.write(design.save, first, revised, reason="Clarify the title")
        with self.assertRaisesRegex(ValueError, "why the design"):
            self.write(design.lock, saved, initial["candidates"][1])

    def test_factorial_contrast_controls_preregistration_and_invalidates_power(self):
        initial = self.propose()
        self.assertEqual(initial["draft"]["factorial_contrast"], "interaction")
        legacy = dict(initial["draft"])
        legacy.pop("factorial_contrast")
        self.assertTrue(design._same_protocol(legacy, initial["draft"]))
        with self.assertRaisesRegex(ValueError, "factorial interaction"):
            self.write(design.save, initial, {**legacy, "factorial_contrast": "unknown"})
        previous = self.write(design.save, initial, legacy, power_result={"n_per_group": 10, "source": "Assumptions"})
        for contrast, factor in (("main_a", "A"), ("main_b", "B")):
            previous = self.write(design.save, previous, {**previous["draft"], "factorial_contrast": contrast})
            d = previous["draft"]
            self.assertIn("Factor " + factor + " present versus absent", d["analysis_plan"][0]["comparison"])
            self.assertIn("main-effect", d["analysis_plan"][0]["test"])
            self.assertIsNone(d["n_per_group"])
