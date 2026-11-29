import json
import os
from contextvars import ContextVar
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from evolab import hsre_direct_planning as planning, hsre_independent_discovery as independent


QUESTION = "In adults with asthma, does sitting upright change respiratory symptoms compared with reclining?"


def route(name):
    return {"name": name, "query": name, "europe_pmc_query": name}


def direct_plan(_):
    return {"status": "ready", "routes": [route(name) for name in ("a", "b", "c", "d")]}


def provider(endpoint, **params):
    if endpoint == "esearch.fcgi":
        return json.dumps({"esearchresult": {"count": 1, "idlist": ["42"]}})
    rows = [f"<PubmedArticle><MedlineCitation><PMID>{identifier}</PMID><Article>"
            f"<ArticleTitle>Article {identifier}</ArticleTitle></Article></MedlineCitation></PubmedArticle>"
            for identifier in params["id"].split(",")]
    return "<PubmedArticleSet>" + "".join(rows) + "</PubmedArticleSet>"


class DirectPlanningTests(TestCase):
    def setUp(self):
        config = patch.dict(os.environ, {"EVOLAB_AI_PROVIDER": "openai"}, clear=True)
        config.start()
        self.addCleanup(config.stop)
        self.payload = None
        self.draft = {
            "concepts": [{"term": "esophageal neuromuscular function", "alternatives": ["motility"]},
                         {"term": "reflux", "alternatives": []}],
            "strategies": [{"groups": [1, 2], "combine": "all", "scope": "title_abstract", "rationale": "Focus results."},
                           {"groups": [1, 2], "combine": "any", "scope": "mapped", "rationale": "Spread candidates."}],
            "reformulation": "What is the relationship between esophageal motility and reflux?",
            "unresolved_criteria": ["Patient group is unspecified."],
        }

    def send(self, method, url, payload, timeout):
        self.payload = payload
        return {"status": "completed", "model": "test-search-planner", "output": [
            {"type": "message", "content": [{"type": "output_text", "text": json.dumps(self.draft)}]}]}

    def test_plan_uses_original_question_and_deterministic_provider_syntax(self):
        question = self.draft["reformulation"]
        result = planning.plan_routes(question, send=self.send)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["model"], "test-search-planner")
        self.assertEqual([route["name"] for route in result["routes"]], ["direct_1", "direct_2"])
        self.assertIn('"reflux"[Title/Abstract]', result["routes"][0]["query"])
        self.assertIn(") AND ", result["routes"][0]["query"])
        self.assertTrue(result["routes"][0]["europe_pmc_query"].startswith("TITLE_ABS:"))
        self.assertNotIn("Title/Abstract", result["routes"][1]["query"])
        self.assertIn(") OR ", result["routes"][1]["query"])
        self.assertIn(question, self.payload["input"])
        self.assertFalse(self.payload["store"])

    def test_identifiers_and_provider_syntax_cannot_become_terms(self):
        self.draft["concepts"][0] = {"term": "PMID 87654321", "alternatives": ["a) OR b[tiab]", "10.5555/test"]}
        result = planning.plan_routes(QUESTION, send=self.send)
        self.assertEqual(result["status"], "invalid")
        self.assertFalse(result["routes"])

    def test_long_optional_prose_does_not_discard_valid_search_routes(self):
        self.draft["reformulation"] = "Overlong reformulation. " * 30
        self.draft["strategies"][0]["rationale"] = "Oversized explanation. " * 30
        result = planning.plan_routes(QUESTION, send=self.send)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(len(result["routes"]), 2)
        self.assertEqual(result["reformulation"], QUESTION)
        self.assertLessEqual(len(result["routes"][0]["rationale"]), 200)

    def test_invalid_references_and_order_only_duplicate_routes_are_skipped(self):
        first = self.draft["strategies"][0]
        self.draft["strategies"] = [first, {**first, "groups": [2, 1]}, {**first, "groups": [1, 8]}]
        result = planning.plan_routes(QUESTION, send=self.send)
        self.assertEqual(len(result["routes"]), 1)
        self.assertEqual(result["skipped_routes"], 2)

    def test_schema_error_and_provider_unavailability_have_distinct_statuses(self):
        del self.draft["concepts"]
        self.assertEqual(planning.plan_routes(QUESTION, send=self.send)["reason"], "invalid_planner_output")
        with patch.object(planning.ai_gateway, "complete", side_effect=OSError):
            self.assertEqual(planning.plan_routes(QUESTION)["status"], "unavailable")


