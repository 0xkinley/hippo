from copy import deepcopy
import unittest

from evolab.literature_adaptive import adapt
from evolab.literature_search_plan import plan


def receipt(ids=(), **extra):
    return {"query": "earlier request", "provider": "PubMed", "status": "complete",
            "ids": list(ids), "warnings": {}, "capped": False, **extra}


class AdaptiveLiteratureTests(unittest.TestCase):
    def test_empty_combines_shorter_facets_without_changing_research_question(self):
        fields = {
            "population": "participants who were experiencing severe recurrent tension headaches",
            "exposure": "daily guided relaxation exercises based on a written clinical protocol",
            "outcomes": "duration of headache symptoms measured with a standard symptom diary",
        }
        initial = deepcopy(fields)
        first = {variant["query"] for variant in plan(fields)}
        report = adapt(fields, receipts=[receipt()])
        self.assertEqual((report["reason"], report["signals"]["candidate_count"]), ("empty", 0))
        compact, alternate = report["variants"]
        self.assertEqual(compact["concepts"], ["population", "exposure"])
        self.assertEqual(alternate["concepts"], ["exposure", "outcomes"])
        self.assertIn("guided relaxation exercises", compact["query"])
        self.assertNotIn("written clinical protocol", compact["query"])
        self.assertIn("headache symptoms", alternate["europe_pmc_query"])
        self.assertTrue(all(variant["query"] not in first for variant in report["variants"]))
        self.assertEqual(fields, initial)

    def test_symbols_quantities_and_boolean_alternatives_survive_shortening(self):
        fields = {
            "population": "rats with chronic systemic inflammation",
            "exposure": "selective inhibition of kinase MAPK1 R135H with 0.5 μM OR (low oxygen AND intermittent exercise)",
            "outcomes": "neutrophil count",
        }
        result = adapt(fields, receipts=[receipt([])])
        expression = result["variants"][0]["query"]
        self.assertIn("MAPK1 R135H with 0.5 μM", expression)
        self.assertIn(" OR ", expression)
        self.assertIn("((low oxygen) AND (intermittent exercise))", expression)

    def test_source_counts_use_unique_candidates_and_accept_partial_pages(self):
        report = adapt({"population": "mature chestnut trees", "exposure": "prolonged rainfall"},
                       receipts=[receipt(["1", "2"]), receipt(["2", "3"], provider="Europe PMC",
                                                               status="partial", outcome="candidates",
                                                               warnings=["Later page unavailable"])])
        self.assertEqual(report["reason"], "sparse")
        self.assertEqual(report["signals"]["candidate_count"], 3)
        self.assertEqual(report["signals"]["mean_top_overlap"], .3333)

    def test_overlap_on_top_positions_triggers_recombination(self):
        fields = {"population": "former athletes", "exposure": "balance training", "outcomes": "reaction time"}
        core = [str(i) for i in range(10)]
        first = [*core, *(str(i) for i in range(10, 30))]
        second = [*core, *(str(i) for i in range(30, 50))]
        report = adapt(fields, receipts=[receipt(first, capped=True), receipt(second)])
        self.assertEqual(report["reason"], "capped_overlap")
        self.assertEqual(report["signals"]["mean_top_overlap"], 1)
        self.assertEqual(report["variants"][0]["concepts"], ["exposure", "outcomes"])

    def test_adequate_distinct_results_stop_unless_translation_shows_missing_phrases(self):
        fields = {"population": "ground nesting bees", "exposure": "flowering cover crops", "outcomes": "species richness"}
        receipts = [receipt([str(i) for i in range(30)], warnings={"phrasesignored": ["with"]})]
        report = adapt(fields, receipts=receipts)
        self.assertEqual((report["reason"], report["variants"]), ("sufficient", []))
        receipts[0]["warnings"]["quotedphrasesnotfound"] = ["flowering cover crops"]
        report = adapt(fields, receipts=receipts)
        self.assertEqual(report["reason"], "phrase_translation")
        self.assertEqual(report["signals"]["phrase_warning_queries"], 1)
        self.assertTrue(report["variants"])

    def test_provider_failure_and_exact_syntax_do_not_trigger_rewrites(self):
        fields = {"population": "community-dwelling adults", "exposure": "outdoor recreation"}
        for replies in ((), [receipt(status="failed")], [receipt(status="partial", outcome="undetermined")]):
            with self.subTest(replies=replies):
                report = adapt(fields, receipts=replies)
                self.assertEqual((report["reason"], report["variants"]), ("provider_unavailable", []))
        report = adapt(fields, exact_query='"a phrase"[MeSH Terms]', receipts=[receipt()])
        self.assertEqual((report["reason"], report["variants"]), ("exact_query", []))

    def test_query_budget_and_per_provider_deduplication(self):
        fields = {"population": "helmets", "exposure": "impact", "outcomes": "acceleration"}
        first = adapt(fields, receipts=[receipt([])], limit=1)
        variant, = first["variants"]
        rerun = adapt(fields, receipts=[receipt([], provider="Europe PMC", query=variant["europe_pmc_query"])], limit=1)
        self.assertEqual(rerun["variants"][0]["query"], variant["query"])
        self.assertIsNone(rerun["variants"][0]["europe_pmc_query"])
        rerun = adapt(fields, receipts=[receipt([], query=variant["query"])], limit=1)
        self.assertNotIn(variant["query"], [item["query"] for item in rerun["variants"]])
        self.assertEqual(adapt(fields, receipts=[receipt([])], limit=0)["variants"], [])
        for limit in (-1, 3, True):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                adapt(fields, receipts=[receipt([])], limit=limit)

    def test_single_subject_anchors_are_reserved_for_very_sparse_results(self):
        fields = {"population": "early succession forests", "exposure": "recurrent landslides"}
        self.assertEqual(adapt(fields, receipts=[receipt(["1", "2", "3", "4", "5"])])["variants"], [])
        variants = adapt(fields, receipts=[receipt(["1"])])["variants"]
        self.assertEqual([variant["concepts"] for variant in variants], [["population"], ["exposure"]])


if __name__ == "__main__":
    unittest.main()
