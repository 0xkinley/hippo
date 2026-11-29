from copy import deepcopy
from importlib.util import find_spec
import json
import os
import unittest
from unittest.mock import patch

from evolab import hsre_graph_components as components
from evolab import hsre_graph_generation as legacy
from scripts.validate_hsre_question_graph import validate_graph


QUESTION = "Does laparoscópica versus open repair reduce pain at thirty days? Baseline pain also matters."


def span(text, question=QUESTION, occurrence=0):
    start = -1
    for _ in range(occurrence + 1):
        start = question.index(text, start + 1)
    end = start + len(text)
    tokens = [token for token in components.source_tokens(question) if start <= token["start"] < end]
    return {"first": tokens[0]["index"], "last": tokens[-1]["index"]}


def target(index, kind="entity"):
    return {"index": index, "kind": kind}


def planned_graph():
    return {
        "entities": [
            {"spans": [span("laparoscópica")], "type": "intervention", "status": "explicit"},
            {"spans": [span("open repair")], "type": "intervention", "status": "explicit"},
            {"spans": [span("pain")], "type": "measurement", "status": "explicit"},
        ],
        "relations": [
            {"frame": 1, "subject": 1, "object": 2, "via": None, "predicate": "compares_with",
             "direction": None, "spans": [span("laparoscópica versus open repair")]},
            {"frame": 1, "subject": 1, "object": 3, "via": None, "predicate": "affects",
             "direction": None, "spans": [span("laparoscópica versus open repair reduce pain")]},
        ],
        "constraints": [
            {"target": target(3), "anchor": None, "kind": "temporal", "operator": "eq",
             "value": span("thirty"), "maximum": None, "unit": span("days"),
             "spans": [span("pain at thirty days")]},
        ],
        "frames": [{"intent": "comparison", "roles": [
            {"entity": 1, "role": "intervention"},
            {"entity": 2, "role": "comparator"},
            {"entity": 3, "role": "outcome"},
        ]}],
        "uncertainties": [],
    }