class IndependentDiscoveryTests(TestCase):
    def search(self, **options):
        return independent.search_question(QUESTION, **{"planner": direct_plan, "get": provider,
                                                          "pace": lambda _: None, **options})

    def test_rejected_graph_never_blocks_pubmed_and_is_reported(self):
        def reject(_):
            return {"status": "rejected", "reason": "bad_relationship"}

        result = self.search(interpret=reject)
        self.assertEqual(result["outcome"], "candidates")
        self.assertEqual(result["first_page"][0]["id"], "42")
        self.assertEqual(result["interpretation"]["reason"], "bad_relationship")
        self.assertIn({"source": "interpretation", "status": "rejected"}, result["limitations"])

    def test_timed_out_graph_does_not_block_first_page_or_later_queries(self):
        waiting, release = Event(), Event()
        pages = []

        def interpret(_):
            waiting.set()
            release.wait(2)
            return {"status": "ready", "graph": {"original_wording": QUESTION}}

        try:
            result = self.search(interpret=interpret, graph_wait_seconds=0.01,
                                 graph_routes=lambda graph: [route("graph")], on_first_page=pages.append)
            self.assertTrue(waiting.is_set())
            self.assertEqual(pages[0]["first_page"][0]["id"], "42")
            self.assertEqual(result["interpretation"]["status"], "timeout")
            self.assertEqual(result["pubmed_search_calls"], 4)
            self.assertEqual(result["graph_strategy"], "not_used")
        finally:
            release.set()

    def test_verified_portion_of_partial_graph_replaces_later_slot_and_preserves_uncertainty(self):
        raw = {"status": "incomplete", "graph": {"original_wording": QUESTION},
               "unresolved_criteria": [{"state": "ambiguous", "kind": "constraint", "index": 1}]}
        result = self.search(interpret=lambda _: raw, graph_routes=lambda _: [route("graph")], graph_wait_seconds=.2)
        self.assertEqual(result["pubmed_search_calls"], 4)
        self.assertEqual([query["query"] for query in result["pubmed_queries"]], ["a", "b", "graph", "c"])
        self.assertEqual(result["unresolved_criteria"], raw["unresolved_criteria"])
        self.assertEqual(result["interpretation"]["status"], "incomplete")
        self.assertIn("graph", [event["strategy_source"] for event in result["records"]["42"]["discoveries"]])

    def test_invalid_graph_expansion_does_not_spend_an_extra_slot(self):
        def compile_graph(_):
            raise ValueError("Invalid component reference")

        result = self.search(interpret=lambda _: {"status": "incomplete", "graph": {"original_wording": QUESTION}},
                             graph_routes=compile_graph, graph_wait_seconds=.2)
        self.assertEqual([query["query"] for query in result["pubmed_queries"]], ["a", "b", "c", "d"])
        self.assertEqual(result["graph_strategy"], "invalid")

    def test_graph_for_different_question_cannot_expand(self):
        compiler = self.fail
        result = self.search(interpret=lambda _: {"status": "ready", "graph": {"original_wording": "Another question"}},
                             graph_routes=compiler, graph_wait_seconds=.2)
        self.assertEqual(result["interpretation"]["reason"], "inconsistent_original_question")
        self.assertEqual(result["pubmed_search_calls"], 4)

    def test_unavailable_and_malformed_plans_use_deterministic_question_only_fallback(self):
        lexical = self.search(planner=None)
        for plan in ({"status": "unavailable", "routes": []}, {"status": "ready", "routes": "malformed"}):
            with self.subTest(plan=plan):
                result = self.search(planner=lambda _: plan)
                self.assertTrue(result["used_lexical_fallback"])
                self.assertEqual([query["query"] for query in result["pubmed_queries"]],
                                 [query["query"] for query in lexical["pubmed_queries"]])
                self.assertEqual(result["first_page"], lexical["first_page"])
                self.assertNotEqual(result["planning"]["status"], "ready")

    def test_dense_delivers_before_planner_and_has_original_question_and_context(self):
        delivered = Event()
        marker = ContextVar("test_request_scope")
        marker.set("fixture")
        pages = []

        def pending_planner(_):
            self.assertTrue(delivered.wait(2))
            return {"status": "unavailable", "routes": []}

        def dense(question):
            self.assertEqual(question, QUESTION)
            self.assertEqual(marker.get(), "fixture")
            return {"ids": ["PMC42"], "candidates": [{"id": "PMC42", "title": "A dense result"}]}

        def first_page(page):
            pages.append(page)
            delivered.set()

        result = self.search(planner=pending_planner, dense=dense, on_first_page=first_page)
        self.assertEqual(pages[0]["first_page"][0]["id"], "PMC42")
        self.assertTrue(result["used_lexical_fallback"])
        self.assertIn("PMC42", {paper["id"] for paper in result["first_page"]})

    def test_individual_provider_failure_does_not_disable_remaining_sources(self):
        def partial_provider(endpoint, **params):
            if endpoint == "esearch.fcgi" and params["term"] == "a":
                raise OSError
            return provider(endpoint, **params)

        with patch.object(independent.literature_europe_pmc, "search", side_effect=OSError):
            result = self.search(europe=True, get=partial_provider)
        self.assertEqual(result["first_page"][0]["id"], "42")
        self.assertEqual(result["pubmed_search_calls"], 4)
        self.assertEqual(result["pubmed_queries"][0]["status"], "failed")
        self.assertEqual(result["europe"]["status"], "failed")
