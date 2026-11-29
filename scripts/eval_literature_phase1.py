"""Compare an isolated scientific search with the existing PubMed Best Match query."""

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import random
import sys

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab import ai_gateway, egress, lifecycle, literature_discovery, literature_search_plan, study_types
from scripts.eval_literature_retrieval import load_cases, metrics, summarize


RANKED_LIMIT = 100
QUERY_LIMIT = 4


def evaluate(case, form, fields, question, checkpoint_dir):
    exact = case.get("exact_query")
    original = exact or lifecycle.build_query(fields, {"study_type": case.get("study_type", study_types.CLINICAL)})
    strategies = literature_search_plan.plan(fields, question, exact_query=exact)
    if not 1 <= len(strategies) <= QUERY_LIMIT:
        raise ValueError("The query plan must have one to four strategies.")
    if exact and [item["query"] for item in strategies] != [exact]:
        raise ValueError("The planner changed a researcher-supplied exact query.")
    fingerprint = hashlib.sha256(json.dumps([case["id"], form], ensure_ascii=False).encode()).hexdigest()

    def retrieval(variants, tag):
        checkpoint = checkpoint_dir / f"{fingerprint}-{tag}.json"
        started = datetime.now(timezone.utc)
        try:
            result = literature_discovery.discover(variants, checkpoint=checkpoint, limit=RANKED_LIMIT)
        except egress.EgressBlocked:
            result = {
                "ids": [], "status": "denied", "outcome": "undetermined", "capped": False,
                "retryable": False, "api_calls": None,
                "variants": [{**variant, "ids": [], "status": "not_reported"} for variant in variants],
            }
        return result, (datetime.now(timezone.utc) - started).total_seconds()

    with ai_gateway.scope(checkpoint_dir):
        baseline, baseline_seconds = retrieval([{"name": "confirmed", "query": original}], "baseline")
        if exact:
            candidate, candidate_seconds = baseline, baseline_seconds
        else:
            candidate, candidate_seconds = retrieval(strategies, "candidate")

    def arm(result, ids, elapsed):
        ranks = ids[:RANKED_LIMIT]
        usable = result["outcome"] in ("candidates", "zero")
        return {
            "status": "failed" if not usable else "complete" if ranks else "zero",
            "execution_status": result["status"], "outcome": result["outcome"],
            "capped": result["capped"], "retryable": result["retryable"],
            "usable_ids": ranks, "pool_size": len(ids), "seconds": round(elapsed, 4),
            "api_calls": result["api_calls"] or 0, "metrics": metrics(case, ranks),
            "pool_recall": metrics(case, ids)["recall"],
        }

    first_seen = list(dict.fromkeys(pmid for receipt in candidate["variants"] for pmid in receipt["ids"]))
    interleaved = literature_discovery.interleave_ranked(candidate["variants"])
    core = candidate["variants"][0]["ids"]
    return {
        "id": case["id"], "domain": case["domain"], "split": case["split"], "form": form,
        "baseline": arm(baseline, baseline["ids"], baseline_seconds),
        "candidate": arm(candidate, candidate["ids"], candidate_seconds),
        "core_only": metrics(case, core[:RANKED_LIMIT]),
        "first_seen_union": metrics(case, first_seen[:RANKED_LIMIT]),
        "interleaved": metrics(case, interleaved[:RANKED_LIMIT]),
        "baseline_queries": baseline["variants"],
        "candidate_queries": candidate["variants"],
    }


def confidence_interval(values):
    rng = random.Random(144)
    replicates = sorted(sum(rng.choices(values, k=len(values))) / len(values) for _ in range(2000))
    return [replicates[49], replicates[1949]]


