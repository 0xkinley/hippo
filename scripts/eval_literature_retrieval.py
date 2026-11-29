"""Record Hippo's existing Ask → Know PubMed retrieval against public reference sets."""

import argparse
from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
from statistics import mean, median
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab import ai_gateway, lifecycle, pubmed_review, study_types


DEPTHS = (5, 10, 20, 50, 100)


def metrics(case, ids):
    ranks = {pmid: rank for rank, pmid in enumerate(ids, start=1)}
    grades = case.get("judgments", {}) | {ref["pmid"]: ref["relevance"] for ref in case["references"]}
    direct = [pmid for pmid, grade in grades.items() if grade == 3]
    first = min((ranks[pmid] for pmid in direct if pmid in ranks), default=None)
    result = {
        "reference_ranks": {pmid: ranks.get(pmid) for pmid in direct},
        "direct_references": len(direct),
        "recall": mean(pmid in ranks for pmid in direct) if direct else None,
        "reciprocal_rank": (1 / first if first else 0.0) if direct else None,
        "recall_at": {str(k): mean(ranks.get(pmid, math.inf) <= k for pmid in direct)
                      for k in DEPTHS} if direct else {},
        "graded_judgment_fraction_at_10": (sum(pmid in grades for pmid in ids[:10]) / min(10, len(ids))
                                            if ids else None),
    }
    if case.get("graded_relevance"):
        def discounted_gain(values):
            return sum((2 ** grade - 1) / math.log2(rank + 1) for rank, grade in enumerate(values, start=1))
        ideal = discounted_gain(sorted(grades.values(), reverse=True)[:10])
        result["pooled_ndcg_at_10"] = discounted_gain([grades.get(pmid, 0) for pmid in ids[:10]]) / ideal if ideal else None
    return result


def evaluate(case, fields, get, *, best_match=False):
    project_type = case.get("study_type", study_types.CLINICAL)
    query = case.get("exact_query") or lifecycle.build_query(fields, {"study_type": project_type})
    receipt = {
        "query": query, "provider": "PubMed", "sort": "relevance" if best_match else "provider default",
        "api_calls": 0, "api_fees_usd": 0, "returned_ids": [], "usable_ids": [],
    }

    def record(endpoint, **params):
        receipt["api_calls"] += 1
        if best_match:
            params["sort"] = "relevance"
        raw = get(endpoint, **params)
        result = json.loads(raw)["esearchresult"]
        receipt.update(database_count=int(result["count"]), returned_ids=result["idlist"],
                       translation=result.get("querytranslation", ""), warnings=result.get("warninglist", {}))
        return raw

    start = time.monotonic()
    try:
        with tempfile.TemporaryDirectory() as folder, ai_gateway.scope(folder):
            result = pubmed_review._retrieval(Path(folder) / "manifest.json", query, record)["manifest"]
        receipt["usable_ids"] = result["ids"]
        receipt["status"] = "complete" if result["ids"] else "zero"
    except (OSError, ValueError, TypeError, KeyError) as error:
        receipt["status"] = ("truncated" if receipt.get("database_count", 0) > pubmed_review._RETRIEVAL_LIMIT
                             else "failed")
        receipt["error"] = str(error)
    receipt["seconds"] = round(time.monotonic() - start, 4)
    receipt["metrics"] = metrics(case, receipt["usable_ids"])
    omitted = set(receipt["returned_ids"]) - set(receipt["usable_ids"])
    receipt["metrics"]["reference_returned_but_unusable"] = sorted(omitted & receipt["metrics"]["reference_ranks"].keys())
    return receipt


def summarize(rows):
    def group(items):
        scored = [item["metrics"] for item in items if item["metrics"]["recall"] is not None]
        ndcg = [item["metrics"]["pooled_ndcg_at_10"] for item in items
                if item["metrics"].get("pooled_ndcg_at_10") is not None]
        states = [item["status"] for item in items]
        elapsed = sorted(item["seconds"] for item in items)
        return {
            "questions": len(items), "reference_questions": len(scored),
            "zero": states.count("zero"), "truncated": states.count("truncated"), "failed": states.count("failed"),
            "nonempty_without_known_direct_top_10": sum(
                item["status"] == "complete" and item["metrics"]["recall_at"].get("10") == 0 for item in items),
            "macro_recall": mean(m["recall"] for m in scored) if scored else None,
            "macro_recall_at": {str(k): mean(m["recall_at"][str(k)] for m in scored)
                                for k in DEPTHS} if scored else {},
            "mrr": mean(m["reciprocal_rank"] for m in scored) if scored else None,
            "mean_pooled_ndcg_at_10": mean(ndcg) if ndcg else None,
            "median_seconds": median(elapsed),
            "p95_seconds": elapsed[math.ceil(.95 * len(elapsed)) - 1],
            "median_usable_candidates": median(len(item["usable_ids"]) for item in items),
            "api_calls": sum(item["api_calls"] for item in items),
        }

    domains = defaultdict(list)
    primary = [row for row in rows if row["form"] == "original"]
    for row in primary:
        domains[row["domain"]].append(row)
    return {"overall": group(primary), "by_domain": {k: group(v) for k, v in sorted(domains.items())},
            "paraphrases": [{"id": row["id"], "form": row["form"], "status": row["status"],
                             "recall_at_10": row["metrics"]["recall_at"].get("10"),
                             "recall": row["metrics"]["recall"]} for row in rows if row["form"] != "original"]}


def load_cases(paths):
    cases = []
    for path in paths:
        cases.extend(json.loads(path.read_text()))
    if not cases or len({case["id"] for case in cases}) != len(cases):
        raise ValueError("Benchmark case IDs must be distinct and nonempty.")
    return cases


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("benchmarks", type=Path, nargs="+")
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--best-match", action="store_true", help="Isolate the effect of changing PubMed sort order.")
    cli.add_argument("--split", choices=("development", "validation"))
    args = cli.parse_args()
    cases = [case for case in load_cases(args.benchmarks) if not args.split or case["split"] == args.split]
    if not cases:
        cli.error("No cases match the requested split.")
    rows = []
    for case in cases:
        forms = [("original", case["fields"])]
        forms.extend((p["id"], p["fields"]) for p in case.get("paraphrases", []) if isinstance(p, dict) and "fields" in p)
        for form, fields in forms:
            row = evaluate(case, fields, pubmed_review._get, best_match=args.best_match)
            row.update(id=case["id"], domain=case["domain"], form=form)
            rows.append(row)
            print(f"{case['id']} / {form}: {row['status']} · {len(row['usable_ids'])} candidates", flush=True)
            time.sleep(.38)
    result = {"recorded_at_utc": datetime.now(timezone.utc).isoformat(),
              "benchmarks": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in args.benchmarks},
              "measurement": "PubMed ESearch via existing Know retrieval; excludes metadata fetch and screening",
              "summary": summarize(rows), "queries": rows}
    args.out.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
