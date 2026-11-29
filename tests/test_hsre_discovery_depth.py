import json
from unittest import TestCase

from scripts import eval_hsre_discovery_depth as diagnostic


class DiscoveryDepthTests(TestCase):
    def test_retrieval_reuses_frozen_query_order_and_depth(self):
        route = {"query": "a known query", "requested_depth": diagnostic.ALLOWED_DIAGNOSTIC_DEPTH,
                 "original_ids": ["10", "12"],
                 "original_translation": "a known translation"}
        calls = []

        def get(endpoint, **params):
            calls.append((endpoint, params))
            return json.dumps({"esearchresult": {"count": 3, "idlist": ["10", "12", "20"],
                                                 "querytranslation": "a known translation"}})

        tested = diagnostic._retrieve(route, get)
        self.assertEqual(calls, [("esearch.fcgi", {"term": route["query"], "sort": "relevance",
                                                 "retmode": "json", "retmax": 9999})])
        self.assertTrue(tested["exact_original_prefix"])
        self.assertEqual(diagnostic._score_route(tested, {"20"}), [
            {"id": "20", "current_source_rank": 3, "classification": "below_stable_original_prefix"}
        ])

    def test_provider_drift_is_not_attributed_to_an_archived_cap(self):
        receipt = {"original_ids": ["10", "12"], "exact_original_prefix": False,
                   "translation_unchanged": True, "retrieved": {"ids": ["20", "12", "30"]}}
        hits = diagnostic._score_route(receipt, {"20", "30"})
        self.assertEqual([hit["classification"] for hit in hits], [
            "within_current_prefix_provider_drift", "below_current_prefix_with_provider_drift"
        ])

    def test_only_original_rows_with_successful_capped_pubmed_routes_are_selected(self):
        selected = {"status": "complete", "capped": True, "provider": "PubMed"}
        row = {"id": "test-case", "form": "original", "answer": {"pubmed_queries": [
            {**selected, "status": "failed"}, selected, {**selected, "capped": False},
        ]}}
        self.assertEqual(list(diagnostic._available({"cases": [row, {**row, "form": "paraphrase"}]})),
                         [(row, 2, selected)])