def compare(rows):
    originals = [row for row in rows if row["form"] == "original" and row["domain"] != "synthetic-control"]
    if not originals:
        return {}
    scored = [row for row in originals if row["baseline"]["metrics"]["direct_references"]]
    empty = [row for row in scored if row["baseline"]["status"] == "zero"]

    def form(arm):
        return [{"id": row["id"], "domain": row["domain"], "form": row["form"], **row[arm]} for row in originals]

    def decisive(row, arm, depth):
        return row[arm]["metrics"]["recall_at"][str(depth)]

    return {
        "baseline": summarize(form("baseline")),
        "candidate": summarize(form("candidate")),
        "execution": {arm: {
            "statuses": Counter(row[arm]["execution_status"] for row in originals),
            "with_provider_limits": sum(row[arm]["capped"] for row in originals),
            "with_retryable_errors": sum(row[arm]["retryable"] for row in originals),
            "known_reference_pool_recall": sum(row[arm]["pool_recall"] for row in scored) / len(scored) if scored else None,
            "with_direct_top_10": sum(bool(decisive(row, arm, 10)) for row in scored),
        } for arm in ("baseline", "candidate")},
        "paraphrases": [{
            "id": row["id"],
            "baseline_candidates": row["baseline"]["pool_size"],
            "candidate_candidates": row["candidate"]["pool_size"],
            "baseline_recall_at_10": row["baseline"]["metrics"]["recall_at"].get("10"),
            "candidate_recall_at_10": row["candidate"]["metrics"]["recall_at"].get("10"),
            "baseline_recall_at_100": row["baseline"]["metrics"]["recall_at"].get("100"),
            "candidate_recall_at_100": row["candidate"]["metrics"]["recall_at"].get("100"),
        } for row in rows if row["form"] != "original"],
        "paired_gains": {
            str(depth): {"mean": sum(deltas) / len(deltas), "bootstrap_95_percent": confidence_interval(deltas)}
            for depth in (10, 100) if (deltas := [decisive(row, "candidate", depth) - decisive(row, "baseline", depth)
                                               for row in scored])
        },
        "baseline_empty_reference_questions": len(empty),
        "baseline_empty_recovered_at_100": sum(bool(decisive(row, "candidate", 100)) for row in empty),
        "ablation_macro_recall": {
            method: {str(k): sum(row[method]["recall_at"][str(k)] for row in scored) / len(scored)
                     for k in (10, 100)}
            for method in ("core_only", "first_seen_union", "interleaved") if scored
        },
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("benchmarks", nargs="+", type=Path)
    cli.add_argument("--split", choices=("development", "validation"))
    cli.add_argument("--out", required=True, type=Path)
    cli.add_argument("--checkpoints", required=True, type=Path)
    args = cli.parse_args()
    cases = [case for case in load_cases(args.benchmarks) if not args.split or case["split"] == args.split]
    if not cases:
        cli.error("No cases match the requested split.")
    args.checkpoints.mkdir(parents=True, exist_ok=True)
    paths = [Path(__file__).resolve(), Path(literature_search_plan.__file__), Path(literature_discovery.__file__)]
    result = {
        "started_at_utc": datetime.now(timezone.utc).isoformat(),
        "benchmarks": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in args.benchmarks},
        "implementation": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths},
        "max_ranked_candidates": RANKED_LIMIT, "max_candidate_queries": QUERY_LIMIT, "queries": [],
    }
    for case in cases:
        forms = [("original", case["fields"], case["question"])]
        forms.extend((p["id"], p["fields"], p["question"]) for p in case.get("paraphrases", [])
                     if isinstance(p, dict) and "fields" in p)
        for form, fields, question in forms:
            row = evaluate(case, form, fields, question, args.checkpoints)
            result["queries"].append(row)
            print(f"{row['id']} / {form}: {row['baseline']['pool_size']} → {row['candidate']['pool_size']} candidates",
                  flush=True)
    result["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
    result["summary"] = {"all": compare(result["queries"])} | {
        split: compare([row for row in result["queries"] if row["split"] == split])
        for split in ("development", "validation")
    }
    args.out.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
