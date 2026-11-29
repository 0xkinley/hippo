from unittest import TestCase
from unittest.mock import patch

from scripts import eval_hsre_hybrid_replay as replay


class HybridReplayTests(TestCase):
    def test_canonical_duplicates_fuse_and_native_ids_stay_separate(self):
        pubmed = [str(identifier) for identifier in range(1, 103)]
        dense, fused = replay._channels(pubmed, ["a", "b", "c", "d"], {"a": "2", "b": "2", "c": "201"})
        self.assertEqual(dense, ["2", "201", "nfcorpus:d"])
        self.assertEqual(fused[0], "2")
        self.assertEqual(set(fused), set(pubmed + dense))
        self.assertEqual(fused[-2:], ["101", "102"])

    def test_partial_metadata_keeps_ranked_id_proxy_separate(self):
        label = {"references": [{"pmid": "2", "relevance": 3}]}
        with patch.object(replay.literature_first_page, "rank") as rank:
            result = replay._rank_proxy(["1", "2"], {"1": {"title": "A"}}, label, {}, [])
        rank.assert_not_called()
        self.assertEqual(result["rrf_first_ten_scores"]["recall"], 1)
        self.assertEqual(result["available_record_ids_in_rrf_first_ten"], ["1"])
        self.assertIsNone(result["complete_metadata_rerank_ids"])

    def test_complete_metadata_runs_existing_ranker_on_same_pool(self):
        ids = ["1", "2"]
        label = {"references": [{"pmid": "2", "relevance": 3}]}
        papers = {"1": {"title": "A"}, "2": {"title": "B"}}
        intent = {"question": "B"}
        receipts = [{"ids": ids, "status": "complete"}]
        with patch.object(replay.literature_first_page, "rank", return_value=["2", "1"]) as rank:
            result = replay._rank_proxy(ids, papers, label, intent, receipts)
        rank.assert_called_once_with(ids, papers, intent, receipts)
        self.assertEqual(result["ranked_ids"], ids)
        self.assertEqual(result["complete_metadata_rerank_first_ten_scores"]["reference_ranks"]["2"], 1)
