"""Replay the project and evidence benchmarks, or opt into metered evaluation outside CI."""
import argparse
from contextlib import nullcontext
from dataclasses import replace
import json
import math
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab import ai_gateway, lifecycle
from evolab.agents import evo, runtime
from evolab.storage import Store
from scripts import (eval_audit, eval_claims, eval_data_qa, eval_design_review, eval_ethics, eval_extraction,
                     eval_feasibility, eval_interpreter, eval_journals, eval_novelty, eval_panel, eval_search_strategy)


class Replay:
    """A fixture is the raw Responses wire, in order. An unexpected call fails closed."""
    def __init__(self, case):
        if case not in ("cardio", "clinical"):
            raise ValueError("Unknown agent benchmark.")
        self.responses = iter(json.loads((ROOT / "tests/agent_fixtures" / (case + ".json")).read_text()))
        self.calls = 0

    def __call__(self, method, url, payload, timeout):
        if method != "POST" or payload["store"] is not False or not payload["tools"]:
            raise AssertionError("Expected a stateless function-calling gateway request.")
        self.calls += 1
        try:
            return next(self.responses)
        except StopIteration:
            raise AssertionError("Replay exhausted before the agent finished.") from None


def run_cases(*, live=False, budget=2.0):
    if not math.isfinite(budget) or not 0 < budget <= 2:
        raise ValueError("Choose a total evaluation budget above zero and at most two US dollars.")
    if live and os.environ.get("CI", "").lower() not in ("", "0", "false"):
        raise ValueError("CI runs agent evaluations with recorded fixtures.")
    records = []
    remaining = budget
    for case in json.loads((ROOT / "evals/agents/project-summary.json").read_text()):
        replay_config = {"EVOLAB_AI_PROVIDER": "openai", "EVOLAB_AI_MODEL_FAST": "gpt-4.1-mini"}
        configuration = nullcontext() if live else patch.dict(os.environ, replay_config, clear=True)
        with configuration, tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp)
            project = lifecycle.create(store, case["question"], case["study_type"])["id"]
            send = None if live else Replay(case["case"])
            spec = replace(evo.EVO, max_usd=min(remaining, evo.EVO.max_usd))
            with ai_gateway.scope(store.root, project, "fixture-evaluator", purposes={evo.PURPOSE}):
                run = runtime.run_agent(spec, "Summarise the current research project.", {"page":"project"},
                                        project=project, user="fixture-evaluator", store=store,
                                        subagents=evo.SPECIALISTS, transport=send)
            children = [runtime.load_run(store, project, key) for key in run["children"]]
            text = " ".join(f["text"].lower() for f in (run["output"] or {}).get("findings", []))
            passed = (run["status"] == "done" and any(child["status"] == "done" and
                      child["name"] == "project_summariser" and child["receipts"] for child in children)
                      and all(word in text for word in case["expected_words"]) and bool(run["receipts"]))
            remaining = max(0, remaining - run["tree_cost_usd"])
            records.append({"case":case["case"], "passed":bool(passed), "run":run, "children":children})
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Opt in to metered provider calls outside CI.")
    parser.add_argument("--budget", type=float, default=2.0)
    suites = {"summary": run_cases, "search": eval_search_strategy.run_cases,
              "novelty": eval_novelty.run_cases, "extraction": eval_extraction.run_cases,
              "feasibility": eval_feasibility.run_cases, "design": eval_design_review.run_cases,
              "ethics": eval_ethics.run_cases, "qa":eval_data_qa.run_cases, "audit":eval_audit.run_cases,
              "interpretation":eval_interpreter.run_cases, "claims":eval_claims.run_cases,
              "panel":eval_panel.run_cases, "journals":eval_journals.run_cases}
    parser.add_argument("--suite", choices=["all", *suites], default="all")
    args = parser.parse_args()
    if not math.isfinite(args.budget) or not 0 < args.budget <= 2:
        parser.error("Choose a total budget above zero and at most USD 2.")
    records, remaining = [], args.budget
    for name, evaluate in suites.items():
        if args.suite not in ("all", name):
            continue
        if remaining <= 0:
            parser.error("The shared evaluation budget was exhausted.")
        results = evaluate(live=args.live, budget=remaining)
        records.extend(results)
        remaining -= sum(case["run"]["tree_cost_usd"] for case in results)
    lines = ["# Agent evaluation", "", "Mode: " + ("live provider" if args.live else "recorded fixtures"),
             "", "| Project | Result | Model | Tree cost (USD) | Measures |", "| --- | --- | --- | --- | --- |"]
    for entry in records:
        run = entry["run"]
        metrics = ", ".join(f"{key}={value}" for key, value in entry.get("metrics", {}).items())
        lines.append(f"| {entry['case']} | {'Pass' if entry['passed'] else run['status'] + ' / failed check'} "
                     f"| {run['model']} | {run['tree_cost_usd']:.6f} | {metrics} |")
    report = "\n".join(lines) + "\n"
    print(report, end="")
    if args.live:
        (ROOT / "docs/reviews/milestone-7-evals.md").write_text(report)
    return int(not all(entry["passed"] for entry in records))


if __name__ == "__main__":
    sys.exit(main())
