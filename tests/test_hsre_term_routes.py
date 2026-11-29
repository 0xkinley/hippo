import copy
import unittest

from evolab.hsre_term_routes import routes


def _entity(identifier, label, *, kind="intervention", status="explicit"):
    return {"id": identifier, "label": label, "type": kind, "status": status}


def _frame(identifier, roles, relations=()):
    return {"id": identifier, "role_bindings": [{"entity_id": key, "role": role} for key, role in roles],
            "relations": list(relations)}


def _surgery():
    return {"original_wording": "Compare two surgeries for a condition with a follow-up window.",
            "entities": [_entity("p", "patients whose symptomatic disease is no longer controlled by medication",
                                 kind="population"),
                         _entity("i", "operation to remove the gallbladder"),
                         _entity("c", "endoscopic gallbladder drainage"),
                         _entity("o", "need for repeat surgery", kind="measurement")],
            "frames": [_frame("comparison", [("p", "population"), ("i", "intervention"),
                                               ("c", "comparator"), ("o", "outcome")])],
            "relations": [], "constraints": [{"id": "followup", "kind": "temporal", "target": "o", "value": 90}],
            "uncertainties": []}


class HSRETermRoutesTests(unittest.TestCase):
    def test_compacts_eligibility_and_action_words_without_mutating_graph(self):
        graph = _surgery()
        original = copy.deepcopy(graph)
        first = routes(graph)[0]
        self.assertEqual(graph, original)
        self.assertEqual(first["entity_ids"], ["p", "i"])
        self.assertIn("(symptomatic disease)", first["query"])
        self.assertIn("(gallbladder removal)", first["query"])
        self.assertEqual(first["frame_ids"], ["comparison"])
        self.assertEqual(first["relaxations"][0], {"constraint_id": "followup", "kind": "temporal", "target": "o",
                                                   "reason": "omitted_from_broad_discovery"})
        self.assertIn('"gallbladder removal"', first["europe_pmc_query"])

    def test_role_complements_remain_distinct_and_meet_common_budget(self):
        plans = routes(_surgery())
        self.assertEqual(len(plans), 4)
        self.assertEqual(len({row["query"] for row in plans}), 4)
        self.assertEqual([row["entity_ids"] for row in plans], [["p", "i"], ["p", "c"], ["i", "o"], ["p", "o"]])
        self.assertNotIn("90", " ".join(row["query"] for row in plans))
        self.assertEqual(routes(_surgery(), limit=2), plans[:2])
        self.assertEqual(routes(_surgery(), limit=0), [])
        for limit in (-1, 5, True, 1.5):
            with self.assertRaises(ValueError):
                routes(_surgery(), limit=limit)

    def test_uncertain_scope_keeps_resolved_arms_but_unresolved_arm_abstains(self):
        graph = _surgery()
        graph["uncertainties"] = [{"targets": ["c", "o"], "question": "Which outcome timing applies?"}]
        self.assertIn("c", routes(graph)[1]["entity_ids"])
        graph["entities"][2]["status"] = "unresolved"
        plans = routes(graph)
        self.assertTrue(all("c" not in row["entity_ids"] for row in plans))
        self.assertEqual(plans[0]["relaxations"][0], {"entity_id": "c", "reason": "unresolved_entity"})
        for item in graph["entities"]:
            item["status"] = "unresolved"
        self.assertEqual(routes(graph), [])

    def test_verified_resolver_alias_has_its_own_provenance(self):
        graph = _surgery()

        def resolver(entity):
            if entity["id"] != "i":
                return []
            entity["label"] = "mutated by provider"
            return [{"term": "cholecystectomy", "source": "test controlled vocabulary", "relation": "equivalent"},
                    {"term": "resection", "source": "test controlled vocabulary", "relation": "broader"},
                    {"term": "given 23456789[uid]", "source": "test controlled vocabulary", "relation": "equivalent"}]

        first = routes(graph, term_resolver=resolver)[0]
        self.assertIn("cholecystectomy", first["query"])
        self.assertNotIn("23456789", first["query"])
        self.assertNotIn("resection", first["query"])
        self.assertEqual(first["terms"]["i"][0]["source"], "test controlled vocabulary")
        self.assertEqual(graph["entities"][1]["label"], "operation to remove the gallbladder")

    def test_exclusion_entities_and_reference_ids_are_not_search_terms(self):
        graph = _surgery()
        graph["entities"].extend([_entity("z", "active infection", kind="condition"),
                                  _entity("r", "PMID 23456789", kind="condition")])
        graph["frames"][0]["role_bindings"].extend([{"entity_id": "z", "role": "exclusion"},
                                                   {"entity_id": "r", "role": "condition"}])
        plan = routes(graph)[0]
        self.assertNotIn("infection", plan["query"])
        self.assertNotIn("23456789", plan["query"])
        self.assertIn({"entity_id": "r", "reason": "no_specific_safe_lexical_term"}, plan["relaxations"])

    def test_mechanistic_route_preserves_species_and_separates_mediator(self):
        graph = {"entities": [_entity("m", "mice", kind="organism"), _entity("e", "IL-17A administration"),
                              _entity("o", "CCL20 expression", kind="measurement"),
                              _entity("v", "neutrophil recruitment", kind="mechanism")],
                 "frames": [_frame("mechanism", [("m", "species"), ("e", "exposure"), ("o", "outcome"), ("v", "mediator")])],
                 "relations": [], "constraints": [], "uncertainties": []}
        plans = routes(graph)
        self.assertEqual(plans[0]["entity_ids"], ["e", "o", "m"])
        self.assertEqual(plans[1]["entity_ids"], ["v", "o", "m"])
        self.assertTrue(all("mice" in row["query"] for row in plans))
        self.assertIn("IL-17A", plans[0]["query"])
        self.assertIn("CCL20", plans[0]["query"])

    def test_frames_interleave_without_placing_outcomes_in_another_frame(self):
        graph = _surgery()
        graph["entities"].append(_entity("o2", "serious bleeding", kind="measurement"))
        graph["frames"].append(_frame("second", [("i", "intervention"), ("o2", "outcome")]))
        plans = routes(graph)
        self.assertEqual(plans[0]["frame_ids"], ["comparison"])
        self.assertEqual(plans[1]["frame_ids"], ["second"])
        self.assertEqual(plans[1]["entity_ids"], ["i", "o2"])
        self.assertNotIn("bleeding", plans[0]["query"])

    def test_independent_relationship_has_route_without_a_pico_template(self):
        graph = {"entities": [_entity("x", "iron oxide nanoparticles", kind="material"),
                              _entity("y", "dynamic light scattering", kind="measurement")],
                 "relations": [{"id": "r1", "subject": "x", "object": "y", "predicate": "measured_by",
                                 "status": "explicit"}],
                 "frames": [_frame("method", [("x", "context"), ("y", "measurement_method")], ["r1"])],
                 "constraints": [], "uncertainties": []}
        self.assertIn("dynamic light scattering", routes(graph)[0]["query"])
        self.assertTrue(any(row["family"] == "anchor_recovery" for row in routes(graph)))
