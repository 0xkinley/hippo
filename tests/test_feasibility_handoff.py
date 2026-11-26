import json
import os
import tempfile
import unittest
from unittest.mock import patch

from evolab import ai_gateway, feasibility
from evolab.agents import evo, runtime
from evolab.storage import Store
from scripts import eval_feasibility as benchmark


class FeasibilityHandoff(unittest.TestCase):
    def test_revised_sheet_starts_fresh_design_review_and_evo_can_cite_its_total(self):
        store = Store(self.enterContext(tempfile.TemporaryDirectory()))
        case = json.loads((benchmark.ROOT / "evals/agents/feasibility.json").read_text())[0]
        project = benchmark.seed(store, case)
        selection = {"page": "design", "trigger": "design"}
        _, old_stamp = evo._selection(store, project, selection)
        sheet = feasibility.load_sheet(store, project)
        feasibility.save_sheet(store, project, {"revision":sheet["revision"], "design_revision":sheet["design_revision"],
            "confirmed":True, "values":{**sheet["values"], **case["values"]}})
        self.assertNotEqual(evo._selection(store, project, selection)[1], old_stamp)
        fixture = json.loads((benchmark.ROOT / "tests/agent_fixtures/feasibility.json").read_text())
        child = benchmark.transcript(fixture, case, case["name"])
        call = {"type":"function_call", "name":"call_subagent", "arguments":json.dumps({
            "name":"feasibility_planner", "goal":"Check project costs.", "step_note":"Review the cost sheet."})}
        report = {"headline":"The estimated direct cost is $4,340.", "findings":[{
            "text":"The estimated direct cost is $4,340.", "receipts":["r1"], "agent":"feasibility_planner"}],
            "next_action":"Review scanner availability.", "proposals":[], "conflicts":[]}
        root = iter([call, {"type":"message", "content":[{"type":"output_text","text":json.dumps(report)}]}])

        def replay(method, url, payload, timeout):
            if any(t["name"] == "call_subagent" for t in payload["tools"]):
                return {"status":"completed", "model":payload["model"], "output":[next(root)],
                        "usage":{"input_tokens":510, "output_tokens":150}}
            return next(child)

        with patch.dict(os.environ, {"EVOLAB_AI_PROVIDER":"openai"}, clear=True), ai_gateway.scope(
                store.root, project["id"], "fixture-evaluator", purposes={runtime.PURPOSE}):
            run = runtime.run_agent(evo.EVO, "What budget does my design need?", {"page":"design"},
                project=project["id"], store=store, user="fixture-evaluator", subagents=evo.SPECIALISTS, transport=replay)
        self.assertEqual(run["status"], "done", run["reason"])
        calculation = run["receipts"][0]["value"]["output"]["calculation"]
        self.assertEqual(calculation["total_usd"], case["expected"]["total_usd"])
        self.assertEqual(calculation["timeline"], case["expected"]["timeline"])
