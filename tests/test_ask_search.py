"""Offline checks of grounded Ask suggestions and executable search terms."""

import tempfile
import unittest
from unittest.mock import patch

from evolab import lifecycle, search_concepts
from evolab.storage import Store


class AskSearchTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = Store(directory.name)

    def fields(self, **values):
        return {**dict.fromkeys(lifecycle.FIELDS, ""), **values}

    def draft(self, question, **values):
        project = lifecycle.create(self.store, question)
        with patch.object(lifecycle.openai_review, "ask", return_value=(self.fields(**values), "offline")):
            return lifecycle.propose(self.store, project["id"])

    def test_alternatives_retain_the_source_relationship_in_queries(self):
        draft = self.draft("Do captopril, enalapril, or lisinopril change memory or reduce anxiety in rats or mice?",
                           exposure="captopril, enalapril, lisinopril", outcomes="memory, anxiety",
                           species="rat, mouse")
        self.assertFalse(draft["reason"])
        self.assertEqual(draft["query"], "(captopril OR enalapril OR lisinopril) AND (memory OR anxiety) AND (rat OR mouse)")
        combined = self.draft("Do calcium or vitamin D together with exercise affect recovery?",
                              exposure="calcium, vitamin D, exercise", outcomes="recovery")
        self.assertEqual(combined["query"], "(calcium OR vitamin D) AND (exercise) AND (recovery)")
        omitted = self.draft("Do rats or mice respond to metformin?", species="rat", exposure="metformin")
        self.assertTrue(omitted["reason"])

    def test_literal_chemical_names_and_index_fields_survive(self):
        self.assertEqual(search_concepts.pubmed_query(["5,6-dimethylxanthenone-4-acetic acid", "insulin resistance[MeSH Terms]"],
                                                      group_each=True),
                         "(5,6-dimethylxanthenone-4-acetic acid) AND (insulin resistance[MeSH Terms])")
        query = '"Sleep Deprivation"[MeSH Terms] AND (anxiety OR memory)'
        project = lifecycle.create(self.store, "Does sleep restriction affect memory?")
        updated = lifecycle.confirm(self.store, project["id"], {"fields": self.fields(outcomes="memory"), "query": query})
        self.assertEqual(updated["query"], query)

    def test_hip_fracture_keyword_query_preserves_the_draft_and_expands_mobility(self):
        question = ("Is early mobilisation within 24 hours of hip fracture surgery associated with "
                    "lower 30-day mortality in adults aged 65 and over?")
        exposure = "early mobilisation within 24 hours of hip fracture surgery"
        draft = self.draft(question, exposure=exposure, outcomes="lower 30-day mortality",
                           population="adults aged 65 and over")
        self.assertFalse(draft["reason"])
        self.assertEqual(draft["fields"]["exposure"], exposure)
        self.assertEqual(draft["fields"]["outcomes"], "lower 30-day mortality")
        self.assertEqual(draft["fields"]["population"], "adults aged 65 and over")
        self.assertIn("(early mobilisation OR early mobilization OR early ambulation)", draft["query"])
        self.assertIn("AND (hip fracture surgery OR hip fracture)", draft["query"])
        self.assertIn("OR mortality", draft["query"])
        self.assertNotIn("within 24 hours", draft["query"])

        project = lifecycle.create(self.store, "Does early mobilisation after hip fracture reduce mortality?")
        with patch.object(lifecycle.openai_review, "ask", side_effect=OSError("offline")):
            fallback = lifecycle.propose(self.store, project["id"])
        self.assertEqual(fallback["query"], "(early mobilisation OR early mobilization OR early ambulation) "
                                           "AND (hip fracture) AND (mortality OR death)")

    def test_keyword_synonyms_do_not_expand_an_unrelated_mobilisation(self):
        query = lifecycle.build_query(self.fields(exposure="stem cell mobilisation", outcomes="engraftment"))
        self.assertEqual(query, "(stem cell mobilisation OR stem cell mobilization) AND (engraftment)")

    def test_scope_qualifier_comparator_and_inducing_concept(self):
        draft = self.draft("Does metformin versus vehicle alter oxidative stress-induced injury in mice?",
                           exposure="metformin versus vehicle", outcomes="injury", species="mouse")
        self.assertEqual(draft["fields"]["exposure"], "metformin, oxidative stress")
        self.assertEqual(draft["fields"]["comparison"], "vehicle")
        self.assertIn("(oxidative stress)", draft["query"])
        bare = self.draft("Does stress affect recovery?", exposure="stress", outcomes="recovery")
        self.assertEqual(bare["ambiguities"], ["stress"])
        self.assertIn("Clarify", bare["notice"])

    def test_invented_fields_and_unconfirmable_queries_are_rejected(self):
        draft = self.draft("Does caffeine affect sleep?", exposure="caffeine 5 mg/kg", outcomes="sleep", species="rat")
        self.assertTrue(draft["reason"])
        self.assertFalse(any(draft["fields"].values()))
        with self.assertRaisesRegex(ValueError, "PubMed query"):
            lifecycle.build_query(self.fields(exposure="a" * 300, outcomes="b" * 300,
                                              species="c" * 300, population="d" * 300))

    def test_unsupported_optional_details_do_not_discard_the_grounded_question(self):
        draft = self.draft("Does psychological stress worsen doxorubicin-induced cardiac dysfunction in mice?",
                           exposure="psychological stress, doxorubicin exposure", population="adult mice",
                           outcomes="cardiac dysfunction severity", comparison="doxorubicin alone",
                           species="mouse", sex="male")
        self.assertFalse(draft["reason"])
        self.assertEqual(draft["query"], "(psychological stress) AND (doxorubicin) AND (cardiac dysfunction) AND (mouse)")
        self.assertFalse(any(draft["fields"][key] for key in ("population", "comparison", "sex")))
        self.assertIn("left out", draft["notice"])
        combined = self.draft("Do D-allulose and metformin together alter glucose in rats?",
                              exposure="D-allulose and metformin together", outcomes="glucose", species="rat")
        self.assertEqual(combined["query"], "(D-allulose) AND (metformin) AND (glucose) AND (rat)")

    def test_explicit_refresh_calls_model_and_failed_refresh_keeps_the_saved_draft(self):
        project = lifecycle.create(self.store, "Does morning caffeine affect sleep quality?")
        with patch.object(lifecycle.openai_review, "ask", side_effect=[
                (self.fields(exposure="caffeine", outcomes="sleep"), "offline"),
                OSError("offline"),
                (self.fields(exposure="morning caffeine", outcomes="sleep quality"), "offline"),
        ]) as ask:
            draft = lifecycle.propose(self.store, project["id"])
            self.assertEqual(lifecycle.propose(self.store, project["id"]), draft)
            failed = lifecycle.propose(self.store, project["id"], refresh=True)
            self.assertTrue(failed["reason"])
            self.assertEqual(lifecycle.load(self.store, project["id"])["question_draft"], draft)
            refreshed = lifecycle.propose(self.store, project["id"], refresh=True)
            self.assertEqual(refreshed["query"], "(morning caffeine) AND (sleep quality)")
        self.assertEqual(ask.call_count, 3)
