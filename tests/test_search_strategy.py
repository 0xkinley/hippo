import json
import os
import tempfile
import unittest
from unittest.mock import patch

from evolab import ai_gateway, lifecycle, literature_http, openai_review, pubmed_review, screening
from evolab.agents import evo, runtime, search_strategy
from evolab.storage import Store, read_json, write_json
from scripts.eval_search_strategy import LiteratureReplay, run_cases


class SearchStrategyTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"EVOLAB_AI_PROVIDER": "openai",
                                   "EVOLAB_AI_CALLS_PER_MINUTE_PER_USER": "100"}, clear=True))
        self.project = lifecycle.create(self.store, "How do stress and doxorubicin affect the heart in mice?")
        self.pid = self.project["id"]
        self.fields = {**dict.fromkeys(lifecycle.FIELDS, ""), "species":"mice", "outcomes":"heart"}
        self.project = lifecycle.confirm(self.store, self.pid, {"fields": self.fields, "query":"doxorubicin AND stress"})
        self.review = self.store.root / "review-plans" / self.project["review_id"]

    def test_core_recall_on_independently_declared_reference_sets(self):
        rows = run_cases()
        self.assertEqual(len(rows), 3)
        for row in rows:
            self.assertTrue(row["passed"], row["case"])
            self.assertGreaterEqual(row["metrics"]["recall"], .8)
            self.assertEqual(row["run"]["status"], "done")
            ledger = row["run"]["receipts"][-1]["value"]
            self.assertTrue(ledger["saturated"])
            self.assertEqual(ledger["queries"][-1]["new_records"], 0)
            self.assertEqual(ledger["queries"][0]["pubmed_hits"], 1)
            steps = row["run"]["steps"]
            self.assertEqual(steps[-2]["tool"], "search_yield")
            self.assertEqual(steps[-1]["model_tier"], "strong")

    def test_synthesis_cannot_declare_a_truncated_yield_adequate(self):
        receipts = {"r1": {"id": "r1", "tool": "search_variant", "value": {}},
                    "r2": {"id": "r2", "tool": "search_yield", "value": {
                        "queries": [{}], "unique": 22, "saturated": True, "capped_retrieval": True}}}
        fields = search_strategy.synthesis_schema(search_strategy.make_spec().output_schema, receipts)["properties"]
        self.assertEqual(fields["receipts"]["items"]["enum"], ["r2"])
        self.assertNotIn("adequate", fields["adequacy"]["enum"])
        evidence = search_strategy.synthesis_evidence(receipts)
        self.assertEqual(evidence["final_yield_receipt"], "r2")
        self.assertEqual(evidence["unique_candidates"], 22)
        self.assertEqual(fields["saturation_note"]["enum"], [evidence["saturation_note"]])
        self.assertIn("Complete database retrieval was not established", evidence["saturation_note"])
        wrong_note = {"adequacy": "limited", "receipts": ["r2"], "saturation_note": "Complete coverage."}
        self.assertTrue(search_strategy.validate_final_problems(wrong_note, receipts))
        search_strategy.validate_final({**wrong_note, "saturation_note": evidence["saturation_note"]}, receipts)
        search_strategy.validate_final(wrong_note, receipts, bound_note=False)  # A legacy import uses its stored yield.

    def test_strategy_uses_pubmed_best_match_without_reusing_a_differently_ranked_cache(self):
        from evolab.agents import literature
        from evolab.agents.contracts import ToolContext

        ctx = ToolContext(self.store, self.project)
        args = {"query": "cardiac", "filters": [], "max": 20}
        with ai_gateway.scope(self.store.root, self.pid, "fixture", purposes={evo.PURPOSE}, literature_search=True):
            with patch.object(pubmed_review, "_get", return_value='{"esearchresult":{"count":"0","idlist":[]}}') as get:
                literature.pubmed_search(ctx, args)
                with patch.object(literature, "europepmc_search", return_value={"total": 0, "papers": []}):
                    search_strategy.search_variant(ctx, {"pubmed_query": "cardiac", "europe_pmc_query": "cardiac",
                                                         "method": "confirmed concepts", "filters": []})
        self.assertEqual([call.kwargs.get("sort") for call in get.call_args_list], [None, "relevance"])

    def test_human_import_includes_each_citation_once_and_respects_review_versions(self):
        replay = LiteratureReplay("cardio")
        self.enterContext(patch.object(pubmed_review, "_get", replay.pubmed))
        def preprint(url):
            reply = json.loads(replay.europe(url))
            reply["resultList"]["result"].append({"source":"PPR", "id":"PPR187", "title":"Synthetic preprint"})
            reply["hitCount"] += 1
            return json.dumps(reply)
        self.enterContext(patch.object(literature_http, "read", preprint))
        with ai_gateway.scope(self.store.root, self.pid, "fixture", purposes={evo.PURPOSE}):
            run = runtime.run_agent(search_strategy.make_spec(), "Find the evidence.", {"page":"know"},
                                    project=self.pid, user="fixture", store=self.store, transport=replay.model)
        self.assertEqual(run["status"], "done", run["reason"])
        self.assertFalse((self.review / "approved-searches.json").exists())
        self.assertFalse((self.review / "pubmed.json").exists())
        # The base query must still run when candidates are approved before the first Know search.
        self.assertEqual(search_strategy.apply(self.store, self.pid, run["id"])["added"], 4)
        self.assertFalse((self.review / "pubmed.json").exists())
        def base(endpoint, **params):
            if endpoint == "esearch.fcgi":
                return json.dumps({"esearchresult":{"count":1,"idlist":["42977987"]}})
            return replay.pubmed(endpoint, **params)
        search = pubmed_review.run(self.store, self.project["review_id"], get=base)
        self.assertEqual(search["counts"]["pending"], 4)
        self.assertEqual(len({p["pmid"] for p in search["rows"]}), 4)
        preprint_row, = [p for p in search["rows"] if p.get("source") == "PPR"]
        self.assertTrue(preprint_row["manual_screening"])
        self.assertEqual(preprint_row["reference"], "PPR187")
        self.assertEqual(search_strategy.apply(self.store, self.pid, run["id"])["added"], 0)
        write_json(lifecycle.evidence_dir(self.store, self.project) / "know-job.json", {"status":"done"})
        lifecycle.save_search(self.store, self.project, {"fields":self.fields, "query":"stress AND heart",
                              "review_id":self.project["review_id"]}, rerun=True)
        with self.assertRaisesRegex(ValueError, "changed"):
            search_strategy.apply(self.store, self.pid, run["id"])

    def test_double_screen_is_blind_and_adjudication_can_leave_a_human_decision(self):
        def record(pmid):
            return {"pmid":pmid, "title":"A public cohort study", "abstract":["Public study abstract"],
                    "date":"", "author":"", "journal":"", "digest":"paper-" + pmid}
        write_json(self.review / "pubmed.json", {"query":self.project["query"], "records":[record("1"), record("2")],
                                                 "searched_at":"saved", "translation":""})
        statuses = iter(("included", "excluded", "uncertain", "excluded", "excluded"))
        calls = []
        def ask(parts, schema, send, *, instructions, purpose, model_tier=None):
            calls.append((json.dumps(parts), instructions, model_tier))
            return {"status":next(statuses),"reason":"Recorded opinion " + str(len(calls)), "design":"observational study",
                    "population":"human"}, "gpt-4.1" if model_tier else "gpt-4.1-mini"
        review_id = self.project["review_id"]
        screening.run(self.store, review_id, ask=ask, by=openai_review.by, summarize=False)
        self.assertEqual(len(calls), 5)
        self.assertEqual(calls[0][0], calls[1][0])
        self.assertNotEqual(calls[0][1], calls[1][1])
        self.assertNotIn("Recorded opinion", calls[1][0])
        self.assertIn("Recorded opinion 1", calls[2][0])
        self.assertEqual([c[2] for c in calls], [None, None, "strong", None, None])
        view = pubmed_review.view(self.store, review_id)
        self.assertEqual(view["agreement"], {"paired":2, "agreed":1, "disagreements":1, "kappa":0.0})
        disputed = view["rows"][0]
        self.assertTrue(disputed["needs_adjudication"] and disputed["manual_screening"])
        screening.manual_decision(self.store, review_id, "1", digest="paper-1", status="excluded", previous_status="uncertain")
        self.assertEqual(pubmed_review.view(self.store, review_id)["counts"]["excluded"], 2)
        self.assertEqual(pubmed_review.view(self.store, review_id)["agreement"], view["agreement"])
        self.assertIsNone(screening.agreement([])["kappa"])

    def test_screening_checkpoints_completed_reader_before_resume(self):
        source = {"pmid":"1", "title":"Public study", "abstract":["Public abstract"], "date":"", "author":"",
                  "journal":"", "digest":"a"}
        write_json(self.review / "pubmed.json", {"query":self.project["query"], "records":[source]})
        decision = {"status":"included", "reason":"Eligible.", "design":"observational study", "population":"human"}
        calls = []
        def ask(parts, schema, send, *, instructions, **options):
            calls.append(instructions)
            if len(calls) == 2:
                raise OSError("interrupted")
            return decision, "gpt-4.1-mini"
        args = (self.store, self.project["review_id"])
        with self.assertRaisesRegex(ValueError, "awaits screening"):
            screening.run(*args, ask=ask, summarize=False)
        self.assertEqual(len(read_json(self.review / "screening.json")["screening_in_progress"]["1"]["passes"]), 1)
        screening.run(*args, ask=ask, summarize=False)
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[1], calls[2])
        self.assertFalse(read_json(self.review / "screening.json")["screening_in_progress"])
