import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from evolab import ai_gateway, lifecycle, literature_http, pubmed_review
from evolab.agents import evo, runtime, search_strategy
from evolab.storage import Store
from scripts.eval_extraction import _call, _final
from scripts.eval_search_strategy import LiteratureReplay, core_studies


class AmbiguousSearchReplayTests(unittest.TestCase):
    def replay(self, *, question, study_type, meanings, context, title_map, matches, unavailable=None):
        fields = ("pubmed_query", "europe_pmc_query")
        opening = {field: f'({" OR ".join(meanings)}) AND ({context[field]})' for field in fields}
        focused = [
            {field: f'"{meaning}" AND ({context[field]})' for field in fields}
            for meaning in meanings
        ]
        literature = LiteratureReplay("cardio")
        literature.data = {"display_titles": title_map, "retrieval": {}}
        variants_to_run = [opening, *focused, *([context] if unavailable else [])]
        for pair, pmids in zip(variants_to_run, matches, strict=True):
            for field, database in zip(fields, ("pubmed", "europe_pmc")):
                literature.data["retrieval"].setdefault(pair[field], {})[database] = pmids

        queries = {field: [] for field in fields}

        def pubmed(endpoint, **params):
            if endpoint == "esearch.fcgi":
                queries["pubmed_query"].append(params["term"])
            return literature.pubmed(endpoint, **params)

        def europe_pmc(url):
            query = parse_qs(urlsplit(url).query)["query"][0]
            queries["europe_pmc_query"].append(query)
            if unavailable and query == focused[meanings.index(unavailable)]["europe_pmc_query"]:
                raise OSError("Fixture for an unavailable Europe PMC response")
            return literature.europe(url)

        replies = [
            _call("get_project", "Read the confirmed question.", section="overview"),
            _call("search_variant", "Search both interpretations of the question.", **opening, filters=[],
                  method="confirmed concepts", exposure_meanings=meanings, meaning_context=context),
        ]
        note = "The last variant returned more previously retrieved candidates than new candidates."
        if unavailable:
            replies.append(_call("search_variant", "Try the shared concepts in a broader search.", **context,
                                 filters=[], method="broader exposure"))
            note += f" Dedicated searches still needed for {unavailable}."
        replies.extend([
            _call("search_yield", "Summarise the completed searches."),
            _final({"ready_for_synthesis": True}),
            _final({"headline": "Review the matching studies.", "adequacy": "limited",
                    "reason": "The candidate set still needs screening.", "saturation_note": note,
                    "receipts": ["r6" if unavailable else "r5"]}),
        ])
        responses = iter(replies)
        store = Store(self.enterContext(tempfile.TemporaryDirectory()))
        project = lifecycle.create(store, question, study_type)
        ask = {**dict.fromkeys(lifecycle.FIELDS, ""), "outcomes": question}
        lifecycle.confirm(store, project["id"], {"fields": ask, "query": question})
        spec = search_strategy.make_spec()
        with patch.dict(os.environ, {"EVOLAB_AI_PROVIDER": "openai"}, clear=True), \
                patch.object(pubmed_review, "_get", pubmed), patch.object(literature_http, "read", europe_pmc), \
                ai_gateway.scope(store.root, project["id"], "fixture", purposes={evo.PURPOSE}, literature_search=True):
            run = runtime.run_agent(spec, "Find the evidence.", {"page": "know"}, project=project["id"],
                                    user="fixture", store=store, transport=lambda *args: next(responses))

        self.assertEqual(run["status"], "done", run["reason"])
        model_steps = [step for step in run["steps"] if step["tool"] is None]
        tool_steps = [step for step in run["steps"] if step["tool"] is not None]
        self.assertEqual(len(model_steps), len(replies))
        self.assertLessEqual(len(model_steps), spec.max_steps)
        self.assertLessEqual(len(tool_steps), spec.max_tool_calls)
        self.assertFalse(run["validation_errors"])
        self.assertEqual([step["tool"] for step in tool_steps if step["status"] == "error"],
                         ["search_variant"] if unavailable else [])
        self.assertEqual(queries, {field: [pair[field] for pair in variants_to_run] for field in fields})

        variants = [receipt for receipt in run["receipts"] if receipt["tool"] == "search_variant"]
        self.assertEqual(len(variants), 3)
        self.assertIsNone(variants[0]["value"].get("target_meaning"))
        focused_receipts = {receipt["value"]["target_meaning"]: receipt["id"]
                            for receipt in variants if receipt["value"].get("target_meaning")}
        self.assertEqual(list(focused_receipts), [meaning for meaning in meanings if meaning != unavailable])
        ledger = run["receipts"][-1]["value"]
        self.assertEqual(ledger["meaning_searches"], [
            {"meaning": meaning, "receipt": focused_receipts.get(meaning)} for meaning in meanings
        ])
        self.assertEqual(ledger["unsearched_meanings"], [unavailable] if unavailable else [])
        return ledger, variants

    def test_cardio_retrieves_both_core_studies_with_separate_meaning_searches(self):
        cases = Path(__file__).resolve().parents[1] / "evals/agents/search-strategist.json"
        cardio = next(case for case in json.loads(cases.read_text()) if case["case"] == "search-cardio")
        shared_query = "(doxorubicin OR adriamycin) AND (heart OR cardiovascular) AND (mice OR mouse)"
        ledger, variants = self.replay(question=cardio["question"], study_type=cardio["study_type"],
            meanings=["psychosocial stress", "oxidative stress"],
            context={"pubmed_query": shared_query, "europe_pmc_query": shared_query},
            title_map={"42977987": "Doxorubicin and stress in mice", "35942624": "Cardiovascular response to psychosocial stress"},
            matches=[["42977987"], ["35942624"], ["42977987"]])
        self.assertNotIn("35942624", variants[0]["value"]["pmids"])
        self.assertIn("35942624", variants[1]["value"]["pmids"])
        self.assertTrue(all(study & set(ledger["pmids"]) for study in core_studies(cardio)))

    def test_same_search_flow_handles_an_ambiguous_outcome(self):
        ledger, _ = self.replay(question="How does immunotherapy affect response in adults?",
            study_type="clinical_retrospective", meanings=["tumor response", "immune response"],
            context={"pubmed_query": "immunotherapy AND (adult OR adults)", "europe_pmc_query": "immunotherapy AND adults"},
            title_map={"451": "Immune response after immunotherapy", "452": "Tumor response after immunotherapy"},
            matches=[["451"], ["452"], ["451"]])
        self.assertEqual(ledger["pmids"], ["451", "452"])

    def test_a_failed_database_lookup_leaves_the_meaning_unchecked(self):
        ledger, _ = self.replay(question="Which studies assessed stress and doxorubicin effects on the heart in mice?",
            study_type="lab_animal", meanings=["psychosocial stress", "oxidative stress"],
            context={"pubmed_query": "doxorubicin AND heart AND mice", "europe_pmc_query": "doxorubicin AND heart AND mice"},
            title_map={"42977987": "Doxorubicin and stress in mice", "35942624": "Cardiovascular response to psychosocial stress"},
            matches=[["42977987"], ["35942624"], ["42977987"], ["42977987"]], unavailable="psychosocial stress")
        self.assertIn("unsearched_meanings", {gap["kind"] for gap in ledger["gaps"]})
        self.assertEqual(ledger["pmids"], ["42977987"])
