from unittest import TestCase
from unittest.mock import Mock, patch

from evolab import openai_review, screening


class ScreeningTopicTests(TestCase):
    def screen(self, title, abstract, *, exposure="", outcomes="", species="", quote="",
               question="Does the intervention change clinical outcomes?", status="included"):
        record = {"title": title, "abstract": [abstract], "pmid": "1", "digest": "screening-fixture"}
        answer = {"status": status, "design": "randomized trial", "population": "human",
                  "reason": "Compared the intervention with usual care.", "species_quote": quote}
        concepts = {"exposure": exposure, "outcomes": outcomes}

        def ask(parts, schema, send, *, instructions, **kwargs):
            self.assertEqual(parts[0]["data"]["confirmed_concepts"], concepts)
            self.assertIn("Recognize established synonyms, spelling variants and abbreviations", instructions)
            return answer, "test"

        return screening.screen_record(question, "Original studies", record, ask=ask, species=species,
                                       concepts=concepts)

    def test_sglt2_class_accepts_alternative_spellings_and_drug_names_in_title_or_abstract(self):
        pattern = screening._topic_pattern("SGLT2 inhibitors")
        variants = ("SGLT-2 inhibitors", "SGLT2i", "sodium-glucose cotransporter-2 inhibitors",
                    "gliflozins", "empagliflozin", "dapagliflozin", "canagliflozin", "ertugliflozin")
        for variant in variants:
            for in_title in (True, False):
                with self.subTest(variant=variant, in_title=in_title):
                    self.assertTrue(pattern.search(variant))
                    title = f"{variant} for heart failure" if in_title else "A heart failure treatment trial"
                    abstract = ("We observed fewer hospital stays with treatment." if in_title
                                else f"Participants receiving {variant} had fewer hospital stays.")
                    decision = self.screen(title, abstract, exposure="SGLT2 inhibitors", outcomes="hospitalization")
                    self.assertEqual(decision["status"], "included")

    def test_clinical_population_fallback_needs_source_and_model_agreement(self):
        original = "We enrolled patients with heart failure receiving an SGLT2 inhibitor."
        decision = self.screen("A randomized heart failure trial", original, species="human",
                               exposure="SGLT2 inhibitors")
        self.assertEqual((decision["status"], decision["species_quote"]), ("included", original))
        different_species = self.screen("A veterinary trial", "In dogs, we enrolled patients with heart failure.",
                                        species="human", exposure="SGLT2 inhibitors")
        self.assertEqual(different_species["status"], "excluded")

    def test_class_matching_does_not_treat_two_individual_drugs_as_equivalent(self):
        pattern = screening._topic_pattern("empagliflozin")
        self.assertTrue(pattern.search("Empagliflozin"))
        self.assertFalse(pattern.search("We used dapagliflozin and SGLT2 inhibitors."))

    def test_explicitly_absent_exposure_is_distinct_from_unknown_vocabulary(self):
        title = "Therapies for heart failure"
        for abstract in ("Methods: SGLT-2i were not administered in this trial.",
                         "Methods: Empagliflozin was not given to any participant."):
            with self.subTest(abstract=abstract):
                decision = self.screen(title, abstract, exposure="sodium–glucose cotransporter 2 inhibitor")
                self.assertEqual((decision["status"], decision["by"]), ("uncertain", screening.TOPIC_RULE))
                self.assertTrue(screening.is_decision(decision, openai_review.is_author))
        for abstract in (
            "Methods: We compared standard care with treatment X. We measured the clinical event.",
            "Background: SGLT2i were not tested in prior trials. Methods: We administered a study treatment.",
            "Methods: SGLT2i were not administered in the control group. The intervention group received the drug.",
        ):
            with self.subTest(abstract=abstract):
                decision = self.screen(title, abstract, exposure="SGLT2 inhibitors", outcomes="mortality")
                self.assertEqual(decision["status"], "included")

    def test_only_an_explicit_contradiction_can_hold_a_confirmed_outcome(self):
        abstract = "Methods: We administered metformin. Results: Walking distance was not measured."
        only_walking = self.screen("Metformin in adults", abstract, exposure="metformin", outcomes="walking distance")
        either_outcome = self.screen("Metformin in adults", abstract, exposure="metformin",
                                     outcomes="walking distance and balance")
        self.assertEqual(only_walking["status"], "uncertain")
        self.assertEqual(either_outcome["status"], "included")

    def test_no_coadministration_can_hold_an_included_paper_on_a_joint_question(self):
        decision = self.screen("Combined exposures and outcomes",
                               "We compared allulose and metformin separately. No group received both together.",
                               exposure="allulose and metformin",
                               question="Do allulose and metformin together improve physical function?")
        self.assertEqual((decision["status"], decision["by"]), ("uncertain", screening.TOPIC_RULE))
        self.assertIn("no group received the exposures together", decision["reason"])

    def test_species_aliases_can_supply_a_verbatim_fallback(self):
        for name in ("murine subjects", "Mus musculus", "C57BL/6J mice", "BALB/c"):
            with self.subTest(species_text=name):
                original = f"We assigned {name} to treatment or vehicle."
                decision = self.screen("Controlled study", f"Methods: {original}",
                                       species="mice", quote="The mice received treatment.")
                self.assertEqual(decision["status"], "included")
                self.assertEqual(decision["species_quote"], original)
        decision = self.screen("Doxorubicin effects in a murine model", "We measured heart function.", species="mouse")
        self.assertEqual((decision["status"], decision["species_quote"]),
                         ("included", "Doxorubicin effects in a murine model"))
        decision = self.screen("A cardiac study", "Murine ischemia-reperfusion model. Functional response was greater.",
                               species="mice", quote="Murine ischemia-reperfusion model.")
        self.assertEqual((decision["status"], decision["species_quote"]),
                         ("included", "Murine ischemia-reperfusion model."))

    def test_ineligible_study_species_cannot_be_replaced_with_background_species(self):
        decision = self.screen("Original study", "Background: Murine hearts are well studied. "
                               "Methods: We used Sprague–Dawley rats.",
                               species="mice", quote="Murine hearts are well studied.")
        self.assertEqual((decision["status"], decision["by"]), ("excluded", screening.SPECIES_RULE))

    def test_topic_familiarity_does_not_reverse_a_model_exclusion(self):
        result = self.screen("Dapagliflozin in heart failure", "Only an unrelated endpoint was measured.",
                             exposure="SGLT2 inhibitors", outcomes="mortality", status="excluded")
        self.assertEqual(result["status"], "excluded")

    def test_resume_rechecks_legacy_automatic_topic_holds_and_keeps_researcher_decisions(self):
        record = {"title": "Trial", "digest": "screening-fixture"}
        legacy = {"by": screening.TOPIC_RULE, "ai_by": openai_review.by("test"), "status": "uncertain",
                  "version": screening.VERSION, "producer": "hippo screening", "digest": record["digest"]}
        self.assertFalse(screening.is_decision(legacy, openai_review.is_author))
        manual = {"by": screening.RESEARCHER_BY, "producer": screening.RESEARCHER_PRODUCER,
                  "version": screening.VERSION, "status": "included", "changed_at": "saved",
                  "digest": record["digest"], "original_decision": legacy}
        self.assertTrue(screening.is_decision(manual, openai_review.is_author))

        partial = {"digest": record["digest"], "criteria": "Original studies.", "passes": [legacy]}
        included = {**legacy, "by": openai_review.by("test"), "status": "included"}
        with patch.object(screening, "screen_record", return_value=included) as screen:
            result = screening._double_screen("Question", "Original studies.", record, partial, Mock(), None)
        self.assertEqual(screen.call_count, 2)
        self.assertEqual(result["status"], "included")