@unittest.skipUnless(find_spec("jsonschema"), "isolated graph dependency is unavailable")
class ComponentGraphTests(unittest.TestCase):
    def setUp(self):
        self.draft = planned_graph()
        self.calls = []
        config = patch.dict(os.environ, {"EVOLAB_AI_PROVIDER": "openai"}, clear=True)
        self.addCleanup(config.stop)
        config.start()

    def send(self, method, url, payload, timeout):
        self.calls.append(payload)
        draft = self.draft if isinstance(self.draft, str) else json.dumps(self.draft)
        return {"status": "completed", "model": "local-test-graph", "output": [
            {"type": "message", "content": [{"type": "output_text", "text": draft}]}]}

    def generate(self, diagnostics=None):
        return components.generate(QUESTION, validate=validate_graph, send=self.send, diagnostics=diagnostics)

    def compile(self, *, allow_partial=True):
        return components.compile_graph(QUESTION, self.draft, validate=validate_graph, allow_partial=allow_partial)

    def test_gateway_resolves_repeated_words_and_overlapping_unicode_spans(self):
        debug = {}
        result = self.generate(debug)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["model"], "local-test-graph")
        self.assertEqual(result["unresolved_criteria"], [])
        graph = result["graph"]
        self.assertEqual(graph["original_wording"], QUESTION)
        self.assertEqual([node["id"] for node in graph["entities"]], ["e1", "e2", "e3"])
        for item in graph["entities"] + graph["relations"]:
            for evidence in item["grounding"]:
                self.assertEqual(QUESTION[evidence["start"]:evidence["end"]], evidence["text"])
        pain_source = graph["entities"][2]["grounding"][0]
        comparison = graph["relations"][0]["grounding"][0]
        self.assertEqual(pain_source["start"], QUESTION.index("pain"))
        self.assertEqual(comparison["text"], "laparoscópica versus open repair")
        self.assertEqual(graph["constraints"][0]["value"], 30)
        self.assertEqual(graph["constraints"][0]["target"], "e3")
        self.assertIn("Numbered source tokens:", self.calls[0]["input"])
        self.assertIn("7:pain", self.calls[0]["input"])
        self.assertIn("13:pain", self.calls[0]["input"])
        self.assertFalse(self.calls[0]["store"])
        self.assertEqual(debug["draft"], self.draft)
        self.assertGreaterEqual(debug["validation_seconds"], 0)
        self.assertNotIn("draft", result)

    def test_decomposed_unicode_preserves_display_and_offsets(self):
        question = "Do cafés match cafe\u0301s?"
        tokens = components.source_tokens(question)
        self.assertEqual([token["text"] for token in tokens], ["Do", "cafés", "match", "cafe\u0301s", "?"])
        self.assertEqual(question[tokens[3]["start"]:tokens[3]["end"]], "cafe\u0301s")
        self.assertEqual(tokens[3]["index"], 4)

    def test_constraint_value_dependency_isolated_in_a_paired_replay(self):
        self.draft["constraints"][0]["value"] = span("Baseline")
        partial = self.compile()
        self.assertEqual(partial["status"], "incomplete")
        self.assertEqual(len(partial["graph"]["relations"]), 2)
        self.assertEqual(partial["graph"]["constraints"], [])
        self.assertEqual(partial["unresolved_criteria"][0]["reason"], "constraint_part_outside_evidence")
        self.assertEqual(partial["unresolved_criteria"][0]["path"], "value")
        self.assertEqual(partial["graph"]["uncertainties"][0]["grounding"][0]["text"], "pain at thirty days")
        atomic = self.compile(allow_partial=False)
        self.assertEqual(atomic["reason"], "atomic_validation_failed")
        self.assertNotIn("graph", atomic)

    def test_missing_range_member_returns_unresolved_without_discarding_arms(self):
        self.draft["constraints"][0]["operator"] = "range"
        partial = self.compile()
        criterion = partial["unresolved_criteria"][0]
        self.assertEqual(criterion["state"], "unresolved")
        self.assertEqual(criterion["path"], "maximum")
        self.assertEqual(partial["graph"]["constraints"], [])
        self.assertEqual(len(partial["graph"]["entities"]), 3)
        self.assertEqual(self.compile(allow_partial=False)["reason"], "atomic_validation_failed")

    def test_invalid_relation_prunes_dependent_constraint_only(self):
        self.draft["relations"][0]["object"] = 5
        self.draft["constraints"][0]["anchor"] = target(1, "relation")
        result = self.compile()
        self.assertEqual([item["id"] for item in result["graph"]["relations"]], ["r2"])
        self.assertEqual(result["graph"]["frames"][0]["relations"], ["r2"])
        self.assertEqual(result["graph"]["constraints"], [])
        self.assertEqual({line["reason"] for line in result["unresolved_criteria"]},
                         {"relation_entity_unavailable", "constraint_dependency_unavailable"})

    def test_unverifiable_entity_and_its_links_do_not_reach_discovery(self):
        self.draft["entities"][1]["status"] = "unresolved"
        result = self.compile()
        self.assertEqual([item["id"] for item in result["graph"]["entities"]], ["e1", "e3"])
        self.assertEqual(result["graph"]["constraints"][0]["target"], "e3")
        self.assertEqual(result["status"], "incomplete")
        self.assertIn("concept_unspecified", {entry["reason"] for entry in result["unresolved_criteria"]})

    def test_incompatible_comparison_cannot_pass_with_population_and_outcome(self):
        self.draft["frames"][0]["roles"][0]["role"] = "population"
        self.draft["frames"][0]["roles"][1]["role"] = "outcome"
        result = self.compile()
        self.assertEqual([item["id"] for item in result["graph"]["relations"]], ["r2"])
        self.assertIn("incompatible_comparison_roles", {entry["reason"] for entry in result["unresolved_criteria"]})

    def test_duplicate_role_bindings_and_source_references_are_deterministically_repaired(self):
        self.draft["frames"][0]["roles"].append(deepcopy(self.draft["frames"][0]["roles"][0]))
        self.draft["entities"][0]["spans"].extend(deepcopy(self.draft["entities"][0]["spans"]))
        result = self.compile(allow_partial=False)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(len(result["graph"]["frames"][0]["role_bindings"]), 3)
        self.assertEqual(len(result["graph"]["entities"][0]["grounding"]), 1)

    def test_one_verbatim_span_labeled_composed_is_normalized_without_losing_meaning(self):
        self.draft["entities"][0]["status"] = "composed"
        baseline = self.compile(allow_partial=False)
        self.assertEqual(baseline["status"], "ready")
        self.assertEqual(baseline["graph"]["entities"][0]["status"], "explicit")
        self.assertEqual(baseline["graph"]["entities"][0]["label"], "laparoscópica")

    def test_same_comparator_source_set_is_invalid_regardless_of_span_order(self):
        spans = [span("laparoscópica"), span("repair")]
        self.draft["entities"][0].update(status="composed", spans=spans)
        self.draft["entities"][1].update(status="composed", spans=list(reversed(spans)))
        result = self.compile()
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual([item["id"] for item in result["graph"]["relations"]], ["r2"])
        self.assertEqual(result["unresolved_criteria"][0]["reason"], "comparison_arms_not_distinct")

    def test_oversized_exponent_does_not_discard_a_verified_graph(self):
        number = "1e9999999999999999999999999999"
        question = QUESTION + f" Require {number} units."
        self.draft["constraints"][0] = {"target": target(3), "anchor": None, "kind": "numeric", "operator": "eq",
                                        "value": span(number, question), "maximum": None,
                                        "unit": span("units", question),
                                        "spans": [span(f"{number} units", question)]}
        result = components.compile_graph(question, self.draft, validate=validate_graph)
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(len(result["graph"]["relations"]), 2)
        self.assertEqual(result["unresolved_criteria"][0]["reason"], "unsupported_number")

    def test_percent_parses_from_exact_symbol(self):
        question = QUESTION + " Require at least 95% coverage."
        self.draft["constraints"][0] = {"target": target(3), "anchor": None, "kind": "numeric", "operator": "gte",
                                        "value": span("95", question), "maximum": None, "unit": span("%", question),
                                        "spans": [span("at least 95%", question)]}
        result = components.compile_graph(question, self.draft, validate=validate_graph)
        self.assertEqual(result["graph"]["constraints"][0]["value"], 95)
        self.assertEqual(result["graph"]["constraints"][0]["unit"], "%")

    def test_gateway_malformed_output_can_be_traced_with_exact_field(self):
        del self.draft["entities"][0]["type"]
        debug = {}
        result = self.generate(debug)
        self.assertEqual(result["reason"], "invalid_output")
        self.assertEqual(debug["errors"][0]["path"], ["entities", 0, "type"])
        self.assertEqual(debug["errors"][0]["reason"], "required")
        self.assertIn("draft", debug)
        self.assertNotIn("draft", result)

    def test_public_legacy_replay_preserves_rejection_and_reports_failing_quote(self):
        self.draft = {
            "entities": [{"id": "e1", "label": "pain", "type": "measurement", "status": "explicit",
                          "grounding": ["pain"]}],
            "relations": [], "constraints": [], "frames": [], "uncertainties": [],
        }
        debug = {}
        traced = components.generate_legacy(QUESTION, validate=validate_graph, send=self.send, diagnostics=debug)
        comparable = legacy.generate_graph(QUESTION, validate=validate_graph, send=self.send)
        self.assertEqual(traced, comparable)
        self.assertEqual(debug["draft"], self.draft)
        self.assertEqual(debug["errors"][0]["path"], "entities[0].grounding[0]")
        self.assertEqual(debug["errors"][0]["reason"], "ambiguous_quote")
        self.assertEqual(self.calls[0], self.calls[1])

    def test_public_legacy_replay_captures_exact_native_validator_error(self):
        self.draft = {
            "entities": [{"id": "e1", "label": "open repair", "type": "intervention", "status": "explicit",
                          "grounding": ["open repair"]}],
            "relations": [], "constraints": [], "uncertainties": [],
            "frames": [{"id": "f1", "intent": "methods", "relations": [],
                        "role_bindings": [{"entity_id": "missing", "role": "intervention"}]}],
        }
        debug = {}
        result = components.generate_legacy(QUESTION, validate=validate_graph, send=self.send, diagnostics=debug)
        self.assertEqual(result["reason"], "invalid_graph")
        self.assertEqual(debug["errors"][0]["path"], "frames.f1")
        self.assertEqual(debug["errors"][0]["message"], "frames.f1: unknown role entity 'missing'")


if __name__ == "__main__":
    unittest.main()
