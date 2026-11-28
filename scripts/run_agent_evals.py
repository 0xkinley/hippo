"""Replay the project and evidence benchmarks, or opt into metered evaluation outside CI."""
import argparse
from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
import json
import math
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab import ai_gateway, lifecycle
from evolab.agents import evo, runtime
from evolab.storage import Store
from scripts import (eval_appraisal, eval_audit, eval_claims, eval_data_qa, eval_design_review, eval_ethics, eval_extraction,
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


def run_cases(*, live=False, budget=2.0, case_results=None):
    if not math.isfinite(budget) or not 0 < budget <= 2:
        raise ValueError("Choose a total evaluation budget above zero and at most two US dollars.")
    if live and os.environ.get("CI", "").lower() not in ("", "0", "false"):
        raise ValueError("CI runs agent evaluations with recorded fixtures.")
    records = [] if case_results is None else case_results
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


SUITES = {"novelty": eval_novelty.run_cases, "extraction": eval_extraction.run_cases,
          "summary": run_cases, "search": eval_search_strategy.run_cases,
          "feasibility": eval_feasibility.run_cases, "design": eval_design_review.run_cases,
          "ethics": eval_ethics.run_cases, "qa": eval_data_qa.run_cases, "audit": eval_audit.run_cases,
          "interpretation": eval_interpreter.run_cases, "claims": eval_claims.run_cases,
          "panel": eval_panel.run_cases, "journals": eval_journals.run_cases, "appraisal": eval_appraisal.run_cases}


def expected_cases(suite):
    files = {"summary":"project-summary", "search":"search-strategist", "novelty":"novelty-corpus",
             "extraction":"extraction-sources", "feasibility":"feasibility", "design":"design-flaws",
             "ethics":"ethics", "qa":"data-qa", "audit":"analysis-audit", "interpretation":"interpretation",
             "claims":"claims", "panel":"reviewer-panel", "journals":"journal-matcher", "appraisal":"quality-appraisal"}
    corpus = json.loads((ROOT / "evals/agents" / (files[suite] + ".json")).read_text())
    if suite == "novelty":
        return ["novelty-" + c["case"] for c in corpus["cases"]]
    if suite == "extraction":
        corpus = corpus["visits"]
    if suite == "feasibility":
        return ["feasibility-" + c["name"] + suffix for c in corpus for suffix in ("", "-unknowns")]
    if suite == "design":
        return [role + "-" + c["case"] for c in corpus for role in ("statistician", "devils_advocate")]
    if suite == "claims":
        return ["writing-claim-checker"]
    if suite == "panel":
        return [name + "-reviewer-panel" for name in corpus]
    prefix = suite + "-" if suite in {"ethics", "audit"} else ""
    return [prefix + c["case"] for c in corpus]


class LiveCases(list):
    """Persist the score when a case ends, before the next disposable workspace starts."""
    def __init__(self, suite, diagnostics):
        super().__init__()
        self.suite = suite
        self.diagnostics = diagnostics

    def append(self, entry):
        self.diagnostics.write_case(self.suite, entry)
        super().append(entry)
        print(self.suite, entry["case"], "pass" if entry["passed"] else "fail", flush=True)


def live_directory():
    stamp = datetime.now(timezone.utc)
    directory = ROOT / "evals/agents/live-runs" / stamp.date().isoformat() / (stamp.strftime("%H%M%SZ-") + secrets.token_hex(2))
    directory.mkdir(parents=True, mode=0o700, exist_ok=False)
    print("Saving live results in", directory.relative_to(ROOT), flush=True)
    return directory


def live_batch(suites, budget, directory):
    from scripts.eval_meter import LiveMeter
    from scripts.eval_diagnostics import Capture
    passed = []
    failed = []
    with Capture(directory) as capture, LiveMeter(budget, directory) as meter:
        for name, evaluate in suites.items():
            rows = LiveCases(name, capture)
            first_root = len(capture.root_ids)
            reason = "budget_exhausted" if meter.remaining_usd <= 0 else "not_run"
            if meter.remaining_usd > 0:
                try:
                    with meter.suite(name):
                        # Each suite retains its own USD 2 ceiling inside the shared sweep.
                        evaluate(live=True, budget=min(2.0, meter.remaining_usd), case_results=rows)
                except (ValueError, RuntimeError, OSError, KeyError, IndexError, TypeError, AssertionError) as exc:
                    reason = "suite_error"
                    print(f"{name} stopped ({type(exc).__name__})", flush=True)
            completed = {row["case"] for row in rows}
            scored_runs = {row["run"]["id"] for row in rows}
            unscored_runs = iter(key for key in capture.root_ids[first_root:] if key not in scored_runs)
            for row in rows:
                (passed if row["passed"] else failed).append(row["case"])
            for case in expected_cases(name):
                if case not in completed:
                    unscored = next(unscored_runs, None)
                    capture.write_missing(name, case, reason=reason, run_id=unscored)
                    if reason == "suite_error":
                        reason = "not_run"
                    failed.append(case)
    summary = {**meter.summary(), "passed":passed, "failed":failed}
    (directory / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary


def run_live(suites, budget):
    directory = live_directory()
    summary = live_batch(suites, budget, directory)
    passed, failed = summary["passed"], summary["failed"]
    total = len(passed) + len(failed)
    message = (f"**{len(passed)}/{total} passed.** Provider usage USD {summary['provider_cost_usd']:.7f}. "
               f"Unconfirmed charges bounded by USD {summary['unknown_max_usd']:.7f}. Cap USD {budget:.2f}.")
    print(message)
    link = "../../" + (directory / "summary.json").relative_to(ROOT).as_posix()
    with (ROOT / "docs/reviews/milestone-7-evals.md").open("a") as report:
        report.write(f"\n## Live run {datetime.now(timezone.utc):%Y-%m-%d %H:%M UTC}\n\n{message} [Case results and usage]({link})\n")
    return int(bool(failed))


def consistency_run(budget):
    """Run the entire benchmark once, then three fresh paired stability checks."""
    from scripts.eval_meter import NANO
    ceiling = int(Decimal(str(budget)) * NANO)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    # Prevent the recorded revision from referring to different agents, gold or scorers.
    subprocess.run(["git", "diff", "--quiet", "HEAD", "--", "evolab", "scripts", "tests", "evals/agents"],
                   cwd=ROOT, check=True)
    directory = live_directory()
    record = {"commit": revision, "cap_nano_usd": ceiling, "provider_cost_nano_usd": 0,
              "unknown_max_nano_usd": 0, "batches": []}
    repeats = {name: SUITES[name] for name in ("novelty", "extraction")}
    batches = [("sweep", SUITES)] + [(f"consistency-{n}", repeats) for n in (1, 2, 3)]
    for label, suites in batches:
        remaining = ceiling - record["provider_cost_nano_usd"] - record["unknown_max_nano_usd"]
        batch_dir = directory / label
        batch_dir.mkdir(mode=0o700)
        print(f"Starting {label} on {revision[:12]}", flush=True)
        if remaining > 0:
            # Each invocation keeps its original USD 2 maximum. Its meter drains
            # every worker and accounts for uncertain charges before the next starts.
            summary = live_batch(suites, min(remaining, 2 * NANO) / NANO, batch_dir)
            record["provider_cost_nano_usd"] += summary["provider_cost_nano_usd"]
            record["unknown_max_nano_usd"] += summary["unknown_max_nano_usd"]
            result = {"path": label, "passed": len(summary["passed"]), "failed": len(summary["failed"])}
        else:
            result = {"path": label, "omission": "budget_exhausted"}
        record["batches"].append(result)
        (directory / "campaign.json").write_text(json.dumps(record, indent=2) + "\n")
        print(result, flush=True)
    return int(any(batch.get("failed") or batch.get("omission") for batch in record["batches"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Opt in to metered provider calls outside CI.")
    parser.add_argument("--budget", type=float, default=2.0)
    parser.add_argument("--suite", choices=["all", *SUITES], action="append",
                        help="Evaluate a named suite. Repeat to run several under one shared cap. Defaults to all.")
    parser.add_argument("--consistency", action="store_true",
                        help="Run one clean live sweep and three additional novelty/extraction passes under one total cap.")
    args = parser.parse_args()
    if args.consistency:
        if not args.live or args.suite or not math.isfinite(args.budget) or not 0 < args.budget <= 3:
            parser.error("--consistency requires --live, all suites, and a total budget above zero and at most USD 3.")
        if os.environ.get("CI", "").lower() not in ("", "0", "false"):
            parser.error("CI requires recorded fixtures.")
        return consistency_run(args.budget)
    ceiling = 3 if args.live else 2
    if not math.isfinite(args.budget) or not 0 < args.budget <= ceiling:
        parser.error(f"Choose a total budget above zero and at most USD {ceiling}.")
    selected = args.suite or ["all"]
    suites = {key: value for key, value in SUITES.items() if "all" in selected or key in selected}
    if args.live:
        if os.environ.get("CI", "").lower() not in ("", "0", "false"):
            parser.error("CI requires recorded fixtures.")
        return run_live(suites, args.budget)
    records, remaining = [], args.budget
    for name, evaluate in suites.items():
        if remaining <= 0:
            parser.error("The shared evaluation budget was exhausted.")
        results = evaluate(live=False, budget=remaining)
        records.extend(results)
        remaining -= sum(case["run"]["tree_cost_usd"] for case in results)
    lines = ["# Agent evaluation", "", "Mode: recorded fixtures",
             "", "| Project | Result | Model | Tree cost (USD) | Measures |", "| --- | --- | --- | --- | --- |"]
    for entry in records:
        run = entry["run"]
        metrics = ", ".join(f"{key}={value}" for key, value in entry.get("metrics", {}).items())
        lines.append(f"| {entry['case']} | {'Pass' if entry['passed'] else run['status'] + ' / failed check'} "
                     f"| {run['model']} | {run['tree_cost_usd']:.6f} | {metrics} |")
    report = "\n".join(lines) + "\n"
    print(report, end="")
    return int(not all(entry["passed"] for entry in records))


if __name__ == "__main__":
    sys.exit(main())
