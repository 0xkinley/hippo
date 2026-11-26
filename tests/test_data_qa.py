"""QA reports can cite summaries and matching independently reviewed literature without exposing rows."""
from copy import deepcopy
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from evolab import clinical_workflow, data_quality, lab_workflow
from evolab.agents import data_qa, extraction, validation
from evolab.agents.contracts import ToolContext
from evolab.storage import Store, read_json, write_json
from scripts import eval_data_qa as benchmark


class DataQATests(unittest.TestCase):
    def setUp(self):
        self.store = Store(self.enterContext(tempfile.TemporaryDirectory()))

    def test_replays_report_planted_signals_only_for_observed_lab_data_and_preserve_suppression(self):
        with patch("socket.socket.connect", side_effect=AssertionError("Unexpected network")), patch(
                  "socket.getaddrinfo", side_effect=AssertionError("Unexpected DNS")):
            results = benchmark.run_cases()
        self.assertEqual(len(results), 3)
        for item in results:
            with self.subTest(case=item["case"]):
                self.assertTrue(item["passed"], item["run"]["reason"])
                self.assertNotIn(benchmark.CANARY, json.dumps(item["run"]))
        run = results[0]["run"]
        receipts = {r["id"]:r for r in run["receipts"]}
        answer = run["output"]
        with self.assertRaises(ValueError):
            data_qa.validate_final({**answer, "findings":answer["findings"][1:]}, receipts)
        with self.assertRaises(ValueError):
            data_qa.validate_final({**answer, "findings":[{**answer["findings"][0], "text":"The data were fabricated."}, *answer["findings"][1:]]}, receipts)
        with patch.dict(os.environ, {"CI":"1"}), self.assertRaisesRegex(ValueError, "recorded"):
            benchmark.run_cases(live=True)

    def test_failed_clinical_digest_and_suppression_preclude_qa(self):
        project = benchmark.seed_clinical(self.store)
        ctx = ToolContext(self.store, project)
        category, record = data_qa.summaries(ctx, {})
        self.assertEqual(category, "patient_aggregate")
        self.assertTrue(record["checks"]["suppressed"])
        for token in ("0.25", "0.078408", "0.797109", "dataset_fingerprint", "attestation", "patient_id"):
            self.assertNotIn(token, json.dumps(record))
        path = clinical_workflow._run_path(self.store, project, project["clinical_runs"][0]["id"])
        stored = read_json(path)
        stored["package"]["aggregates"]["refused_private_row"] = benchmark.CANARY
        write_json(path, stored)
        for reader in (data_qa.summaries, data_qa.reference_ranges):
            with self.assertRaisesRegex(ValueError, "integrity"):
                reader(ctx, {})

    def test_reference_range_excludes_wrong_context_stale_unconfirmed_or_duplicate_sources(self):
        # Independent reading is covered end-to-end by the extraction suite. Here its validated output
        # is the fixture boundary; local study filtering, conversion and project/tool routing remain real.
        project = benchmark.seed_lab(self.store)
        ctx = ToolContext(self.store, project)
        folder, _ = data_qa.design_workflow.current_evidence(self.store, project)
        (folder / "agents").mkdir(exist_ok=True)
        verified, papers = [], []
        for idx, mean in enumerate([55, 70, 80, 83, 65, 52, 81, 66]):
            pmid = str(1140 + idx)
            paper = {"pmid":pmid,"digest":"reviewed-table","strain":"C57BL/6N","sex":"male","species":"mouse",
                     "status":"checked","by":"checked by researcher","producer":"EvoLab researcher edit"}
            fields = {"species":"mouse", "design":"parallel", "dose":24, "dose_unit":"mg/kg", "endpoint":"Ejection fraction"}
            citations = {}
            for arm, group, m in (("control","Saline",mean),("treated","Different treatment",mean+1)):
                fields.update({arm+"_"+k:v for k,v in {"group":group, "mean":m, "spread_type":"SD", "spread":2,
                              "n":8, "unit":"%", "timepoint":28, "time_unit":"days"}.items()})
                citations[arm+"_mean"] = {"label":"Public assay table, " + arm + " arm"}
            record = {"pmid":pmid, "revision":extraction._token(paper["digest"]), "citations":citations, "outcome":"Ejection fraction",
                      "fields":fields, "extractor_run":"abcde", "verifier_run":"defab"}
            if idx == 2:
                paper["strain"] = "C57BL/6J"
            elif idx == 3:
                paper["sex"] = "female"
            elif idx == 4:
                paper["status"] = "extracted"
            elif idx == 5:
                record["revision"] = "old-revision"
            elif idx == 6:
                fields["treated_timepoint"] = fields["control_timepoint"] = 14
            elif idx == 7:
                verified.append({**record, "fields":{**fields, "control_mean":62}})
            papers.append(paper)
            verified.append(record)
        with patch.object(extraction, "review", return_value={"verified":verified, "cards":[]}), patch.object(
                data_qa.design_workflow, "current_evidence", return_value=(folder, papers)):
            category, result = data_qa.reference_ranges(ctx, {})
        self.assertEqual(category, "lab_aggregate")
        validation.validate(result, data_qa.tool_definitions()[1].output_schema)
        match, = result["comparisons"]
        self.assertEqual(match["position"], "below")
        self.assertEqual({s["pmid"] for s in match["sources"]}, {"1140", "1141"})
        self.assertIn("52.5 %, below the 55–70 range", match["statement"])
        self.assertIn("2 strain-matched studies", match["statement"])

    def test_missing_batch_and_complete_shared_blocks_do_not_generate_imbalance(self):
        project = benchmark.seed_lab(self.store)
        _, run = lab_workflow._get(self.store, project, "runs", "lab_runs", project["lab_runs"][0]["id"])
        original = deepcopy(run)
        for o in run["outcomes"]:
            for i, p in enumerate(o["plot_points"]):
                p.pop("batch", None)
                p["block"] = str(i % 2)
        facts, _ = data_quality.lab_checks(run)
        self.assertIn("batch_unchecked", facts)
        self.assertIn("block_balanced", facts)
        self.assertNotIn("batch_imbalance", facts)
        self.assertNotIn("block_imbalance", facts)
        self.assertTrue(all("batch" in p for p in original["outcomes"][0]["plot_points"]))
