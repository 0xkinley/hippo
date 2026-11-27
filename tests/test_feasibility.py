from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from evolab import feasibility, lifecycle
from evolab.agents import feasibility as agent
from evolab.agents.contracts import ToolContext
from evolab.storage import Store, write_json
from scripts import eval_feasibility
from tests import lab_demo


class FeasibilityTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(self.enterContext(tempfile.TemporaryDirectory()))
        self.cases = json.loads((eval_feasibility.ROOT / "evals/agents/feasibility.json").read_text())
        self.project = eval_feasibility.seed(self.store, self.cases[0])

    def save(self, values, confirmed=True, sheet=None):
        sheet = sheet or feasibility.load_sheet(self.store, self.project)
        return feasibility.save_sheet(self.store, self.project, {"revision": sheet["revision"], "design_revision": sheet["design_revision"],
                                     "values": {**sheet["values"], **values}, "confirmed": confirmed})

    def test_confirmed_values_required_stale_sheet_and_design_conflicts(self):
        sheet = feasibility.load_sheet(self.store, self.project)
        self.assertFalse(sheet["confirmed"])
        self.assertEqual(sheet["defaults"]["mouse_usd"], 45.62)
        self.assertIsNone(sheet["values"]["echo_capacity"])
        unconfirmed = self.save(self.cases[0]["values"], False)
        self.assertEqual(unconfirmed["result"]["verdict"], "needs_inputs")
        self.assertNotIn("total_usd", unconfirmed["result"])
        self.assertFalse(agent.inputs(ToolContext(self.store, self.project), {})["local_assumptions"])
        self.assertEqual(agent.costs(ToolContext(self.store, self.project), {"items": ["mouse_usd"]})["confirmed_prices_usd"], {})
        with self.assertRaisesRegex(ValueError, "changed"):
            self.save({}, sheet=sheet)
        confirmed = self.save({})
        self.assertEqual(confirmed["result"]["total_usd"], 4340)
        self.project["experiment_design"]["draft"] = self.project["experiment_design"]["versions"][0]["design"]
        self.project["experiment_design"]["revision"] += 1
        write_json(lifecycle.project_dir(self.store, self.project["id"]) / "project.json", self.project)
        changed = feasibility.load_sheet(self.store, self.project)
        self.assertEqual(changed["basis"]["design_status"], "draft")
        self.assertFalse(changed["confirmed"])
        self.assertEqual(changed["values"]["mouse_usd"], 50)
        with self.assertRaisesRegex(ValueError, "changed"):
            self.save({}, sheet=confirmed)

    def test_missing_equipment_budget_calendar_limits_and_cage_count(self):
        design = deepcopy(self.project["experiment_design"]["versions"][0]["design"])
        design["experimental_unit"] = "Cage"
        self.project["experiment_design"]["draft"] = design
        write_json(lifecycle.project_dir(self.store, self.project["id"]) / "project.json", self.project)
        sheet = self.save(self.cases[0]["values"])
        self.assertIn("How many mice are needed across all cages, litters or other experimental units?", sheet["result"]["questions"])
        under = self.save({"animal_count": 1})["result"]
        self.assertEqual(under["verdict"], "needs_inputs")
        self.assertTrue(any("at least one mouse per planned cage" in q for q in under["questions"]))
        data = {"animal_count": 64, "budget": 2000, "staff_capacity": 1, "qpcr_available": False}
        constrained = self.save(data)["result"]
        self.assertEqual(constrained["animals"], 64)
        self.assertEqual(len(constrained["risks"]), 4)
        schedule = deepcopy(sheet["values"]["schedule"])
        schedule["qpcr"] = {"units": 0, "days": []}
        self.assertIn("What workload is required for the saved qPCR assessments outcome?", self.save({"schedule": schedule})["result"]["questions"])

    def test_projection_rejects_free_text_and_invalid_facts_without_modifying_sheet(self):
        original = self.save(self.cases[0]["values"])
        for bad in ({"echo_available": "yes"}, {"drug_mg": "CANARY"}, {"patient_rows": []}, {"housing_days": 1.5},
                    {"echo_capacity": True}, {"budget": float("nan")}, {"staff_capacity": 10**500}, {"schedule": {}}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.save(bad)
        self.assertEqual(feasibility.load_sheet(self.store, self.project), original)
        path = lifecycle.project_dir(self.store, self.project["id"]) / "feasibility.json"
        saved = json.loads(path.read_text())
        saved["values"]["unexpected_private_note"] = "CANARY"
        write_json(path, saved)
        with self.assertRaisesRegex(ValueError, "only the fields"):
            agent.inputs(ToolContext(self.store, self.project), {})

    def test_positive_doses_and_stress_require_workload_even_with_drug_in_stock(self):
        self.project, _ = lab_demo.prepare(self.store)
        values = deepcopy(self.cases[0]["values"])
        values["drug_mg"] = 0
        values["schedule"]["dosing"] = {"units": 0, "days": []}
        values["schedule"]["stress"] = {"units": 0, "days": []}
        result = self.save(values)["result"]
        self.assertEqual(result["verdict"], "needs_inputs")
        self.assertTrue(any("Dosing" in q for q in result["questions"]))
        self.assertTrue(any("Stress protocol" in q for q in result["questions"]))
        planned = self.save({"schedule": self.cases[0]["values"]["schedule"]})["result"]
        self.assertEqual(planned["costs_usd"]["drug"], 0)

    def test_accrual_cannot_exceed_inclusive_dated_protocol_and_legacy_period_can_be_entered(self):
        self.project = eval_feasibility.seed(self.store, self.cases[-1])
        values = self.cases[-1]["values"]
        self.assertIsNone(feasibility.load_sheet(self.store, self.project)["basis"]["protocol_period_years"])
        self.assertNotEqual(self.save(values)["result"]["verdict"], "needs_inputs")
        protocol = self.project["clinical_design"]["draft"]["protocol"]
        protocol.update(study_start="2023-07-01", study_end="2024-06-30")
        write_json(lifecycle.project_dir(self.store, self.project["id"]) / "project.json", self.project)
        self.assertEqual(feasibility.load_sheet(self.store, self.project)["basis"]["protocol_period_years"], 1)
        over = self.save({"years": 20})["result"]
        self.assertEqual(over["verdict"], "needs_inputs")
        self.assertIn("How many years of usable records fall inside the saved protocol dates?", over["questions"])
        self.assertNotEqual(self.save({"years": 1})["result"]["verdict"], "needs_inputs")
        for start, end in (("2024-02-29", "2025-02-27"), ("2023-01-01", "2023-12-31")):
            self.assertEqual(feasibility._period_years({"study_start": start, "study_end": end}), 1)

    def test_clinical_one_group_zero_accrual_and_precision(self):
        case = self.cases[-1]
        self.project = eval_feasibility.seed(self.store, case)
        state = self.project["clinical_design"]
        state["draft"]["power"] = {"method": "one_proportion", "n_per_group": None, "n_total": 200}
        write_json(lifecycle.project_dir(self.store, self.project["id"]) / "project.json", self.project)
        self.assertEqual(self.save(case["values"])["result"]["questions"], ["Source for a single-proportion target?"])
        exposed = self.save({"single_group": "exposed"})["result"]
        self.assertEqual((exposed["expected_eligible_charts"], exposed["years_to_required"]), (80,10))
        all_eligible = self.save({"single_group": "all"})["result"]
        self.assertEqual((all_eligible["reachable"], all_eligible["hours_for_target"]), (True,50))
        no_exposed = self.save({"exposure_fraction": 0, "single_group": "exposed"})["result"]
        self.assertIsNone(no_exposed["years_to_required"])
        self.assertFalse(no_exposed["reachable"])
        self.assertEqual(self.save({"exposure_fraction": .299, "years": .1})["result"]["expected_eligible_charts"], 2)
        with self.assertRaises(ValueError):
            self.save({"single_group": "patient free text"})

    def test_three_recorded_designs_and_their_missing_facts(self):
        with patch("socket.socket.connect", side_effect=AssertionError("Benchmark attempted network")), patch(
                  "socket.getaddrinfo", side_effect=AssertionError("Benchmark attempted DNS")):
            results = eval_feasibility.run_cases()
        self.assertEqual(len(results), 6)
        for r in results:
            with self.subTest(case=r["case"]):
                self.assertTrue(r["passed"], r["run"]["reason"])
                self.assertEqual(r["run"]["status"], "done")
                self.assertGreater(r["run"]["input_tokens"], 0)
                self.assertLessEqual(r["run"]["tree_cost_usd"], .25)
        with patch.dict("os.environ", {"CI": "true"}), self.assertRaisesRegex(ValueError, "CI uses recorded"):
            eval_feasibility.run_cases(live=True)

    def test_rejects_dropped_constraints_or_unsupported_verdict(self):
        sheet = self.save({**self.cases[0]["values"], "budget": 1})
        receipt = {**sheet["result"], "headline": agent.HEADLINES["constrained"], "sheet_revision": 1, "design_revision": 1}
        receipts = {"r1": {"id":"r1", "tool":"feasibility_inputs", "value":{**receipt, "basis":{"kind":"lab"}}},
                    "r2": {"id":"r2", "tool":"cost_lookup", "value":receipt},
                    "r3": {"id":"r3", "tool":"feasibility_calc", "value":receipt}}
        report = {"headline":receipt["headline"], "verdict":"constrained", "next_action":receipt["changes"][0],
                  "open_questions":[], "receipts":list(receipts), "findings":[{"text":r, "receipts":["r3"]} for r in receipt["risks"]]}
        agent.validate_final(report, receipts)
        options = agent.report_schema(agent.make_spec().output_schema, receipts)["properties"]
        self.assertEqual(options["verdict"]["enum"], [receipt["verdict"]])
        self.assertEqual(set(options["next_action"]["enum"]), set(receipt["questions"] + receipt["changes"]))
        self.assertEqual(options["findings"]["items"]["properties"]["receipts"]["items"]["enum"], ["r3"])
        self.assertNotIn("enum", options["receipts"]["items"])
        for bad in ({"verdict":"within_resources"}, {"findings":report["findings"][:1]}, {"receipts":["r1","r2"]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                agent.validate_final({**report, **bad}, receipts)
