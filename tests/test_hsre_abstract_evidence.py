import unittest
from unittest.mock import patch

from evolab import hsre_abstract_evidence as evidence
from evolab import hsre_scientific_judging as judging


QUESTION = "Does guided irrigation reduce postoperative wound infection?"
METHOD = "The investigators allocated the regimens by a concealed randomized schedule."
RELATION = "Guided irrigation reduced postoperative wound infection."
DISTRACTOR = "Several teams harmonized data tools, kept schedules and documented queues."
ABSTRACT = " ".join([*(DISTRACTOR for _ in range(6)), METHOD, RELATION,
                     *(DISTRACTOR for _ in range(6))])


class AbstractEvidenceTests(unittest.TestCase):
    def test_question_aware_excerpt_surfaces_evidence_the_fixed_window_misses(self):
        fixed = evidence.represent(QUESTION, ABSTRACT, mode="fixed", limit=230)
        selected = evidence.represent(QUESTION, ABSTRACT, mode="query_sentences", limit=230)
        context = evidence.represent(QUESTION, ABSTRACT, mode="query_context", limit=230)
        self.assertEqual(fixed["text"], evidence.fixed_excerpt(ABSTRACT, 230))
        self.assertNotIn(RELATION, fixed["text"])
        self.assertIn(RELATION, selected["text"])
        self.assertNotIn(METHOD, selected["text"])
        self.assertIn(METHOD, context["text"])
        self.assertIn(RELATION, context["text"])
        self.assertLess(context["text"].index(METHOD), context["text"].index(RELATION))
        for representation in (fixed, selected, context):
            self.assertEqual(representation["status"], "excerpt")
            self.assertLessEqual(len(representation["text"]), 230)

    def test_nonadjacent_sentences_separate_omissions_and_keep_source_order(self):
        abstract = " ".join(["Wound infection was measured.", DISTRACTOR, DISTRACTOR,
                             "Guided irrigation was administered.", DISTRACTOR])
        result = evidence.represent(QUESTION, abstract, mode="query_sentences", limit=145)
        self.assertEqual(result["sentence_indices"], [0, 3])
        self.assertIn("measured. […] Guided", result["text"])
        self.assertTrue(result["text"].endswith("[…]"))

    def test_an_overlong_sentence_keeps_matching_words_and_marks_clipping(self):
        text = " ".join([*("Plain words" for _ in range(40)), "guided irrigation",
                         *("Plain words" for _ in range(40))]) + "."
        result = evidence.represent(QUESTION, text, mode="query_context", limit=140)
        self.assertIn("guided irrigation", result["text"])
        self.assertTrue(result["partial_sentence"])
        self.assertEqual(result["sentence_indices"], [0])
        self.assertLessEqual(len(result["text"]), 140)

    def test_full_mode_reports_when_an_overlong_abstract_is_incomplete(self):
        complete = evidence.represent(QUESTION, ABSTRACT, mode="full", limit=1200)
        self.assertEqual(complete["text"], ABSTRACT)
        self.assertEqual(complete["status"], "complete")
        capped = evidence.represent(QUESTION, ABSTRACT, mode="full", limit=230)
        self.assertEqual(capped["selection"], "query_context_over_full_limit")
        self.assertEqual(capped["status"], "excerpt")

    def test_no_matching_terms_uses_visible_fixed_fallback(self):
        result = evidence.represent("Does exercise influence balance?", ABSTRACT,
                                    mode="query_context", limit=230)
        self.assertEqual(result["text"], evidence.fixed_excerpt(ABSTRACT, 230))
        self.assertEqual(result["selection"], "fixed_no_query_matches")

    def test_common_abbreviations_decimals_and_structure_keep_source_sentences(self):
        text = ("METHODS: The work by Lee et al. compared two regimens, e.g. 2.5 units. "
                "The chart was copied (Fig. 1). RESULTS: Recovery was similar.")
        self.assertEqual(evidence.sentences(text), [
            "METHODS: The work by Lee et al. compared two regimens, e.g. 2.5 units.",
            "The chart was copied (Fig. 1).",
            "RESULTS: Recovery was similar.",
        ])


class MaskedEvidenceTests(unittest.TestCase):
    def test_fixed_experiment_selects_the_same_papers_as_legacy(self):
        rows = {"21234567": {"title": "Measure following an operation", "abstract": ABSTRACT}}
        before = judging.prepare_batch(QUESTION, rows, excerpt_chars=230)
        after = judging.prepare_batch(QUESTION, rows, excerpt_chars=230, evidence_mode="fixed")
        self.assertEqual(before["papers"], after["papers"])
        self.assertEqual(before["id_by_alias"], after["id_by_alias"])
        self.assertNotIn("abstract_evidence", before)

    def test_only_masked_text_and_explicit_omission_guidance_reach_the_model(self):
        records = {
            "21234567": {"title": "Measure following an operation", "abstract": ABSTRACT + " PMID: 21234567",
                         "presumed_relevance": 3, "subject_identifier": "hidden-authorship"},
        }
        packet = judging.prepare_batch(QUESTION, records, excerpt_chars=230, evidence_mode="query_context")
        self.assertIn(RELATION, packet["papers"][0]["abstract"])
        rows = {"judgments": [{"alias": "A", "label": "uncertain", "score": 45,
                              "reason": "Only a partial abstract is available."}]}
        with patch.object(judging.ai_gateway, "complete", return_value=(rows, "test-model")) as complete:
            self.assertEqual(judging.assess_batch(packet)["status"], "ready")
        sent = complete.call_args.args[1]
        self.assertEqual(set(sent[1]["data"]["papers"][0]), {"alias", "title", "abstract", "abstract_excerpt"})
        self.assertNotIn("21234567", repr(sent))
        self.assertNotIn("hidden-authorship", repr(sent))
        self.assertIn("absence is not evidence", complete.call_args.kwargs["instructions"])

    def test_protected_abstract_is_not_reintroduced_by_full_mode(self):
        packet = judging.prepare_batch(
            QUESTION,
            {"paper": {"title": "Public article", "abstract": "Contact private-team@example.org."}},
            evidence_mode="full",
        )
        self.assertEqual(packet["papers"][0]["abstract"], "")
        self.assertEqual(packet["abstract_evidence"]["paper"]["status"], "protected_abstract")
        self.assertEqual(packet["abstract_evidence"]["paper"]["included_chars"], 0)

    def test_full_mode_enforces_batch_level_limit_and_oversize_is_marked(self):
        rows = {str(index): {"title": "Article public title", "abstract": ABSTRACT * 10}
                for index in range(judging.MAX_BATCH_SIZE)}
        packet = judging.prepare_batch(QUESTION, rows, evidence_mode="full")
        self.assertLessEqual(sum(len(paper["abstract"]) for paper in packet["papers"]),
                             evidence.MAX_BATCH_ABSTRACT_CHARS)
        self.assertTrue(all(paper["abstract_excerpt"] for paper in packet["papers"]))
