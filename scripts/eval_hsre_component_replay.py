"""Replay a compiler change on sealed public model drafts without calling a provider."""

import argparse
from collections import Counter
from pathlib import Path
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab import hsre_graph_components
from evolab.storage import write_json
from scripts.eval_hsre_component_graph import JUDGMENTS, QUESTIONS
from scripts.eval_hsre_decoupled import _load_sealed, _read
from scripts.eval_hsre_interpretation import score_form, summary
from scripts.eval_hsre_local_graph import read_questions, simplified
from scripts.eval_literature_qualification import digest, times
from scripts.validate_hsre_question_graph import validate_graph


METHODS = {"deterministic_atomic": False, "component_partial": True}


def run(observations, out):
    sealed = _load_sealed(observations)
    fixture = read_questions(QUESTIONS)
    rows = sealed["observations"]
    question_hash = digest(QUESTIONS)
    if (sealed["hashes"]["questions"] != question_hash or len(rows) != len(fixture) or any(
            any(observed[key] != expected[key] for key in ("id", "question", "domain"))
            for observed, expected in zip(rows, fixture))):
        raise ValueError("Sealed inputs must match the original public interpretation fixture.")
    if out.exists():
        raise FileExistsError("Choose a new component replay output path.")
    constructor = Path(hsre_graph_components.__file__)
    replay_hash = digest(constructor)
    captures = []
    for row in rows:
        record = {key: row[key] for key in ("id", "domain", "question")}
        draft = row["diagnostic"].get("draft")
        record["before"] = {method: row[method] for method in METHODS}
        record["after"] = {}
        record["construction_seconds"] = {}
        for method, allow_partial in METHODS.items():
            started = perf_counter()
            record["after"][method] = (
                hsre_graph_components.compile_graph(row["question"], draft, validate=validate_graph,
                                                    allow_partial=allow_partial)
                if draft is not None else row[method])
            record["construction_seconds"][method] = round(perf_counter() - started, 6)
        captures.append(record)
    if digest(constructor) != replay_hash or digest(QUESTIONS) != question_hash:
        raise ValueError("Replay inputs changed during compilation.")

    labels = {row["id"]: row for row in _read(JUDGMENTS)}
    forms = {row["id"]: row for row in fixture}
    groups = ("overall", *sorted({row["domain"] for row in captures}))
    comparisons = {}
    for mode in ("before", "after"):
        comparisons[mode] = {}
        for method in METHODS:
            results = {row["id"]: score_form(row["question"], simplified(row[mode][method]), labels[row["id"]])
                       for row in captures}
            comparisons[mode][method] = {}
            for group in groups:
                selected = [row for row in captures if group == "overall" or row["domain"] == group]
                comparisons[mode][method][group] = {
                    "mechanically_valid": sum(bool(row[mode][method].get("graph")) for row in selected),
                    "statuses": Counter(row[mode][method]["status"] for row in selected),
                    "issues": Counter(issue["reason"] for row in selected
                                      for issue in row[mode][method].get("unresolved_criteria", [])),
                    **summary(forms, {row["id"]: results[row["id"]] for row in selected}),
                }
                if mode == "after":
                    comparisons[mode][method][group]["construction_latency"] = times(
                        row["construction_seconds"][method] for row in selected)
    report = {
        "experiment": "Same-draft public graph compiler replay",
        "model_calls": 0,
        "source_sha256": {"before": sealed["hashes"]["implementation"], "after": replay_hash,
                          "replay": digest(Path(__file__))},
        "observation_sha256": digest(observations),
        "question_sha256": question_hash,
        "judgment_sha256": digest(JUDGMENTS),
        "comparisons": comparisons,
        "observations": captures,
    }
    write_json(out, report)
    for mode, results in comparisons.items():
        for method, groups in results.items():
            analysis = groups["overall"]
            print(mode, method, "graph", analysis["mechanically_valid"], "full meaning",
                  analysis["complete_meaning_forms"], "statuses", analysis["statuses"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--observations", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    run(args.observations, args.out)


if __name__ == "__main__":
    main()
