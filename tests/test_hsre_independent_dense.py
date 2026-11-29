from unittest import TestCase

from scripts.eval_hsre_independent_dense import _plain_reformulation, _pmid, _score_group


def receipt(ranked, displayed):
    return {"ranked": ranked, "delivered": displayed, "seconds": 0.01, "query_truncated": False}


class IndependentDenseEvaluationTests(TestCase):
    def test_crosswalk_uses_public_pubmed_url_not_corpus_id(self):
        def document(url):
            return {"_id": "MED-9999", "metadata": {"url": url}}

        self.assertEqual(_pmid(document("http://www.ncbi.nlm.nih.gov/pubmed/456")), "456")
        self.assertEqual(_pmid(document("http://www.ncbi.nlm.nih.gov/pubmed/456%20")), "456")
        self.assertEqual(_pmid(document("https://pubmed.ncbi.nlm.nih.gov/789/")), "789")
        self.assertIsNone(_pmid(document("http://www.ncbi.nlm.nih.gov/pmc/articles/PMC12/")))
        self.assertIsNone(_pmid(document("https://different.example/pubmed/456")))

    def test_generic_compaction_preserves_negation_comparison_and_quantities(self):
        self.assertEqual(
            _plain_reformulation("Does the supplement not decrease blood pressure versus 20 mg of placebo?"),
            "supplement not decrease blood pressure versus 20 mg of placebo",
        )
        self.assertEqual(_plain_reformulation("Can it be taken if patients can't take CAN-2?"),
                         "it be taken if patients can't take CAN-2")

    def test_separates_display_from_pool_and_in_corpus_from_global_recall(self):
        rows = [{"id": "case", "family": "case", "arms": {
            "bm25": receipt(["lexical", "shared"], ["lexical"]),
            "medcpt_question": receipt(["shared", "dense"], ["shared", "dense"]),
        }}]
        result = _score_group(rows, {"case": {"2": 3, "3": 3, "4": 3}}, {"1", "2", "3"},
                              {"lexical": "1", "shared": "2", "dense": "3"}, official=False)
        self.assertEqual(result["coverage"]["available_reference_pairs"], 2)
        lexical, dense = (result["arms"][name] for name in ("bm25", "medcpt_question"))
        self.assertEqual((lexical["full"]["delivered_hits"], lexical["full"]["pool_hits"]), (0, 1))
        self.assertAlmostEqual(dense["full"]["macro_recall"]["100"], 2 / 3)
        self.assertEqual(dense["within_corpus"]["macro_recall"]["100"], 1)
        additions = dense["incremental_vs_bm25"]
        self.assertEqual(additions["page_vs_page"]["distinct_references"], 2)
        self.assertEqual(additions["page_vs_full_pool"]["distinct_references"], 1)

    def test_missing_corpus_references_are_not_scored_as_within_corpus_misses(self):
        rows = [{"id": "case", "family": "case", "arms": {
            "bm25": receipt(["published-corpus-id"], ["published-corpus-id"]),
        }}]
        result = _score_group(rows, {"case": {"reference-not-in-corpus": 2}}, {"published-corpus-id"},
                              {}, official=True)
        lexical = result["arms"]["bm25"]
        self.assertEqual(lexical["full"]["delivered_hits"], 0)
        self.assertIsNone(lexical["within_corpus"])
        self.assertEqual(result["coverage"]["available_reference_pairs"], 0)
