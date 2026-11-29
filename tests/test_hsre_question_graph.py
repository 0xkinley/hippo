import copy
import importlib.util
import json
from pathlib import Path
import unittest

from scripts.validate_hsre_question_graph import SCHEMA, validate_graph


def _span(wording, excerpt):
    start = wording.index(excerpt)
    return {"start": start, "end": start + len(excerpt), "text": excerpt}


@unittest.skipUnless(importlib.util.find_spec("jsonschema"), "isolated graph dependency is unavailable")
class HSREQuestionGraphTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture = Path(SCHEMA).with_name("scientific-question.examples.json")
        cls.samples = json.loads(fixture.read_text(encoding="utf-8"))

    def setUp(self):
        self.surgery = copy.deepcopy(self.samples[0])

    def test_documented_examples_pass_with_verbatim_wording(self):
        for graph in self.samples:
            with self.subTest(question=graph["original_wording"]):
                self.assertIs(validate_graph(graph, expected_wording=graph["original_wording"]), graph)

    def test_source_slice_and_schema_are_checked(self):
        wrong_shape = copy.deepcopy(self.surgery)
        wrong_shape["entities"][0]["type"] = "invented type"
        with self.assertRaisesRegex(ValueError, "graph.entities"):
            validate_graph(wrong_shape)
        self.surgery["entities"][0]["grounding"][0]["start"] += 1
        with self.assertRaisesRegex(ValueError, "exact nonempty slice"):
            validate_graph(self.surgery)

    def test_wording_cannot_change_even_outside_annotated_spans(self):
        wording = self.surgery["original_wording"]
        self.surgery["original_wording"] = wording.rstrip("?") + "."
        with self.assertRaisesRegex(ValueError, "original question verbatim"):
            validate_graph(self.surgery, expected_wording=wording)

    def test_comparator_cannot_collapse_onto_primary_arm(self):
        rel = self.surgery["relations"][0]
        rel["object"] = rel["subject"]
        with self.assertRaisesRegex(ValueError, "distinct entities"):
            validate_graph(self.surgery)

    def test_different_ids_do_not_make_duplicated_arm_grounding_independent(self):
        intervention, comparator = self.surgery["entities"][1:3]
        comparator["grounding"] = copy.deepcopy(intervention["grounding"])
        with self.assertRaisesRegex(ValueError, "same source spans"):
            validate_graph(self.surgery)

    def test_shared_procedure_wording_is_valid_with_distinct_modifiers(self):
        graph = self.surgery
        wording = "After surgery, does pain differ between laparoscopic and open repair?"
        graph["original_wording"] = wording
        graph["entities"] = [
            {"id": identifier, "label": label, "type": "intervention", "status": "composed",
             "grounding": [_span(wording, modifier), _span(wording, "repair")]}
            for identifier, label, modifier in (("i", "laparoscopic repair", "laparoscopic"), ("c", "open repair", "open"))
        ]
        graph["entities"].append({"id": "o", "label": "pain", "type": "measurement", "status": "explicit",
                                  "grounding": [_span(wording, "pain")]})
        graph["relations"] = [
            {"id": "r1", "subject": "i", "object": "c", "predicate": "compares_with", "status": "composed",
             "grounding": [_span(wording, "laparoscopic and open repair")]},
            {"id": "r2", "subject": "i", "object": "o", "predicate": "evaluates", "status": "explicit",
             "grounding": [_span(wording, "pain differ")]},
        ]
        graph["frames"][0]["role_bindings"] = graph["frames"][0]["role_bindings"][1:4]
        graph["frames"][0]["relations"] = ["r1", "r2"]
        graph["constraints"] = []
        self.assertIs(validate_graph(graph), graph)

    def test_inverted_arm_binding_and_dangling_refs_are_distinct_errors(self):
        graph = copy.deepcopy(self.surgery)
        graph["frames"][0]["role_bindings"][2]["role"] = "context"
        graph["frames"][0]["role_bindings"][3]["role"] = "comparator"
        # The wrong comparator is the outcome rather than an arm. The relationship
        # itself still points at the concept assigned a generic context role.
        graph["relations"][0]["object"] = "o"
        graph["frames"][0]["role_bindings"][1]["role"] = "outcome"
        with self.assertRaisesRegex(ValueError, "comparator to a primary arm"):
            validate_graph(graph)
        self.surgery["relations"][0]["object"] = "missing"
        with self.assertRaisesRegex(ValueError, "unknown entity argument"):
            validate_graph(self.surgery)

    def test_relation_endpoints_must_be_bound_in_its_frame(self):
        self.surgery["frames"][0]["role_bindings"].pop()
        with self.assertRaisesRegex(ValueError, "without a role"):
            validate_graph(self.surgery)

    def test_swapped_time_windows_have_no_valid_endpoint_support(self):
        recurrence, quality_of_life = self.surgery["constraints"]
        recurrence["target"], quality_of_life["target"] = quality_of_life["target"], recurrence["target"]
        with self.assertRaisesRegex(ValueError, "source supports endpoint 'o'"):
            validate_graph(self.surgery)

    def test_temporal_scope_can_be_shared_when_both_relations_support_it(self):
        wording = "Compare resection and observation for recurrence and quality of life at 2 years."
        graph = self.surgery
        graph["original_wording"] = wording
        del graph["entities"][0]
        del graph["frames"][0]["role_bindings"][0]
        for entity, name in zip(graph["entities"], ("resection", "observation", "recurrence", "quality of life")):
            entity["grounding"] = [_span(wording, name)]
        graph["relations"][0]["grounding"] = [_span(wording, "resection and observation")]
        for relation in graph["relations"][1:]:
            relation["grounding"] = [_span(wording, "recurrence and quality of life at 2 years")]
        for bound in graph["constraints"]:
            bound.update(operator="eq", value=2, unit="year", grounding=[_span(wording, "at 2 years")])
        self.assertIs(validate_graph(graph), graph)
        # Endpoint-level overlap and a distinct relation can each support the shared window.
        graph["entities"][2]["grounding"] = [_span(wording, "recurrence and quality of life at 2 years")]
        graph["relations"][-1]["grounding"] = [_span(wording, "quality of life at 2 years")]
        self.assertIs(validate_graph(graph), graph)

    def test_bad_range_and_dangling_constraint_anchor_are_rejected(self):
        numeric = copy.deepcopy(self.samples[1])
        bound = numeric["constraints"][1]
        bound.update(operator="range", min=10, max=40)
        with self.assertRaisesRegex(ValueError, "Additional properties are not allowed"):
            validate_graph(numeric)
        del bound["min"]
        bound["max"] = 10
        with self.assertRaisesRegex(ValueError, "ordered bounds"):
            validate_graph(numeric)
        bound["max"] = 40
        bound["anchor"] = "missing"
        with self.assertRaisesRegex(ValueError, "unknown constraint anchor"):
            validate_graph(numeric)

    def test_unresolved_wording_is_retained_with_uncertainty(self):
        graph = copy.deepcopy(self.samples[-1])
        graph["uncertainties"][0]["targets"].append("missing")
        with self.assertRaisesRegex(ValueError, "unknown uncertainty target"):
            validate_graph(graph)
        graph["uncertainties"] = []
        with self.assertRaisesRegex(ValueError, "explain unresolved"):
            validate_graph(graph)


if __name__ == "__main__":
    unittest.main()
