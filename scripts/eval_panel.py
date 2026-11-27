"""Replay three independent reviewer lenses against manuscripts with five planted flaws."""
from contextlib import nullcontext
from dataclasses import replace
import json
import math
import os
from pathlib import Path
import tempfile
import time
from unittest.mock import patch

from evolab import ai_gateway, egress, manuscript
from evolab.agents import evo, panel, runtime, writing_target
from evolab.storage import Store
from scripts import eval_interpreter

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "evals/agents/reviewer-panel.json"
FIXTURES = ROOT / "tests/agent_fixtures/reviewer-panel.json"
GOAL = "Review the saved manuscript before submission."


def seed(store, kind):
    case = json.loads(CASES.read_text())[kind]
    analysis = next(r for r in json.loads(eval_interpreter.CASES.read_text()) if r["case"] == case["analysis"])
    project = eval_interpreter.seed(store,analysis)
    catalog = project["lab_runs"] if kind == "cardio" else project["clinical_runs"]
    state = manuscript.generate(store,project,{"run_id":catalog[-1]["id"]})
    for section, paragraphs in case["sections"].items():
        state = manuscript.save(store,project,{"section":section,"text":"\n\n".join(paragraphs),
                                              "revision":state["draft"]["revision"]})
    return project


class Replay:
    def __init__(self, kind):
        self.reviews = json.loads(FIXTURES.read_text())[kind]
        self.requests = []

    def __call__(self, method, url, payload, timeout):
        if method != "POST" or payload.get("store") is not False:
            raise AssertionError("Expected a stateless gateway request.")
        self.requests.append(json.dumps(payload))
        tools = {t["name"] for t in payload["tools"]}
        lens = next((k for k,v in panel.LENSES.items() if f"You are the {v[0]}." in payload["instructions"]), None)
        if not lens and not tools:
            output = {"headline":"Manuscript review","next_action":"Review the findings and receipts in Write.",
                      "findings":[{"text":self.reviews[name]["headline"],"agent":name,"receipts":[f"r{idx}"]}
                                  for idx,name in enumerate(panel.NAMES,1)],"conflicts":[],"proposals":[]}
        elif panel.DRAFT_TOOL in tools:
            if not any(p.get("type") == "function_call_output" for p in payload["input"]):
                call = {"type":"function_call","name":panel.DRAFT_TOOL,"call_id":"read_saved_draft",
                        "arguments":json.dumps({"step_note":"Read the saved draft for the assigned review."})}
                return self._response(payload,[call])
            output = {"ready_for_synthesis": True}
        elif lens and not tools:
            output = self.reviews[lens]
        else:
            raise AssertionError("Unexpected reviewer transport or repair.")
        return self._response(payload,[{"type":"message","content":[{"type":"output_text","text":json.dumps(output)}]}])

    @staticmethod
    def _response(payload, items):
        return {"status":"completed","model":payload["model"],"output":items,"usage":{"input_tokens":1200,"output_tokens":450}}


def demo(store, kind):
    return seed(store,kind), Replay(kind)


def execute(store,project,*,send,budget=.60):
    draft = manuscript._current(manuscript._location(store,project))
    context = {"page":"write","trigger":"review_panel"}
    launch = {**context, **writing_target.binding(draft),"order":time.time_ns(),"job":"panel-fixture",
              "required_reviews":[(name,"Review the manuscript with your assigned lens.") for name in panel.NAMES]}
    with ai_gateway.scope(store.root,project["id"],"fixture",purposes={runtime.PURPOSE}):
        spec = replace(evo.writing_spec(),max_usd=min(evo.EVO.max_usd,budget))
        parent = runtime.initialise_run(spec,GOAL,context,store=store,project=project["id"],user="fixture",launch=launch)
        run = runtime.run_agent(spec,GOAL,context,store=store,project=project["id"],user="fixture",
                               run_id=parent["id"],transport=send,subagents=evo.SPECIALISTS)
    return run


def run_cases(*,live=False,budget=2.0,case_results=None):
    if not math.isfinite(budget) or not 0 < budget <= 2 or live and os.getenv("CI","").lower() not in ("","0","false"):
        raise ValueError("Use replay in CI and a shared budget within USD 2.")
    results = [] if case_results is None else case_results
    for kind,case in json.loads(CASES.read_text()).items():
        if budget <= 0:
            raise ValueError("The shared panel evaluation budget was exhausted.")
        config = nullcontext() if live else patch.dict(os.environ,{"EVOLAB_AI_PROVIDER":"openai",
            "EVOLAB_AI_MODEL_STRONG":"gpt-4.1", "EVOLAB_AI_CALLS_PER_MINUTE_PER_USER":"60"},clear=True)
        network = nullcontext() if live else patch.object(egress,"open",side_effect=AssertionError("Unexpected network access"))
        with tempfile.TemporaryDirectory() as tmp,config,network:
            store=Store(tmp)
            project,replay=demo(store,kind)
            run=execute(store,project,send=None if live else replay,budget=budget)
            state=panel.status(store,project)
            planted={tuple(flaw) for flaw in case["planted"]}
            detected={(i["anchor"],i["code"]) for i in state["issues"] if i["severity"]=="major"}
            hits=len(planted & detected)
            children = [runtime.load_run(store,project["id"],c) for c in run["children"]]
            wire=" ".join(replay.requests)
            passed=(run["status"]=="done" and state["state"]=="ready" and hits>=4 and
                    all(c["model_tier"]=="strong" for c in children) and
                    all(term not in wire for term in ("G01-A001","chart_reference_code","0.078408","0.797109")))
            results.append({"case":kind+"-reviewer-panel","passed":passed,"run":run,"children":children,
                            "metrics":{"major_flaws_found":hits,"planted":len(planted),"lenses":len(state["reviews"]),
                                       "merged_issues":len(state["issues"])}})
            budget -= run["tree_cost_usd"]
    return results
