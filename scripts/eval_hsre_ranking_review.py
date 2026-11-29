"""Blindly assess ungraded papers selected from sealed same-pool ranking runs."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab import hsre_scientific_judging as judging
from scripts.eval_hsre_decoupled import JUDGMENT_FILES, _ModelPacer, _load_sealed, _read, _seal
from scripts.eval_hsre_ranking import _cross_arms, _id, _key, _load_inputs, _model_call, _staged_replay
from scripts.eval_literature_qualification import digest


METHODS = ("observed_baseline", "source", "rrf", "legacy", "bm25", "staged_priority", "staged_priority@50",
           "cross_encoder", "cross_encoder@50", "cross_encoder@100", "cross_encoder@200",
           "cross_bm25@50", "cross_bm25", "pointwise_ordinal", "pointwise_numeric", "listwise", "staged_hybrid",
           "staged_replay")


def _sample(case, orders, excluded, metadata, *, capacity=10):
    arms = []
    for method in sorted(METHODS, key=lambda name: _key(case, name, "review-method")):
        head = (orders.get(method) or {}).get("delivered_ids", ())
        options = [pid for pid in head if pid not in excluded]
        arms.append(sorted(options, key=lambda pid: _key(case, pid, "review-sample")))
    chosen = []
    while len(chosen) < capacity:
        before = len(chosen)
        for arm in arms:
            for pid in arm:
                if pid not in chosen and metadata.get(pid, {}).get("title"):
                    chosen.append(pid)
                    break
            if len(chosen) == capacity:
                break
        if len(chosen) == before:
            break
    return chosen


def review(args):
    freeze, records, inputs = _load_inputs(args)
    cases = {_id(case): case for case in freeze["cases"]}
    sources = {name: path for name in ("deterministic", "scientific", "cross")
               if (path := getattr(args, name)) is not None}
    orders = {_id(case): {} for case in freeze["cases"]}
    for name, path in sources.items():
        ranked = _load_sealed(path)
        if name == "cross":
            if {"freeze": ranked["freeze_sha256"], "metadata": ranked["metadata_sha256"]} != inputs:
                raise ValueError("Cross-Encoder receipts differ from the review freeze.")
            for identity, arms in _cross_arms(cases, records, ranked).items():
                orders[identity].update(arms)
        else:
            if ranked["inputs"] != inputs or list(map(_id, ranked["observations"])) != list(cases):
                raise ValueError("Ranked observations differ from the review freeze.")
            for row in ranked["observations"]:
                orders[_id(row)].update(row["arms"])
                if name == "scientific":
                    orders[_id(row)]["staged_replay"] = _staged_replay(
                        cases[_id(row)], {**row, "arms": orders[_id(row)]}, records)
    if args.out.exists():
        raise ValueError("Choose a new masked review output path.")
    excluded = {entry["id"]: (set(entry.get("judgments", {})) |
                               {paper["pmid"] for paper in entry["references"]})
                for path in JUDGMENT_FILES for entry in _read(path)}
    if args.previous:
        previous = _read(args.previous)
        for item in previous["masked_review"]["judgments"]:
            if item["question_id"] in excluded:
                excluded[item["question_id"]].add(item["paper_id"])
    originals = [case for case in cases.values() if case["form"] == "original"]
    surgery = sorted((case for case in originals if case["domain"] == "surgery"),
                     key=lambda case: _key(case, "sample", "review-sample"))[:2]
    panel = [*surgery, *(case for case in originals if case["domain"] != "surgery")]
    rate = _ModelPacer(args.workspace)

    def observe(case):
        candidate_ids = _sample(case, orders[_id(case)], excluded[case["id"]], records)
        result = _model_call(case, "review", candidate_ids, records, rate, args.workspace,
                             "independent-sampled-review")
        print(case["id"], result["status"], len(result["judgments"]), flush=True)
        return {"id": case["id"], "form": case["form"], "domain": case["domain"], **result}

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        observations = list(pool.map(observe, panel))
    labels = Counter(item["label"] for row in observations for item in row["judgments"].values())
    print(dict(labels), flush=True)
    usage = [row["usage"] for row in observations if "cost_usd" in row["usage"]]
    _seal(args.out, {"inputs": inputs, "sources_sha256": {name: digest(path) for name, path in sources.items()},
                     "method": "Arm-, rank- and identifier-masked automated review by OpenAI. "
                               "Two surgery questions and both originals from each other domain. "
                               "Up to ten previously ungraded papers per question across method slates.",
                     "reviewer_type": "automated", "observations": observations, "labels": labels,
                     "model_calls": len(usage), "estimated_cost_usd": sum(entry["cost_usd"] for entry in usage)})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("freeze", "metadata", "deterministic", "workspace", "out"):
        parser.add_argument(f"--{arg}", type=Path, required=True)
    for arg in ("scientific", "cross", "previous"):
        parser.add_argument(f"--{arg}", type=Path)
    parser.add_argument("--workers", type=int, default=3)
    review(parser.parse_args())


if __name__ == "__main__":
    main()
