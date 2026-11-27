"""Replay three study plans against independently specified costs, calendars, accrual and missing site facts."""
from contextlib import nullcontext
from dataclasses import replace
import json
import math
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from evolab import ai_gateway, experiment_design, lifecycle, study_types
from evolab.agents import feasibility, runtime
from evolab.storage import Store, write_json


ROOT = Path(__file__).resolve().parents[1]


def seed(store, case):
    project = lifecycle.create(store, "What resources are required for this cardiac study?",
                               study_types.CLINICAL if case["kind"] == "clinical" else study_types.DEFAULT)
    if case["kind"] == "clinical":
        design = {"protocol": {"outcome": "Readmission"}, "power": {"n_total": case["target_total"],
                  "n_per_group": case["target_per_group"], "method": "two_proportions"}}
        project["clinical_design"] = {"revision": 1, "versions": [], "draft": design}
    else:
        design = {"species": "mouse", "experimental_unit": "Individual animal", "primary_outcome": "Ejection fraction",
                  "arms": [{"name": "Arm " + str(i+1)} for i in range(case["groups"])],
                  "assays": {name: name for name in case["assays"]}, "n_per_group": case["n"]}
        version = {"version": 1, "parent": None, "design": design}
        version["fingerprint"] = experiment_design._hash(version)
        project["experiment_design"] = {**experiment_design._initial(), "revision": 1, "versions": [version]}
    write_json(lifecycle.project_dir(store, project["id"]) / "project.json", project)
    return project


def transcript(fixture, case, key):
    turns = []
    for i, (name, args, note) in enumerate(fixture[case["kind"] + "_tools"], 1):
        turns.append([{"type": "function_call", "name": name, "call_id": "call_site_" + str(i),
                       "arguments": json.dumps({**args, "step_note": note})}])
    report = fixture["reports"][key]
    receipts = ["r" + str(i+1) for i in range(len(turns))]
    output = {**report, "receipts": receipts, "findings": [
        {"text": item, "agent": "feasibility_planner", "receipts": receipts[-1:]} for item in report["findings"]]}
    turns.append([{"type": "message", "content": [{"type": "output_text", "text": json.dumps(output)}]}])
    return iter({"status": "completed", "model": "gpt-4.1-mini", "output": turn,
                 "usage": {"input_tokens": 510, "output_tokens": 150}} for turn in turns)


def run_cases(*, live=False, budget=2.0, case_results=None):
    if not math.isfinite(budget) or not 0 < budget <= 2:
        raise ValueError("Choose a benchmark budget above zero and at most two US dollars.")
    if live and os.environ.get("CI", "").lower() not in ("", "0", "false"):
        raise ValueError("CI uses recorded transcripts.")
    cases = json.loads((ROOT / "evals/agents/feasibility.json").read_text())
    fixtures = json.loads((ROOT / "tests/agent_fixtures/feasibility.json").read_text())
    results = [] if case_results is None else case_results
    remaining = budget
    for case in cases:
        env = nullcontext() if live else patch.dict(os.environ, {"EVOLAB_AI_PROVIDER": "openai",
                  "EVOLAB_AI_CALLS_PER_MINUTE_PER_USER": "60"}, clear=True)
        with env, tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp)
            project = seed(store, case)
            sheet = feasibility.load_sheet(store, project)
            values = {**sheet["values"], **case["values"]}
            for partial in (False, True):
                key = case["name"] + ("-unknowns" if partial else "")
                if partial:
                    for path in case["withhold"]:
                        target = values
                        parts = path.split(".")
                        for item in parts[:-1]:
                            target = target[item]
                        target[parts[-1]] = [] if parts[-1] == "days" else None
                sheet = feasibility.save_sheet(store, project, {"design_revision": sheet["design_revision"],
                                      "revision": sheet["revision"], "confirmed": True, "values": values})
                replies = transcript(fixtures, case, key)
                def send(method, url, payload, timeout):
                    if method != "POST" or payload["store"] is not False:
                        raise AssertionError("Unexpected gateway request.")
                    return next(replies)
                spec = replace(feasibility.make_spec(), max_usd=min(.25, remaining))
                with ai_gateway.scope(store.root, project["id"], "fixture-evaluator", purposes={runtime.PURPOSE}):
                    run = runtime.run_agent(spec, "Assess feasibility using the saved study plan.", {}, project=project["id"],
                                            user="fixture-evaluator", store=store, transport=None if live else send)
                remaining = max(0, remaining - run["tree_cost_usd"])
                result = next((r["value"] for r in reversed(run["receipts"]) if r["tool"] == "feasibility_calc"), {})
                expected = {"verdict": "needs_inputs", "questions": case["questions"]} if partial else {**case["expected"], "questions": []}
                correct = all(result.get(field) == value for field, value in expected.items())
                report = run.get("output") or {}
                results.append({"case": "feasibility-" + key, "passed": run["status"] == "done" and correct
                                and report.get("verdict") == expected["verdict"] and report.get("open_questions") == expected["questions"],
                                "run": run, "metrics": {"arithmetic_and_calendar_match": correct, "missing_inputs": len(expected["questions"]),
                                                       "expected_verdict": expected["verdict"]}})
    return results
