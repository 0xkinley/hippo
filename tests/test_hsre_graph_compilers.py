from copy import deepcopy
import json
from pathlib import Path
import unittest

from scripts.hsre_graph_compilers import ARMS, compile_plans


_EXAMPLES = Path(__file__).resolve().parents[1] / "evals/literature/interpretation/scientific-question.examples.json"


class GraphCompilerTests(unittest.TestCase):
    def setUp(self):
        self.examples = json.loads(_EXAMPLES.read_text())

    def test_same_entities_bind_to_same_lexical_expressions(self):
        for graph in self.examples:
            plans = compile_plans(graph)
            self.assertEqual(tuple(plans), ARMS)
            words = {}
            for routes in plans.values():
                for route in routes:
                    self.assertNotIn("graphconcept", route["query"])
                    for identifier, expression in route["lexicon"].items():
                        self.assertEqual(words.setdefault(identifier, expression), expression)
            self.assertEqual(plans, compile_plans(graph))

    def test_surgery_comparator_gets_its_own_scoped_route(self):
        graph = self.examples[0]
        original = deepcopy(graph)
        plans = compile_plans(graph)
        routes = plans["typed_atm"]
        self.assertEqual(routes[0]["entity_ids"], ["p", "i"])
        self.assertEqual(routes[1]["entity_ids"], ["p", "c"])
        self.assertEqual(routes[2]["relation_ids"], ["r1"])
        self.assertTrue(all(not {"o", "o2"} <= set(route["entity_ids"]) for route in routes))
        self.assertEqual(graph, original)

    def test_tiab_renders_the_same_typed_routes(self):
        for graph in self.examples:
            plans = compile_plans(graph)
            self.assertEqual(len(plans["typed_atm"]), len(plans["typed_tiab"]))
            for atm, tiab in zip(plans["typed_atm"], plans["typed_tiab"], strict=True):
                self.assertEqual({k: v for k, v in atm.items() if k != "query"},
                                 {k: v for k, v in tiab.items() if k != "query"})
                self.assertIn("[Title/Abstract]", tiab["query"])
                self.assertNotIn("[Title/Abstract]", atm["query"])

    def test_constraints_and_exclusion_are_auditable_without_becoming_filters(self):
        graph = self.examples[1]
        for routes in compile_plans(graph).values():
            self.assertTrue(routes)
            for route in routes:
                self.assertNotIn("prior smoking", route["query"])
                self.assertNotIn("20 ppb", route["query"])
                self.assertNotIn("5 years", route["query"])
                self.assertEqual({r["constraint_id"] for r in route["relaxations"] if "constraint_id" in r},
                                 {"b1", "b2", "b3"})
                self.assertIn({"entity_id": "x", "reason": "no_discovery_role"}, route["relaxations"])

    def test_unknown_arm_never_uses_uncertainty_alternatives_or_raw_wording(self):
        graph = self.examples[3]
        self.assertEqual(compile_plans(graph), {key: [] for key in ARMS})
        graph = self.examples[0]
        graph["entities"][2]["status"] = "unresolved"
        for routes in compile_plans(graph).values():
            self.assertTrue(routes)
            for route in routes:
                self.assertNotIn("observation", route["query"])
                self.assertIn({"entity_id": "c", "reason": "unresolved"}, route["relaxations"])

    def test_relationship_without_frame_binding_does_not_invent_extra_roles(self):
        graph = self.examples[2]
        graph["frames"] = []
        for routes in compile_plans(graph).values():
            self.assertTrue(routes)
            self.assertTrue(all(not route["relation_ids"] or not route["frame_ids"] for route in routes))

    def test_query_budget_deduplicates_multiple_frames(self):
        graph = self.examples[0]
        graph["frames"].append({**graph["frames"][0], "id": "second"})
        for routes in compile_plans(graph).values():
            self.assertLessEqual(len(routes), 4)
            self.assertEqual(len({route["query"].casefold() for route in routes}), len(routes))

    def test_compiler_rejects_identifier_lookup_and_boolean_injection_in_labels(self):
        graph = self.examples[0]
        graph["entities"][2]["label"] = "PMID 12345678"
        graph["entities"][3]["label"] = "pain OR fatigue"
        for routes in compile_plans(graph).values():
            self.assertTrue(routes)
            for route in routes:
                self.assertNotIn("12345678", route["query"])
                self.assertNotIn("pain OR fatigue", route["query"])
                self.assertIn({"entity_id": "c", "reason": "reference_identifier"}, route["relaxations"])
