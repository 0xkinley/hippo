import json
import os
import tempfile
import unittest
from unittest.mock import patch

from evolab import ai_gateway, lifecycle, literature_http, openai_review, pubmed_review, screening
from evolab.agents import evo, runtime, search_strategy, validation
from evolab.agents.contracts import ToolContext
from evolab.storage import Store, read_json, write_json
from scripts.eval_extraction import _call, _final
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
            self.assertEqual(ledger["variant_count"], len(ledger["queries"]))
            self.assertTrue(ledger["saturated"])
            self.assertEqual(ledger["queries"][-1]["new_records"], 0)
            self.assertEqual(ledger["queries"][0]["pubmed_hits"], 1)
            steps = row["run"]["steps"]
            self.assertEqual(steps[-2]["tool"], "search_yield")
            self.assertEqual(steps[-1]["model_tier"], "strong")

    def test_intermediate_yield_diagnoses_failed_reports_without_awarding_recall(self):
        completed = runtime.run_agent

        def without_report(*args, **kwargs):
            run = completed(*args, **kwargs)
            self.assertEqual(run["status"], "done")
            return {**run, "status": "failed", "output": None}

        with patch.object(runtime, "run_agent", side_effect=without_report):
            for row in run_cases():
                self.assertFalse(row["passed"])
                metrics = row["metrics"]
                self.assertEqual((metrics["found"], metrics["recall"]), (0, 0))
                self.assertEqual(metrics["yield_core_found"], metrics["core"])

    def test_synthesis_cannot_declare_a_truncated_yield_adequate(self):
        receipts = {ref: {"id": ref, "tool": "search_variant", "value": {}} for ref in ("r1", "r2", "r3")}
        receipts["r4"] = {"id": "r4", "tool": "search_yield", "value": {
            "queries": [{}, {}, {}], "variant_count": 3, "unique": 22, "saturated": True, "capped_retrieval": True}}
        fields = search_strategy.synthesis_schema(search_strategy.make_spec().output_schema, receipts)["properties"]
        self.assertEqual(fields["receipts"]["items"]["enum"], ["r4"])
        self.assertNotIn("adequate", fields["adequacy"]["enum"])
        evidence = search_strategy.synthesis_evidence(receipts)
        self.assertEqual(evidence["final_yield_receipt"], "r4")
        self.assertEqual(evidence["unique_candidates"], 22)
        self.assertEqual(fields["saturation_note"]["enum"], [evidence["saturation_note"]])
        self.assertIn("Complete database retrieval was not established", evidence["saturation_note"])
        wrong_note = {"adequacy": "limited", "receipts": ["r4"], "saturation_note": "Complete coverage."}
        self.assertTrue(search_strategy.validate_final_problems(wrong_note, receipts))
        search_strategy.validate_final({**wrong_note, "saturation_note": evidence["saturation_note"]}, receipts)
        search_strategy.validate_final(wrong_note, receipts, bound_note=False)  # A legacy import uses its stored yield.

    def test_six_search_variants_and_candidate_count_are_grounded_in_the_final_yield(self):
        receipts = {}
        start = 1000
        for term, size in zip(("alpha", "beta", "gamma", "delta", "epsilon", "zeta"), (18, 18, 18, 18, 17, 17)):
            value = {"pubmed_query": term, "europe_pmc_query": term, "filters": [], "method": "synonyms",
                     "pubmed_hits": 200, "pubmed_returned": size, "europe_pmc_hits": 0, "europe_pmc_returned": 0,
                     "pubmed": [{"pmid": str(i)} for i in range(start, start + size)], "europe_pmc": []}
            start += size
            ref = f"r{len(receipts) + 1}"
            receipts[ref] = {"id": ref, "tool": "search_variant", "value": value}
        spec = search_strategy.make_spec()
        yield_tool = search_strategy.tool_definitions()[1]
        ledger = yield_tool.handler(ToolContext(self.store, self.project, evidence=receipts), {}).value
        validation.validate(ledger, yield_tool.output_schema)
        receipts["r9"] = {"id": "r9", "tool": yield_tool.name, "value": ledger}
        packet = spec.synthesis_evidence(receipts)
        self.assertEqual((packet["variant_count"], packet["unique_candidates"]), (6, 106))
        report = {"headline": "Review the candidate studies.", "adequacy": "limited",
                  "reason": "Six search variants produced 106 unique candidates.", "saturation_note": packet["saturation_note"],
                  "receipts": ["r9"]}
        validation.check_final(report, spec, receipts)
        search_strategy.validate_final(report, receipts)
        for reason in ("Seven search variants produced 106 unique candidates.", "Six papers were retrieved."):
            with self.subTest(reason=reason), self.assertRaises(validation.ReportProblems):
                validation.check_final({**report, "reason": reason}, spec, receipts)
        del ledger["variant_count"]
        self.assertEqual(spec.synthesis_evidence(receipts)["variant_count"], 6)
        with self.assertRaisesRegex(validation.ReportProblems, "number 6 not found"):
            validation.check_final(report, spec, receipts)

    def test_strategy_uses_pubmed_best_match_without_reusing_a_differently_ranked_cache(self):
        from evolab.agents import literature

        ctx = ToolContext(self.store, self.project)
        args = {"query": "cardiac", "filters": [], "max": 20}
        with ai_gateway.scope(self.store.root, self.pid, "fixture", purposes={evo.PURPOSE}, literature_search=True):
            with patch.object(pubmed_review, "_get", return_value='{"esearchresult":{"count":"0","idlist":[]}}') as get:
                literature.pubmed_search(ctx, args)
                with patch.object(literature, "europepmc_search", return_value={"total": 0, "papers": []}):
                    search_strategy.search_variant(ctx, {"pubmed_query": "cardiac", "europe_pmc_query": "cardiac",
                                                         "method": "confirmed concepts", "filters": [],
                                                         "exposure_meanings": ["cardiac"]})
        self.assertEqual([call.kwargs.get("sort") for call in get.call_args_list], [None, "relevance"])

    def test_search_executes_the_opening_core_query_without_separate_filters(self):
        ctx = ToolContext(self.store, self.project)
        query = {"pubmed_query": '("Drug Therapy"[MeSH Terms] OR treatment) AND (function OR recovery)',
                 "europe_pmc_query": "treatment AND (function OR recovery)",
                 "method": "population filter", "filters": ["animals"], "exposure_meanings": ["treatment"]}
        with patch.object(search_strategy.literature, "pubmed_search",
                          return_value={"papers": [], "pmids": [], "total": 0}) as pubmed:
            with patch.object(search_strategy.literature, "europepmc_search",
                              return_value={"papers": [], "total": 0}) as europe:
                first = search_strategy.search_variant(ctx, query)
                self.assertEqual(first["method"], "confirmed concepts")
                self.assertEqual(first["filters"], [])
                self.assertEqual(pubmed.call_args.args[1]["query"], query["pubmed_query"])
                self.assertEqual(pubmed.call_args.args[1]["filters"], [])
                self.assertEqual(europe.call_args.args[1]["query"], query["europe_pmc_query"])
                next_ctx = ToolContext(self.store, self.project,
                                       evidence={"r1": {"tool": "search_variant", "value": first}})
                later = search_strategy.search_variant(next_ctx, {**query, "pubmed_query": "treatment AND recovery"})
                self.assertEqual(later["method"], query["method"])
                self.assertEqual(later["filters"], query["filters"])
                self.assertEqual(pubmed.call_args.args[1]["filters"], query["filters"])

    def test_cardio_candidates_below_the_title_preview_reach_screening(self):
        replay = LiteratureReplay("cardio")
        distractors = [str(87000000 + n) for n in range(40)]
        replay.data["display_titles"].update(dict.fromkeys(distractors, "Other indexed candidate"))
        core = {"42977987", "41542045", "35942624"}
        previews = []

        def pubmed(endpoint, **params):
            if endpoint == "esearch.fcgi":
                selected = replay.data["retrieval"][params["term"]]["europe_pmc"]
                ranked = [selected[0], *distractors, *selected[1:]]
                return json.dumps({"esearchresult": {"count": str(len(ranked)), "idlist": ranked[:params["retmax"]]}})
            previews.append(params["id"].split(","))
            return replay.pubmed(endpoint, **params)

        self.enterContext(patch.object(pubmed_review, "_get", pubmed))
        self.enterContext(patch.object(literature_http, "read", return_value='{"hitCount":0,"resultList":{"result":[]}}'))
        with ai_gateway.scope(self.store.root, self.pid, "fixture", purposes={evo.PURPOSE}, literature_search=True):
            run = runtime.run_agent(search_strategy.make_spec(), "Find the evidence.", {"page":"know"},
                                    project=self.pid, user="fixture", store=self.store, transport=replay.model)
        self.assertEqual(run["status"], "done", run["reason"])
        self.assertEqual([len(ids) for ids in previews], [20, 20, 20])
        self.assertEqual(set(previews[0]) & core, {"42977987"})
        ledger = next(r["value"] for r in run["receipts"] if r["tool"] == "search_yield")
        self.assertEqual(set(ledger["pmids"]), core | set(distractors))
        self.assertEqual(ledger["unique"], 43)
        self.assertFalse(ledger["capped_retrieval"])
        self.assertEqual(search_strategy.apply(self.store, self.pid, run["id"])["added"], 43)
        imported = read_json(self.review / "approved-searches.json")["records"]
        self.assertTrue(core.issubset(p["pmid"] for p in imported))

    def test_each_declared_meaning_needs_its_own_completed_query_pair(self):
        pmids = [str(i) for i in range(1, 21)]
        self.enterContext(patch.object(search_strategy.literature, "pubmed_search",
            return_value={"papers": [], "pmids": pmids, "total": len(pmids)}))
        self.enterContext(patch.object(search_strategy.literature, "europepmc_search",
            return_value={"papers": [], "total": 0}))
        ctx = ToolContext(self.store, self.project)
        for extra in ({}, {"exposure_meanings": []}):
            first = search_strategy.search_variant(ctx, {"pubmed_query": "stress AND doxorubicin", "europe_pmc_query": "stress",
                "method": "confirmed concepts", "filters": [], **extra})
            self.assertFalse(first.get("exposure_meanings"))

        receipts = {}
        ctx = ToolContext(self.store, self.project, evidence=receipts)
        shared = {"pubmed_query": "doxorubicin AND cardiac[tiab]", "europe_pmc_query": "doxorubicin AND cardiac"}
        meanings = ["psychosocial stress", "oxidative stress"]

        def add(pubmed_query, europe_query, **extra):
            value = search_strategy.search_variant(ctx, {
                "pubmed_query": pubmed_query, "europe_pmc_query": europe_query, "method": "synonyms", "filters": [], **extra})
            receipt = f"r{len(receipts) + 1}"
            receipts[receipt] = {"id": receipt, "tool": "search_variant", "value": value}
            return receipt

        combined = "(psychosocial stress OR oxidative stress) AND doxorubicin"
        add(combined, combined, exposure_meanings=meanings, meaning_context=shared)
        first_queries = [f'"psychosocial stress" AND ({query})' for query in shared.values()]
        add(first_queries[0], combined)
        add("stress AND adriamycin AND cardiac", "stress AND adriamycin AND cardiac")
        ledger = search_strategy.search_yield(ctx, {})
        self.assertEqual(ledger["variants_remaining"], 3)
        self.assertEqual(ledger["unsearched_meanings"], meanings)
        self.assertEqual(ledger["meaning_searches"], [{"meaning": meaning, "receipt": None} for meaning in meanings])
        gap, = ledger["gaps"]
        self.assertEqual((gap["kind"], gap["meanings"]), ("unsearched_meanings", meanings))

        first_target = add(*first_queries)
        second_target = add(*(f'"oxidative stress" AND ({query})' for query in shared.values()))
        ledger = search_strategy.search_yield(ctx, {})
        self.assertFalse(ledger["gaps"])
        self.assertEqual(ledger["meaning_searches"], [
            {"meaning": meanings[0], "receipt": first_target}, {"meaning": meanings[1], "receipt": second_target}])

        receipts.pop(second_target)
        for query in ("stress AND doxorubicin AND cardiac", "adriamycin AND heart"):
            add(query, query)
        ledger = search_strategy.search_yield(ctx, {})
        self.assertEqual(ledger["unsearched_meanings"], [meanings[1]])
        self.assertEqual(ledger["variants_remaining"], 0)
        self.assertIn("Dedicated searches still needed for oxidative stress.", search_strategy._saturation_note(ledger))

    def test_normalized_and_discarded_meanings_are_screened_before_storage(self):
        protected = "private sample label"
        ai_gateway.save_canaries(self.store.root, self.pid, [protected])
        replay = LiteratureReplay("cardio")
        original = replay.data["responses"]
        invalid = [
            _call("search_variant", "Search the literature.", pubmed_query="stress", europe_pmc_query="stress",
                  method="synonyms", filters=[], exposure_meanings=meanings)
            for meanings in (["private   sample label"], ["acute", "chronic", "oxidative", protected])
        ]
        invalid.append(_call("search_variant", "Search the literature.", pubmed_query="stress", europe_pmc_query="stress",
            method="synonyms", filters=[], exposure_meanings=["psychosocial stress", "oxidative stress"],
            meaning_context={"pubmed_query": protected, "europe_pmc_query": "cardiac"}))
        report = json.loads(original[-1]["output"][0]["content"][0]["text"])
        replay.responses = iter([original[0], *invalid, *original[1:-1], _final({**report, "receipts": ["r8"]})])
        self.enterContext(patch.object(pubmed_review, "_get", replay.pubmed))
        self.enterContext(patch.object(literature_http, "read", replay.europe))
        with ai_gateway.scope(self.store.root, self.pid, "fixture", purposes={evo.PURPOSE}, literature_search=True):
            run = runtime.run_agent(search_strategy.make_spec(), "Search the literature.", {"page": "know"},
                                    project=self.pid, user="fixture", store=self.store, transport=replay.model)
        self.assertEqual(run["status"], "done", run["reason"])
        errors = [s for s in run["steps"] if s["status"] == "error"]
        self.assertEqual([s["tool_error"]["rule"] for s in errors], ["project_canary"] * len(invalid))
        self.assertTrue(all(s["arguments"] == {} for s in errors))
        self.assertNotIn(protected, json.dumps(run))
        self.assertNotIn("private   sample label", json.dumps(run))

    def test_overlap_in_a_truncated_last_query_identifies_a_useful_remaining_variant(self):
        receipts = {}
        for i in range(6):
            query = f"distinct search {i}"
            value = {"pubmed_query": query, "europe_pmc_query": query, "method":"broader terms", "filters":[],
                     "pubmed": [{"pmid": str(n)} for n in range(1, 21)], "europe_pmc": [],
                     "pubmed_hits": 150, "pubmed_returned": 100, "europe_pmc_hits": 0, "europe_pmc_returned": 0,
                     "pmids": [str(n) for n in range(1, 101)]}
            receipts[str(i)] = {"tool": "search_variant", "value": value}
            if 2 <= i < 5:
                ledger = search_strategy.search_yield(ToolContext(self.store, self.project, evidence=receipts), {})
                gap, = ledger["gaps"]
                self.assertEqual(gap["kind"], "capped_retrieval")
                self.assertIn("title phrase", gap["guidance"])
                self.assertEqual(ledger["variants_remaining"], 5 - i)
        ledger = search_strategy.search_yield(ToolContext(self.store, self.project, evidence=receipts), {})
        self.assertEqual((ledger["variant_count"], ledger["unique"], ledger["capped_retrieval"]), (6, 100, True))

    def test_any_coverage_gap_excludes_adequate_from_schema_and_validation(self):
        refs = {f"r{i}": {"id": f"r{i}", "tool": "search_variant", "value": {}} for i in range(1, 4)}
        ledger = {"queries": [{}, {}, {}], "unique": 12, "saturated": True, "capped_retrieval": False,
                  "gaps": [], "variants_remaining": 3}
        refs["r4"] = {"id": "r4", "tool": "search_yield", "value": ledger}
        for kind in (None, "not_saturated", "capped_retrieval", "unsearched_meanings", "small_retrieval"):
            with self.subTest(kind=kind):
                ledger["gaps"] = [{"kind": kind}] if kind else []
                fields = search_strategy.synthesis_schema(search_strategy.make_spec().output_schema, refs)["properties"]
                report = {"adequacy": "adequate", "receipts": ["r4"],
                          "saturation_note": search_strategy.synthesis_evidence(refs)["saturation_note"]}
                self.assertEqual("adequate" in fields["adequacy"]["enum"], kind is None)
                self.assertEqual(bool(search_strategy.validate_final_problems(report, refs)), kind is not None)

    def test_live_search_mistakes_fit_the_turn_budget(self):
        def variant(query, **extra):
            return _call("search_variant", "Search the indexed literature.", pubmed_query=query,
                         europe_pmc_query=query, method="synonyms", filters=[], **extra)

        measure = _call("search_yield", "Measure the retrieved literature.")
        long_meaning = "stress as a " + "psychosocial " * 12 + "factor"
        meanings = [long_meaning, "oxidative stress as an agent", "physical stress", "heat stress"]
        first = variant("stress AND doxorubicin", exposure_meanings=[])
        descriptive = variant("stress AND doxorubicin", exposure_meanings=meanings)
        second = variant("psychosocial AND doxorubicin")
        third = variant("cardiac stress AND doxorubicin")
        # After the first yield the planner may finish with limited coverage, or search its gaps.
        # The final ledger is created automatically on the sixth successful variant.
        cases = {
            "premature yield": ([first, second, measure, third, measure, _final({"ready_for_synthesis": True})], 3, "r5", 1),
            "descriptive meanings": ([descriptive, measure, second, third], 6, "r8", 0),
            "duplicate spelling": ([first, variant(" STRESS AND DOXORUBICIN "), second, third, measure,
                                    _final({"ready_for_synthesis": True})], 3, "r5", 1),
        }
        pmids = [str(i) for i in range(1, 21)]
        self.enterContext(patch.object(search_strategy.literature, "pubmed_search", return_value={
            "papers": [], "pmids": pmids, "total": 200}))
        self.enterContext(patch.object(search_strategy.literature, "europepmc_search", return_value={"papers": [], "total": 0}))
        spec = search_strategy.make_spec()
        for case, (calls, count, latest, errors) in cases.items():
            with self.subTest(case=case):
                note = "The last variant returned more previously retrieved candidates than new candidates. Complete database retrieval was not established for every variant."
                report = {"headline": "Screen the retrieved candidates.", "adequacy": "limited",
                          "reason": "Ranked searches leave coverage gaps.", "saturation_note": note, "receipts": [latest]}
                replies = iter([*calls, _final(report)])
                with ai_gateway.scope(self.store.root, self.pid, "fixture", purposes={evo.PURPOSE}, literature_search=True):
                    run = runtime.run_agent(spec, "Find the evidence.", {"page": "know"}, project=self.pid,
                        user="fixture", store=self.store, transport=lambda *args: next(replies))
                self.assertEqual(run["status"], "done", run["reason"])
                self.assertEqual(run["output"], report)
                self.assertLessEqual(sum(s["tool"] is None for s in run["steps"]), spec.max_steps)
                rejected = sum(s["status"] == "error" for s in run["steps"]) + len(run["validation_errors"])
                self.assertEqual(rejected, errors)
                self.assertLessEqual(rejected, 2)
                variants = [r["value"] for r in run["receipts"] if r["tool"] == "search_variant"]
                self.assertEqual(len(variants), count)
                yield_values = [r["value"] for r in run["receipts"] if r["tool"] == "search_yield"]
                self.assertTrue(all(not value["unsearched_meanings"] for value in yield_values))
                if case == "descriptive meanings":
                    shortened, oxidative, physical = variants[0]["exposure_meanings"]
                    self.assertTrue(long_meaning.startswith(shortened) and len(shortened) <= 120)
                    self.assertEqual([oxidative, physical], meanings[1:3])
                    self.assertEqual([v["target_meaning"] for v in variants[1:4]], [shortened, oxidative, physical])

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
        # A previously completed search can still reach Know with its original note and receipt.
        run_path = runtime.run_path(self.store, self.pid, run["id"])
        legacy = read_json(run_path)
        legacy["version"] = "2"
        legacy["output"]["saturation_note"] = "Later results repeated earlier candidates."
        next(r["value"] for r in legacy["receipts"] if r["tool"] == "search_yield").pop("variant_count")
        write_json(run_path, legacy)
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


