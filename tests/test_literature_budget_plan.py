import unittest

from evolab import literature_budget_plan as plan


def _receipt(variant, *, ids=(), status="complete", capped=False, warnings=None):
    return {**variant, "ids": list(ids), "status": status, "capped": capped, "warnings": warnings or {}}


class LiteratureBudgetPlanTests(unittest.TestCase):
    def setUp(self):
        self.fields = {"population": "people with degenerative lumbar stenosis",
                       "exposure": "endoscopic unilateral laminotomy",
                       "outcomes": "low back pain within 14 days OR postoperative walking"}

    def test_starts_with_mapped_subjects_and_a_more_specific_query(self):
        core, focused = plan.initial(self.fields)
        self.assertEqual(core["concepts"], ["population", "exposure"])
        self.assertIn("(endoscopic unilateral laminotomy)", core["query"])
        self.assertEqual(focused["concepts"], ["population", "exposure", "outcomes"])
        self.assertIn("((low back pain within 14 days) OR (postoperative walking))", focused["query"])

    def test_prose_cleanup_preserves_procedure_indication_and_nested_alternatives(self):
        fields = {"population": "children with spastic diplegia",
                  "exposure": "(ultrasound guided hip injections for the treatment of spastic diplegia) "
                              "OR (radiography guided injections AND local anaesthesia)"}
        original = fields.copy()
        core = plan.initial(fields)[0]
        self.assertIn("(ultrasound guided hip injections) AND (spastic diplegia)", core["query"])
        self.assertIn("OR ((radiography guided injections) AND (local anaesthesia))", core["query"])
        self.assertEqual(fields, original)

    def test_sparse_search_tries_independent_terms_then_different_facets(self):
        first = plan.initial(self.fields)
        result = plan.supplement(self.fields, receipts=[_receipt(query) for query in first])
        self.assertEqual(result["reason"], "empty")
        self.assertEqual(len(first) + len(result["variants"]), plan.MAX_QUERIES)
        independent, outcome = result["variants"]
        self.assertIn("(endoscopic) AND (unilateral) AND (laminotomy)", independent["query"])
        self.assertIn("(low back pain)", outcome["query"])
        self.assertEqual(outcome["concepts"], ["population", "outcomes"])
        self.assertEqual(len({variant["query"] for variant in [*first, *result["variants"]]}), plan.MAX_QUERIES)

    def test_large_overlapping_pool_prioritizes_facet_diversity(self):
        first = plan.initial(self.fields)
        receipts = [_receipt(variant, ids=map(str, range(30)), capped=True) for variant in first]
        result = plan.supplement(self.fields, receipts=receipts)
        self.assertEqual(result["reason"], "capped_overlap")
        self.assertEqual([variant["concepts"] for variant in result["variants"]],
                         [["population", "outcomes"], ["exposure", "outcomes"]])

    def test_exact_queries_are_single_and_verbatim(self):
        explicit = '  "neuroma"[Title]\nNOT retracted publication[pt] '
        only, = plan.initial(self.fields, exact_query=explicit)
        self.assertEqual(only["query"], explicit)
        result = plan.supplement(self.fields, receipts=[_receipt(only)], exact_query=explicit)
        self.assertEqual(result["reason"], "exact_query")
        self.assertEqual(result["variants"], [])
        with self.assertRaises(ValueError):
            plan.initial(self.fields, exact_query=" ")

    def test_canonical_dedup_consumes_existing_receipts_and_caps_repeated_calls(self):
        receipt_list = [_receipt(variant) for variant in plan.initial(self.fields)]
        more = plan.supplement(self.fields, receipts=receipt_list)["variants"]
        variant = {**more[0], "query": "  " + more[0]["query"].upper()}
        receipt_list.append(_receipt(variant, status="failed"))
        next_variants = plan.supplement(self.fields, receipts=receipt_list)["variants"]
        self.assertEqual(next_variants, more[1:])
        receipt_list.append(_receipt(next_variants[0]))
        self.assertEqual(plan.supplement(self.fields, receipts=receipt_list)["variants"], [])

    def test_species_gate_and_numeric_qualifier_survive_adaptation(self):
        fields = {"exposure": "IDH1 (R132H) OR A-485 0.25 µM", "species": "mice",
                  "outcomes": "in vitro growth"}
        first = plan.initial(fields)
        result = plan.supplement(fields, receipts=[_receipt(variant) for variant in first])
        all_queries = [variant["query"] for variant in [*first, *result["variants"]]]
        self.assertTrue(all("(mice)" in query for query in all_queries))
        self.assertIn("((IDH1 R132H) OR (A-485 0.25 μM))", first[0]["query"])
        self.assertEqual(len({query for query in all_queries}), len(all_queries))
        self.assertEqual(result["variants"][0]["query"], "((mice) AND (in vitro growth))")

    def test_empty_question_and_natural_question_fallback(self):
        self.assertEqual(plan.initial({}), [])
        first = plan.initial({}, "Does resistance training improve postural stability?")
        self.assertIn("(resistance training)", first[0]["query"])
        self.assertIn("(postural stability)", first[0]["query"])

    def test_provider_error_or_sufficient_supply_does_not_use_extra_queries(self):
        first = plan.initial(self.fields)
        errored = plan.supplement(self.fields, receipts=[_receipt(variant, status="failed") for variant in first])
        successful = [_receipt(variant, ids=range(n, n + 20)) for n, variant in zip((100, 200), first)]
        adequate = plan.supplement(self.fields, receipts=successful)
        self.assertEqual((errored["reason"], errored["variants"]), ("provider_unavailable", []))
        self.assertEqual((adequate["reason"], adequate["variants"]), ("sufficient", []))


if __name__ == "__main__":
    unittest.main()
