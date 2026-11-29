import json
import os
from unittest import TestCase
from unittest.mock import patch

from evolab import hsre_scientific_judging as judging


QUESTION = "In adults with knee osteoarthritis, does aquatic exercise improve physical function?"
RECORDS = {
    "21234567": {"title": "Aquatic exercise and function in adults with knee osteoarthritis",
                 "abstract": ["Patients were assigned to aquatic exercise or usual care.",
                              "Physical function did not differ between groups. PMID: 21234567"],
                 "relevance": 3, "published_rank": 77, "discovery_source": "PubMed",
                 "journal": "Unsubmitted journal name", "doi": "10.1234/inputnotprovided"},
    "12345678": {"title": "Diagnosis of knee osteoarthritis", "abstract": "We tested imaging criteria.",
                 "relevance": 1, "published_rank": 1},
}


class ScientificJudgingTests(TestCase):
    def setUp(self):
        config = patch.dict(os.environ, {"EVOLAB_AI_PROVIDER": "openai"}, clear=True)
        config.start()
        self.addCleanup(config.stop)
        self.payload = None
        self.reply = None

    def send(self, method, url, payload, timeout):
        self.payload = payload
        return {"status": "completed", "model": "test-scientific-relevance", "output": [
            {"type": "message", "content": [{"type": "output_text", "text": json.dumps(self.reply)}]}]}

    def test_masking_removes_identifiers_observed_ranks_and_reference_labels(self):
        packet = judging.prepare_batch(QUESTION, RECORDS)
        self.assertEqual(packet, judging.prepare_batch(QUESTION, dict(reversed(list(RECORDS.items())))))
        self.reply = {"judgments": [{"alias": alias, "label": "near_direct", "score": 65, "reason": "Test reason."}
                                    for alias in packet["id_by_alias"]]}
        result = judging.assess_batch(packet, send=self.send)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(set(result["judgments"]), set(RECORDS))
        self.assertIn(QUESTION, self.payload["input"])
        self.assertIn("Physical function did not differ", self.payload["input"])
        self.assertNotIn("21234567", self.payload["input"])
        self.assertNotIn("12345678", self.payload["input"])
        for excluded in ("published_rank", "discovery_source", "Unsubmitted journal name", "inputnotprovided"):
            self.assertNotIn(excluded, self.payload["input"])
        self.assertFalse(self.payload["store"])

    def test_abstracts_are_bounded_and_state_tracks_truncation_and_privacy(self):
        records = {
            "large": {"title": "Long article", "abstract": "Method details. " + "body " * 500 + "Reported outcome."},
            "missing": {"abstract": "No verified title."},
            "protected_body": {"title": "Public title", "abstract": "Contact hidden@example.org."},
            "protected_title": {"title": "Editorial by hidden@example.org", "abstract": "No public title."},
        }
        packet = judging.prepare_batch(QUESTION, records, excerpt_chars=125)
        by_id = {packet["id_by_alias"][paper["alias"]]: paper for paper in packet["papers"]}
        abstract = by_id["large"]["abstract"]
        self.assertIn("Method details.", abstract)
        self.assertIn("Reported outcome.", abstract)
        self.assertLessEqual(len(abstract), 125)
        self.assertTrue(by_id["large"]["abstract_excerpt"])
        self.assertEqual(by_id["protected_body"]["abstract"], "")
        self.assertEqual(set(packet["withheld_ids"]), {"missing", "protected_title"})
        self.assertEqual(packet["metadata_availability"]["protected_body"], "protected_abstract")

    def test_listwise_translates_aliases_into_a_complete_permutation(self):
        packet = judging.prepare_batch(QUESTION, RECORDS)
        self.reply = {"order": ["B", "A"]}
        result = judging.assess_batch(packet, mode="listwise", send=self.send)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["ranking"], [packet["id_by_alias"]["B"], packet["id_by_alias"]["A"]])
        for invalid in (["A", "A"], ["A"], ["B", "C"], ["B", "A", "B"]):
            with self.subTest(invalid=invalid):
                self.reply = {"order": invalid}
                result = judging.assess_batch(packet, mode="listwise", send=self.send)
                self.assertEqual(result["status"], "invalid")
                self.assertEqual(result["ranking"], [])

    def test_pointwise_and_review_refuse_mismatched_aliases_and_scores(self):
        packet = judging.prepare_batch(QUESTION, RECORDS)
        row = {"alias": "A", "label": "direct", "score": 90, "reason": "Matching relationship."}
        for mode in ("pointwise", "review"):
            for invalid in ([row], [row, row], [row, dict(row, alias="C")], [row, dict(row, alias="B", score=101)]):
                with self.subTest(mode=mode, invalid=invalid):
                    self.reply = {"judgments": invalid}
                    result = judging.assess_batch(packet, mode=mode, send=self.send)
                    self.assertEqual(result["status"], "invalid")
                    self.assertEqual(result["judgments"], {})

    def test_separate_ordinal_and_numeric_sorts_keep_all_existing_candidates(self):
        pool = ["a", "b", "c", "d", "e"]
        grades = {
            "b": {"label": "direct", "score": 87},
            "c": {"label": "near_direct", "score": 89},
            "d": {"label": "direct", "score": 91},
        }
        self.assertEqual(judging.pointwise_order(pool, grades), ["b", "d", "c", "a", "e"])
        self.assertEqual(judging.pointwise_order(pool, grades, mode="numeric"), ["d", "c", "b", "a", "e"])
        self.assertEqual(judging.augment_order(pool, []), pool)
        self.assertEqual(judging.augment_order(pool, ["d", "c"]), ["d", "c", "a", "b", "e"])
        for invalid in (["a", "a"], ["unretrieved"]):
            with self.assertRaises(ValueError):
                judging.augment_order(pool, invalid)
        with self.assertRaises(ValueError):
            judging.pointwise_order(pool, {"unretrieved": grades["b"]})

    def test_empty_metadata_and_provider_failure_record_explicit_fallback(self):
        empty = judging.prepare_batch(QUESTION, {"a": {}})
        result = judging.assess_batch(empty, send=self.send)
        self.assertEqual(result["status"], "empty")
        self.assertEqual(result["withheld_ids"], ["a"])
        self.assertIsNone(self.payload)
        packet = judging.prepare_batch(QUESTION, RECORDS)
        with patch.object(judging.ai_gateway, "complete", side_effect=OSError):
            self.assertEqual(judging.assess_batch(packet)["status"], "unavailable")
