from unittest import TestCase

from evolab import hsre_scientific_ranking as ranking
from evolab import literature_discovery, literature_first_page, literature_intent
from scripts import diagnose_hsre_ranking as diagnosis


QUESTION = "Does oral iron relieve fatigue in iron-deficient adults?"
POOL = ["a", "b", "c", "d"]
RECEIPTS = [
    {"status": "complete", "ids": ["a", "b", "c"], "query": "first query"},
    {"status": "complete", "ids": ["d", "b"], "query": "second query"},
]
RECORDS = {
    "a": {"title": "Results of 10 cohorts", "abstract": ["Background and conclusion."]},
    "b": {"title": "Fatigue, iron deficiency and healthy adults"},
    "c": {"title": "Oral iron for fatigue in iron-deficient adults", "abstract": "An intervention trial."},
}


class FixedRankingTests(TestCase):
    def test_source_rank_uses_best_local_position_and_route_ties(self):
        self.assertEqual(ranking.source_rank(POOL, RECEIPTS), ["a", "d", "b", "c"])

    def test_rrf_reuses_provider_reciprocal_rank(self):
        expected = literature_discovery.merge_ranked(RECEIPTS, base_ids=POOL)
        self.assertEqual(ranking.deterministic_rank("rrf", QUESTION, POOL, RECEIPTS, RECORDS), expected)
        self.assertEqual(expected[0], "b")

    def test_bm25_needs_no_labels_and_prefers_specific_text(self):
        scores = ranking.bm25_scores(QUESTION, POOL, RECORDS)
        self.assertGreater(scores["c"], scores["b"])
        self.assertGreater(scores["b"], scores["a"])
        self.assertEqual(scores["d"], 0)

    def test_all_rankers_keep_same_pool_and_leave_excluded_tail_ordered(self):
        for method in ranking.METHODS:
            with self.subTest(method):
                ranked = ranking.deterministic_rank(method, QUESTION, POOL, RECEIPTS, RECORDS,
                                                    depth=2, prefix=["b", "c", "a", "d"])
                self.assertEqual(set(ranked[:2]), {"b", "c"})
                self.assertEqual(ranked[2:], ["a", "d"])
                self.assertCountEqual(ranked, POOL)

    def test_replacement_rejects_candidate_drop_and_add(self):
        for order in (["a"], ["a", "c"], ["a", "invalid"]):
            with self.subTest(order):
                with self.assertRaises(ValueError):
                    ranking.replace_prefix(POOL, ["a", "b"], order)
        with self.assertRaises(ValueError):
            ranking.shortlist(POOL, prefix=["a", "not_retrieved"])

    def test_legacy_wrapper_reproduces_native_rank_and_shortlist_limit(self):
        pool = [str(i) for i in range(40)]
        metadata = {identifier: {"title": f"Result {identifier}"} for identifier in pool}
        metadata["39"] = {"title": QUESTION}
        intent = {**literature_intent.interpret(QUESTION), "question": QUESTION}
        expected = literature_first_page.rank(pool, metadata, intent, ())
        self.assertEqual(ranking.deterministic_rank("legacy", QUESTION, pool, [], metadata), expected)
        self.assertEqual(expected[-1], "39")

    def test_missing_metadata_does_not_backfill_delivered_slots(self):
        self.assertEqual(ranking.displayed_ids(["d", "a", "b", "c"], RECORDS, limit=2), ["a"])

    def test_failure_diagnostic_separates_unrankable_from_bad_rank(self):
        paper = {"archived_metadata_rank": 12, "rrf_rank": 9, "in_archived_reranker_subset": True,
                 "hydrated_title_available": True}
        self.assertEqual(diagnosis._failure(paper), "demoted_by_metadata_reranking")
        self.assertEqual(diagnosis._failure({**paper, "archived_metadata_rank": 10}), "delivery_metadata")
        self.assertEqual(diagnosis._failure({**paper, "in_archived_reranker_subset": False}),
                         "outside_candidate_shortlist")

    def test_signal_breakdown_totals_match_legacy_scoring(self):
        signals = ranking.legacy_signals(QUESTION, "b", 1, RECORDS["b"], RECEIPTS)
        self.assertAlmostEqual(signals["score"], signals["relevance"] + signals["rrf_position_prior"]
                               + signals["provider_support"])
        self.assertIn("population", signals["roles"])
