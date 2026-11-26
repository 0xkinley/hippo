from copy import deepcopy
import json
import math
import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from evolab import design_workflow, dox_ef_model, lifecycle, virtual_mouse
from evolab.agents import extraction, runtime
from evolab.agents.contracts import ToolContext
from evolab.storage import Store, write_json
from scripts import eval_extraction as benchmark


class VerifiedMeasurements(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(temp.name)
        self.source, self.record = (listing[0] for listing in benchmark.corpus())
        self.env = patch.dict(os.environ, {"EVOLAB_AI_PROVIDER":"openai", "EVOLAB_AI_MODEL_FAST":"gpt-4.1-mini"}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.paper = {"pmid": self.source["pmid"], "digest":"public-table-revision", "status":"extracted",
                      "by":"model (AI, check before relying)", "producer":"EvoLab extraction", "species":"mouse",
                      "strain":"CF-1", "sex":"male", "publication_types":["Journal Article"], "findings":[]}

    def visit(self, reading=None):
        replay = benchmark.Replay(reading or self.record)
        run, children, state, project = benchmark.run_visit(self.store, self.source, send=replay, budget=.6)
        self.assertEqual(run["status"], "done", (run["reason"], children))
        self.assertEqual([r["name"] for r in children], ["extractor", "verifier"])
        self.assertEqual(len({r["id"] for r in children}), 2)
        return run, children, state, project, replay

    def test_gold_and_planted_errors_at_real_gateway_boundary(self):
        scores = benchmark.run_cases()
        self.assertEqual(sum(r["metrics"]["fields_scored"] for r in scores), 84)
        self.assertEqual(sum(r["metrics"]["fields_correct"] for r in scores), 84)
        self.assertEqual(scores[0]["metrics"]["caught"], 10)
        self.assertEqual(scores[0]["metrics"]["false_verified"], 0)
        self.assertTrue(all(row["passed"] for row in scores))
        self.assertEqual(sum(row["metrics"]["complete_contrast"] for row in scores), 6)
        for amount in (-.5, 2.1, float("nan")):
            with self.assertRaises(ValueError):
                benchmark.run_cases(live=True, budget=amount)
        with patch.dict(os.environ, {"CI":"true"}), self.assertRaisesRegex(ValueError, "CI"):
            benchmark.run_cases(live=True)

    def test_verifier_blinded_to_extractor_and_dissent_never_enters_aggregate_receipt(self):
        example = deepcopy(self.record)
        field = "treated_spread_type"
        example["extractor"][field][0] = "EXTRACTOR-SENTINEL"
        run, children, state, project, replay = self.visit(example)
        verifier_requests = [p for p in replay.requests if "You are an independent Verifier." in p["instructions"]]
        self.assertEqual(len(verifier_requests), 3)
        for payload in verifier_requests:
            self.assertNotIn("EXTRACTOR-SENTINEL", json.dumps(payload))
            self.assertEqual({d["name"] for d in payload["tools"]}, {"read_measurement_source","extraction_targets"})
        self.assertEqual(children[0]["parent_run"], children[1]["parent_run"])
        self.assertEqual(children[0]["context"], children[1]["context"])
        self.assertFalse(state["verified"])
        self.assertTrue(any(c["field"] == field and c["extractor"]["value"] == "EXTRACTOR-SENTINEL" for c in state["cards"]))
        self.assertNotIn("EXTRACTOR-SENTINEL", json.dumps(run["receipts"]))
        context = ToolContext(self.store, project, run_id=children[1]["id"])
        with self.assertRaisesRegex(ValueError, "Reopen"):
            extraction.read_source(context, {"pmid":self.paper["pmid"], "page":0})
        unrelated = {**children[1], "context":{"pair_id":"different"}}
        with self.assertRaisesRegex(ValueError, "paired"):
            extraction.pair_result(children[0], unrelated)

    def test_identical_mistakes_and_changed_sources_still_fail(self):
        _, children, _, _, _ = self.visit()

        def both_change(field, value, quote=None, cell=None):
            runs = deepcopy(children)
            for run in runs:
                claim = run["output"]["measurements"][0]["fields"][field]
                claim["value"] = value
                if quote:
                    passage = next(p for p in run["receipts"][1]["value"]["passages"] if p["location"] == (cell or claim["location"]))
                    passage["text"] = quote
                    claim.update(quote=quote, location=passage["location"])
            return extraction.pair_result(*runs)

        for field, value, quote in (("control_unit","fraction","fraction"),
                                    ("treated_timepoint","3","3 days"),
                                    ("control_n","3.5","n = 3.5"),
                                    ("treated_spread_type","SD","SD"),
                                    ("control_spread_type","±","±")):
            result = both_change(field, value, quote)
            self.assertFalse(result["verified"], field)
        inaccurate = deepcopy(children)
        for run in inaccurate:
            for arm in extraction.ARMS:
                for field, val in (("spread_type","SD"), ("spread","0.001")):
                    claim = run["output"]["measurements"][0]["fields"][arm+"_"+field]
                    claim.update(value=val, quote="0.001 SD")
                    source = next(p for p in run["receipts"][1]["value"]["passages"] if p["location"] == claim["location"])
                    source["text"] = claim["quote"]
        self.assertTrue(any("Unusually small" in c["reason"] for c in extraction.pair_result(*inaccurate)["cards"]))
        abstract = deepcopy(children)
        for run in abstract:
            run["receipts"][1]["value"]["source"] = "PMID " + self.paper["pmid"]
        self.assertFalse(extraction.pair_result(*abstract)["verified"])
        repeated_dose = deepcopy(children)
        for run in repeated_dose:
            where = run["output"]["measurements"][0]["fields"]["dose"]["location"]
            cell = next(p for p in run["receipts"][1]["value"]["passages"] if p["location"] == where)
            cell.update(label="Reported dose per injection", text=cell["text"] + "/day")
        self.assertFalse(extraction.pair_result(*repeated_dose)["verified"])
        revised = deepcopy(children)
        revised[1]["receipts"][1]["value"]["revision"] = "changed"
        self.assertFalse(extraction.pair_result(*revised)["verified"])

    def test_current_independent_arm_statistics_reach_forecast_and_power_without_retraining(self):
        _, children, _, project, _ = self.visit()
        folder = lifecycle.project_dir(self.store, project["id"])
        with patch.object(extraction.know_job, "included_sources", return_value=[self.paper]):
            records = virtual_mouse.records(folder, [self.paper])
            self.assertEqual(len(records["quantitative"]), 1)
            observed = records["quantitative"][0]
            self.assertAlmostEqual(observed["treated_sd"], 3 * math.sqrt(10))
            self.assertAlmostEqual(observed["variance"], 13.)
            self.assertEqual(observed["effect"], -17.)
            self.assertEqual(observed["verification_status"], "verified")
            self.assertEqual(observed["citations"]["control_n"]["quote"], "n = 10")
            self.assertEqual(observed["verifier_run"], children[1]["id"])
            with self.assertRaisesRegex(ValueError, "frozen"):
                dox_ef_model.fit([{**dox_ef_model.training_data()[0], **{"extractor_run":children[0]["id"]}}])
            self.assertEqual(dox_ef_model.fit(dox_ef_model.training_data()), dox_ef_model.report()["model"])

            # Revise the Verifier's reading without changing the single-read evidence.
            second = children[1]
            second["output"]["measurements"][0]["fields"]["treated_mean"]["value"] = "71"
            write_json(runtime.run_path(self.store, project["id"], second["id"]), second)
            self.assertFalse(virtual_mouse.records(folder, [self.paper])["quantitative"])
            masked = virtual_mouse.predict(virtual_mouse.records(folder, [self.paper]), observed)
            self.assertIsNone(masked["effect"])
            with self.assertRaises(ValueError):
                design_workflow._forecast_inputs({"arms":[{"name":"Control"},{"name":"Treated"}]}, {"Treated":masked})

        with patch.object(extraction.know_job, "included_sources", return_value=[{**self.paper, "digest":"revised"}]):
            self.assertFalse(extraction.review(self.store, project)["verified"])

    def test_a_legacy_single_ai_read_never_supplies_forecast_numbers(self):
        finding = {"endpoint":"Ejection fraction", "species":"mouse", "intervention":"doxorubicin", "comparator":"control",
                   "direction":"decrease", "time_point":"Day 10",
                   "quote":"Ejection fraction: control 71% (SD 2, n=10); treated 54% (SD 3, n=10)."}
        with TemporaryDirectory() as path:
            folder = Store(path).root / "research" / "012345abcdef"
            folder.mkdir(parents=True)
            records = virtual_mouse.records(folder, [{**self.paper, "findings":[finding]}])
        self.assertFalse(records["quantitative"])
        self.assertEqual(records["direction_only"][0]["direction"], "decrease")

    def test_full_text_table_notes_and_qualified_values(self):
        xml = b'<article><front><article-meta><article-id pub-id-type="pmc">123</article-id></article-meta></front><body><sec><title>Results</title><table-wrap><label>Table A</label><caption>Group means in percent</caption><table><tr><td>54</td></tr></table><table-wrap-foot>Errors are SEM</table-wrap-foot></table-wrap></sec></body></article>'
        sections = extraction.literature._open_sections(xml, "PMC123", cell_limit=2000, table_notes=True)
        self.assertEqual([c["text"] for c in sections[0]["cells"]], ["Group means in percent", "Errors are SEM", "54"])
        for raw in ("n < 10", "n ≥ 10", "n = 100", "n = -10", "n is about 10"):
            with self.subTest(raw=raw):
                self.assertIsNone(extraction._claim("control_n", {"value":"10", "quote":"10"},
                                                    {"source":"PMC123", "text":raw}))

    def test_mixed_citation_sources_and_missing_targets(self):
        _, children, _, project, _ = self.visit()
        other = {"pmid":"PPR:PPR123456", "digest":"preprint", "title":"Unpublished preprint"}
        with patch.object(extraction.know_job, "included_sources", return_value=[self.paper, other]):
            ctx = ToolContext(self.store, project, run_id=children[0]["id"])
            batch = extraction.targets(ctx, {"offset":0})
            self.assertEqual([p["pmid"] for p in batch["papers"]], [self.paper["pmid"]])
            self.assertEqual(batch["unavailable_sources"], 1)
        for run in children:
            run["receipts"][0]["value"]["outcomes"] = []
            run["output"]["measurements"] = []
        self.assertTrue(extraction.pair_result(*children)["cards"])