class BooleanGroupingTests(unittest.TestCase):
    def test_mixed_and_or_is_bracketed_as_concept_blocks(self):
        g = search_strategy.group_boolean
        # PubMed evaluates left to right; unbracketed, this returned 8,223 records instead of 1,607.
        self.assertEqual(g("SGLT2 inhibitors OR gliflozins AND heart failure with reduced ejection fraction OR HFrEF"),
                         "(SGLT2 inhibitors OR gliflozins) AND (heart failure with reduced ejection fraction OR HFrEF)")
        self.assertEqual(g("A AND B OR C AND D"), "A AND (B OR C) AND D")
        self.assertEqual(g("A OR B NOT C"), "(A OR B) NOT C")
        self.assertEqual(g('"psychosocial stress" AND (doxorubicin OR adriamycin AND heart)'),
                         '"psychosocial stress" AND ((doxorubicin OR adriamycin) AND heart)')

    def test_other_queries_are_returned_unchanged(self):
        g = search_strategy.group_boolean
        for query in ("stress AND doxorubicin AND heart AND mice", "(stress OR anxiety) AND doxorubicin",
                      '("Stress, Psychological"[MeSH Terms] OR stress) AND doxorubicin', "heart failure",
                      '"heart failure OR HFrEF" AND trial', "unbalanced (A OR B AND C", "x AND OR y", "A OR  B"):
            with self.subTest(query=query):
                self.assertEqual(g(query), query)

    def test_search_variant_executes_and_records_the_bracketed_query(self):
        from evolab import lifecycle
        from evolab.agents.contracts import ToolContext
        from tempfile import TemporaryDirectory
        from evolab.storage import Store
        with TemporaryDirectory() as tmp:
            store = Store(tmp)
            project = lifecycle.create(store, "Do SGLT2 inhibitors reduce heart failure events?", "clinical_retrospective")
            project = lifecycle.confirm(store, project["id"], {"fields": {**dict.fromkeys(lifecycle.FIELDS, ""), "outcomes": "events"},
                                                                "query": "sglt2"})
            ctx = ToolContext(store, project)
            with patch.object(search_strategy.literature, "pubmed_search", return_value={"papers": [], "pmids": [], "total": 0}) as pubmed, \
                    patch.object(search_strategy.literature, "europepmc_search", return_value={"papers": [], "total": 0}) as europe:
                value = search_strategy.search_variant(ctx, {"pubmed_query": "SGLT2 OR gliflozins AND HFrEF",
                                                             "europe_pmc_query": "SGLT2 OR gliflozins AND HFrEF",
                                                             "method": "confirmed concepts", "filters": [], "exposure_meanings": []})
        self.assertEqual(pubmed.call_args.args[1]["query"], "(SGLT2 OR gliflozins) AND HFrEF")
        self.assertEqual(europe.call_args.args[1]["query"], "(SGLT2 OR gliflozins) AND HFrEF")
        self.assertEqual(value["pubmed_query"], "(SGLT2 OR gliflozins) AND HFrEF")
