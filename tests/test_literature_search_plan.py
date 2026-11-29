import unittest

from evolab.literature_search_plan import plan


class LiteratureSearchPlanTests(unittest.TestCase):
    def test_broad_and_focused_concepts_preserve_original_criteria(self):
        fields = {
            "population": "patients aged 45 to 60 admitted with community-acquired pneumonia",
            "exposure": "administration of a corticosteroid",
            "outcomes": "reduced rehospitalisation within 14 days after treatment",
            "comparison": "standard care",
            "time_frame": "14 days",
        }
        original = fields.copy()
        strategies = {item["name"]: item for item in plan(fields)}
        self.assertEqual(set(strategies), {"core", "focused", "outcome", "text"})
        self.assertEqual(strategies["core"]["concepts"], ["population", "exposure"])
        self.assertIn("(community-acquired pneumonia)", strategies["core"]["query"])
        self.assertIn("(corticosteroid)", strategies["core"]["query"])
        self.assertIn("(rehospitalisation) OR (rehospitalization)", strategies["outcome"]["query"])
        self.assertIn("14 days", strategies["focused"]["query"])
        self.assertNotIn("14 days", strategies["outcome"]["query"])
        self.assertNotIn("45", strategies["core"]["query"])
        self.assertEqual(fields, original)

    def test_grouped_alternatives_are_compiled_for_each_provider(self):
        strategies = plan({"population": "preterm newborns", "exposure": "caffeine OR (aminophylline AND oxygen)"})
        core, direct = strategies
        self.assertEqual(core["query"], "((preterm newborns) AND ((caffeine) OR ((aminophylline) AND (oxygen))))")
        self.assertEqual(core["europe_pmc_query"], '("preterm newborns" AND ("caffeine" OR ("aminophylline" AND "oxygen")))')
        self.assertIn('"caffeine"[Title/Abstract]', direct["query"])
        self.assertNotIn("[Title/Abstract]", direct["europe_pmc_query"])

    def test_gene_variant_and_concentration_survive(self):
        fields = {"population": "49-year-old male with malignant glioma", "exposure": "IDH1 (R132H) OR A-485 0.25 µM"}
        query = plan(fields)[0]["query"]
        self.assertIn("(IDH1 R132H)", query)
        self.assertIn("(A-485 0.25 μM)", query)
        self.assertIn("(malignant glioma)", query)
        self.assertNotIn("49-year", query)

    def test_numeric_measurement_and_protocol_timing_are_handled_separately(self):
        fields = {
            "population": "adults with insomnia",
            "exposure": "morning exercise within a 24-hour period",
            "outcomes": "48-hour continuous actigraphy between 6 and 8 weeks",
        }
        strategies = {item["name"]: item for item in plan(fields)}
        self.assertIn("(morning exercise)", strategies["core"]["query"])
        self.assertIn("(48-hour continuous actigraphy)", strategies["outcome"]["query"])
        self.assertIn("48-hour continuous actigraphy between 6 and 8 weeks", strategies["focused"]["query"])
        self.assertIn("morning exercise within a 24-hour period", strategies["focused"]["query"])

    def test_expands_only_acronyms_explicitly_defined_in_input(self):
        fields = {"exposure": "optical coherence tomography (OCT)", "outcomes": "retinal thickness"}
        query = plan(fields)[0]["query"]
        self.assertIn("((optical coherence tomography) OR (OCT))", query)
        self.assertIn("retinal thickness", query)

    def test_identical_variants_are_coalesced(self):
        self.assertEqual([r["name"] for r in plan({"exposure": "atrial fibrillation"})], ["core", "text"])
        self.assertEqual(plan({}), [])

    def test_comparator_contributes_when_outcome_is_unspecified(self):
        variants = {r["name"]: r for r in plan({"exposure": "guided imagery", "comparison": "breathing exercises"})}
        self.assertEqual(variants["comparison"]["concepts"], ["exposure", "comparison"])

    def test_explicit_queries_are_preserved_and_not_translated(self):
        query = '("memory"[Title]) AND (2024[dp]) NOT (animals[mh])'
        result, = plan({"population": "patients"}, exact_query=query)
        self.assertEqual(result["query"], query)
        self.assertIsNone(result["europe_pmc_query"])
        with self.assertRaises(ValueError):
            plan({}, exact_query=" ")

    def test_natural_question_is_a_fallback_when_fields_are_absent(self):
        strategies = plan({}, "Does resistance training improve postural stability?")
        self.assertIn("(resistance training)", strategies[0]["query"])
        self.assertIn("(postural stability)", strategies[0]["query"])


if __name__ == "__main__":
    unittest.main()
