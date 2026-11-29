import copy
import importlib.util
import json
import os
import unittest
from unittest.mock import patch

from evolab import hsre_graph_generation as generation
from scripts.validate_hsre_question_graph import validate_graph


QUESTION = "Does laparoscópica versus open repair reduce pain at thirty days?"
DRAFT = {
    "entities": [
        {"id": "lap", "label": "laparoscópica", "type": "intervention", "status": "explicit",
         "grounding": ["laparoscópica"]},
        {"id": "open", "label": "open repair", "type": "intervention", "status": "explicit",
         "grounding": ["open repair"]},
        {"id": "pain", "label": "pain", "type": "measurement", "status": "explicit", "grounding": ["pain"]},
    ],
    "relations": [
        {"id": "comparison", "subject": "lap", "predicate": "compares_with", "object": "open",
         "status": "explicit", "modality": "question", "direction": None, "via": None,
         "grounding": ["laparoscópica versus open repair"]},
    ],
    "constraints": [
        {"id": "time", "target": "pain", "kind": "temporal", "operator": "eq", "value": 30, "unit": "day",
         "anchor": None, "max": None, "grounding": ["at thirty days"]},
    ],
    "frames": [
        {"id": "setting", "intent": "comparison", "relations": ["comparison"],
         "role_bindings": [{"entity_id": "lap", "role": "intervention"}, {"entity_id": "open", "role": "comparator"},
                           {"entity_id": "pain", "role": "outcome"}]},
    ],
    "uncertainties": [],
}


@unittest.skipUnless(importlib.util.find_spec("jsonschema"), "isolated graph dependency is unavailable")
class HSREGraphGenerationTests(unittest.TestCase):
    def setUp(self):
        self.draft = copy.deepcopy(DRAFT)
        self.calls = []
        config = patch.dict(os.environ, {"EVOLAB_AI_PROVIDER": "openai"}, clear=True)
        self.addCleanup(config.stop)
        config.start()

    def send(self, method, url, payload, timeout):
        self.calls.append(payload)
        return {"status": "completed", "model": "local-test-graph", "output": [
            {"type": "message", "content": [{"type": "output_text", "text": json.dumps(self.draft)}]}]}

    def generate(self, question=QUESTION):
        return generation.generate_graph(question, validate=validate_graph, send=self.send)

    def test_gateway_grounds_unicode_and_never_uses_model_offsets(self):
        result = self.generate()
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["model"], "local-test-graph")
        self.assertEqual(result["graph"]["original_wording"], QUESTION)
        for item in result["graph"]["entities"]:
            span, = item["grounding"]
            self.assertEqual(QUESTION[span["start"]:span["end"]], item["label"])
        self.assertEqual(result["graph"]["constraints"][0]["value"], 30)
        self.assertNotIn("anchor", result["graph"]["constraints"][0])
        self.assertEqual(len(self.calls), 1)
        self.assertIn(QUESTION, self.calls[0]["input"])
        self.assertFalse(self.calls[0]["store"])

    def test_rejects_duplicate_phrase_without_disambiguating_quote(self):
        result = self.generate(QUESTION + " Baseline pain also matters.")
        self.assertEqual(result["reason"], "invalid_grounding")
        self.assertNotIn("graph", result)

    def test_rejects_unsupported_entity_and_numeric_value(self):
        self.draft["entities"][0]["label"] = "invented indication"
        self.assertEqual(self.generate()["reason"], "invalid_grounding")
        self.draft = copy.deepcopy(DRAFT)
        self.draft["constraints"][0]["value"] = 90
        self.assertEqual(self.generate()["reason"], "invalid_grounding")
        self.draft["constraints"][0].update(value=30, unit="month")
        self.assertEqual(self.generate()["reason"], "invalid_grounding")

    def test_rejects_schema_and_reference_errors_without_leaking_the_draft(self):
        self.draft["relations"][0]["object"] = "missing-entity"
        self.assertEqual(self.generate(), {"status": "rejected", "reason": "invalid_graph", "method": "model"})
        self.draft["relations"][0]["predicate"] = "invalid-predicate"
        self.assertEqual(self.generate()["reason"], "invalid_output")

    def test_missing_comparator_relation_is_incomplete(self):
        self.draft["relations"].clear()
        self.draft["frames"][0]["relations"].clear()
        result = self.generate()
        self.assertEqual(result["status"], "incomplete")
        self.assertIn("graph", result)

    def test_provider_failure_and_missing_question_are_distinct(self):
        self.assertEqual(self.generate(" ")["reason"], "invalid_question")
        with patch.dict(os.environ, {"EVOLAB_AI_PROVIDER": "off"}):
            self.assertEqual(self.generate()["status"], "blocked")
        self.assertEqual(self.calls, [])
        with patch.object(generation.ai_gateway, "complete", side_effect=OSError("private provider failure")):
            result = self.generate()
        self.assertEqual(result, {"status": "unavailable", "reason": "provider_unavailable", "method": "model"})

    def test_rules_provide_grounded_separate_arms_without_using_model(self):
        question = "Does laparoscopic repair versus open repair reduce pain within thirty days?"
        with patch.object(generation.ai_gateway, "complete") as provider:
            result = generation.generate_rule_graph(question, validate=validate_graph)
        provider.assert_not_called()
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["method"], "rules")
        roles = {item["role"]: item["entity_id"] for item in result["graph"]["frames"][0]["role_bindings"]}
        self.assertNotEqual(roles["intervention"], roles["comparator"])
        self.assertIn("outcome", roles)
        self.assertEqual(result["graph"]["constraints"], [])
        self.assertIn("scope", result["graph"]["uncertainties"][0]["question"])


if __name__ == "__main__":
    unittest.main()
