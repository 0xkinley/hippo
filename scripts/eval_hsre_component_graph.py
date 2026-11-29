"""Collect exact public-fixture errors and compare legacy, atomic, and partial graphs."""

import argparse
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab import ai_gateway, hsre_graph_components
from evolab.storage import write_json
from scripts.eval_hsre_decoupled import _ModelPacer, _load_sealed, _read, _seal
from scripts.eval_hsre_interpretation import score_form, summary
from scripts.eval_hsre_local_graph import read_questions, simplified
from scripts.eval_literature_qualification import digest, times
from scripts.validate_hsre_question_graph import validate_graph

FIXTURE = ROOT / "evals/literature/interpretation"
QUESTIONS = FIXTURE / "questions.json"
JUDGMENTS = FIXTURE / "judgments.json"
METHODS = ("legacy", "deterministic_atomic", "component_partial")


def collect(args):
    questions = read_questions(QUESTIONS)
    hashes = {"questions": digest(QUESTIONS), "implementation": digest(Path(hsre_graph_components.__file__))}
    gateway = ai_gateway.status()
    if not gateway["available"]:
        raise ValueError("The public graph replay requires Hippo's configured OpenAI gateway.")
    if args.out.exists():
        raise ValueError("Choose a new observations path for the public graph replay.")
    pace = _ModelPacer(args.workspace)
    data = {"started_at_utc": datetime.now(timezone.utc).isoformat(), "hashes": hashes,
            "requested_model": gateway["model"], "observations": []}
    callback = hsre_graph_components.generate_legacy if args.mode == "legacy" else hsre_graph_components.generate
    with ai_gateway.scope(args.workspace / f"graph-diagnostics-{args.mode}", user="fixture",
                          hosting_root=args.workspace, purposes={hsre_graph_components.PURPOSE},
                          literature_search=False):
        for row in questions:
            usage, diagnostic = {}, {}
            with pace.slot():
                start = perf_counter()
                observed = callback(row["question"], validate=validate_graph, usage=usage, diagnostics=diagnostic)
                elapsed = round(perf_counter() - start, 4)
            result = {**row, "usage": usage, "diagnostic": diagnostic, "elapsed_seconds": elapsed}
            if args.mode == "legacy":
                result["legacy"] = observed
            else:
                result["component_partial"] = observed
                draft = diagnostic.get("draft")
                audit = {}
                result["deterministic_atomic"] = (
                    hsre_graph_components.compile_graph(row["question"], draft, validate=validate_graph,
                                                        allow_partial=False, diagnostics=audit)
                    if draft is not None else observed)
                result["atomic_validation"] = audit
            data["observations"].append(result)
            print(args.mode, row["id"], row["domain"], observed["status"], observed.get("reason", ""),
                  f"{elapsed:.2f}s", flush=True)
    if hashes["questions"] != digest(QUESTIONS):
        raise ValueError("The interpretation fixture changed during collection.")
    _seal(args.out, data)


def score(args):
    runs = {name: _load_sealed(path) for name, path in
            (("legacy", args.legacy), ("components", args.components))}
    questions = {row["id"]: row for row in read_questions(QUESTIONS)}
    if any(run["hashes"]["questions"] != digest(QUESTIONS) or
           [row["id"] for row in run["observations"]] != list(questions) for run in runs.values()):
        raise ValueError("The sealed interpretation observations do not match the development fixture.")
    labels = {row["id"]: row for row in _read(JUDGMENTS)}
    analyses = {}
    for method in METHODS:
        run = runs["legacy" if method == "legacy" else "components"]
        rows = run["observations"]
        scored = {}
        for row in rows:
            result = score_form(row["question"], simplified(row[method]), labels[row["id"]])
            scored[row["id"]] = result
            row.setdefault("scores", {})[method] = result
        groups = ("overall", *sorted({row["domain"] for row in rows}))
        analyses[method] = {}
        for group in groups:
            chosen = [row for row in rows if group == "overall" or group == row["domain"]]
            analyses[method][group] = {
                "statuses": Counter(row[method]["status"] for row in chosen),
                "mechanically_valid": sum(row[method].get("graph") is not None for row in chosen),
                "issues": Counter(problem.get("reason", problem["stage"]) for row in chosen
                                  for problem in row["diagnostic"].get("errors", ())),
                "model_latency": times(row["diagnostic"].get("inference_seconds") for row in chosen),
                "validation_latency": times(row["diagnostic"].get("validation_seconds") for row in chosen),
                **summary(questions, {row["id"]: scored[row["id"]] for row in chosen}),
            }
        if method != "deterministic_atomic":
            analyses[method]["cost_usd"] = round(sum(row["usage"].get("cost_usd", 0) for row in rows), 8)
    report = {"experiment": "Public-only HSRE graph diagnostics and same-draft construction comparison",
              "judge_sha256": digest(JUDGMENTS), "analyses": analyses, "runs": runs,
              "observation_sha256": {path.name: digest(path) for path in (args.legacy, args.components)}}
    write_json(args.report, report)
    for method, profile in analyses.items():
        entry = profile["overall"]
        print(method, entry["mechanically_valid"], entry["complete_meaning_forms"], entry["issues"], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(required=True)
    run = actions.add_parser("collect")
    run.add_argument("--mode", required=True, choices=("legacy", "components"))
    run.add_argument("--workspace", required=True, type=Path)
    run.add_argument("--out", required=True, type=Path)
    run.set_defaults(action=collect)
    grade = actions.add_parser("score")
    grade.add_argument("--legacy", required=True, type=Path)
    grade.add_argument("--components", required=True, type=Path)
    grade.add_argument("--report", required=True, type=Path)
    grade.set_defaults(action=score)
    args = parser.parse_args()
    args.action(args)


if __name__ == "__main__":
    main()
