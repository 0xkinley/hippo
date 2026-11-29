"""Run a cold, blinded qualification of the frozen PubMed search prototype."""

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
from statistics import mean, median
import sys
import tempfile
from time import perf_counter, sleep
from xml.etree.ElementTree import ParseError

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab import ai_gateway, data_policy, egress, lifecycle, literature_adaptive, literature_discovery
from evolab import literature_search_plan, pubmed_review
from evolab.storage import write_json
from scripts.eval_literature_phase1 import confidence_interval
from scripts.eval_literature_retrieval import metrics


ARMS = ("best_match", "adaptive_structured", "adaptive_question_only")
FOUR_QUERY_CANDIDATES = ("four_query_structured", "four_query_question_only")
FOUR_QUERY_ARMS = (*ARMS, *FOUR_QUERY_CANDIDATES)
_QUESTION_KEYS = {"id", "domain", "question", "fields", "study_type", "paraphrases", "exact_query"}
_PMID = re.compile("[1-9][0-9]{0,11}")
_FIELDS = set(lifecycle.FIELDS)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def frozen_manifest(path):
    freeze = json.loads(path.read_bytes())
    for relative, expected in freeze["files"].items():
        file = ROOT / relative
        if digest(file) != expected:
            raise ValueError(f"Frozen implementation changed: {relative}")
    return freeze


def load_inputs(paths, controls):
    rows = []
    for path in paths:
        rows.extend(json.loads(path.read_bytes()))
    for case in rows:
        if not set(case) <= _QUESTION_KEYS or case.get("exact_query") is not None:
            raise ValueError("Holdout inputs may contain only question fields, with no labels or exact query.")
    if controls is not None:
        rows.extend({k: v for k, v in row.items() if k in _QUESTION_KEYS}
                    for row in json.loads(controls.read_bytes()))
    if not rows or len({row["id"] for row in rows}) != len(rows):
        raise ValueError("Qualification inputs must have distinct IDs.")
    for case in rows:
        if not isinstance(case["question"], str) or not case["question"].strip():
            raise ValueError("Each qualification topic requires a question.")
        if set(case["fields"]) != _FIELDS or any(not isinstance(v, str) for v in case["fields"].values()):
            raise ValueError("The holdout question must carry the same eight fields as Ask.")
        variants = case.get("paraphrases", ())
        if len({row["id"] for row in variants}) != len(variants):
            raise ValueError("Paraphrase IDs must be distinct within each topic.")
        for row in variants:
            if (set(row) != {"id", "question", "fields"} or row["id"] == "original"
                    or not isinstance(row["question"], str) or not row["question"].strip()
                    or set(row["fields"]) != _FIELDS or any(not isinstance(v, str) for v in row["fields"].values())):
                raise ValueError("Each paraphrase requires separate question wording and structured fields.")
    return rows


def hydrate(ids, get, pace):
    if not ids:
        return [], "empty", 0
    pace(.36)
    try:
        records = pubmed_review.parse_records(get("efetch.fcgi", id=",".join(ids), retmode="xml"))
        if set(records) != set(ids):
            raise ValueError("PubMed returned a different set of records.")
        page = [{k: records[pmid][k] for k in ("pmid", "title", "abstract", "journal", "date")} for pmid in ids]
    except (egress.EgressBlocked, data_policy.PolicyViolation):
        return [], "denied", 1
    except (OSError, ValueError, KeyError, TypeError, ParseError):
        return [], "failed", 1
    return page, "ready", 1


def run_arm(arm, case, question, fields, config, *, get=None, pace=sleep):
    if arm in FOUR_QUERY_CANDIDATES:
        from evolab import literature_four_query

        return literature_four_query.search(
            question, fields if arm == "four_query_structured" else None,
            exact_query=case.get("exact_query"), get=get, pace=pace,
        )
    get = get or pubmed_review._get
    exact = case.get("exact_query")
    start = perf_counter()
    if arm == "best_match" or exact:
        query = exact or lifecycle.build_query(fields, {"study_type": case["study_type"]})
        plan = [{"name": "confirmed", "query": query}]
    else:
        fields = fields if arm == "adaptive_structured" else {}
        plan = literature_search_plan.plan(fields, question)
    if len(plan) > config["initial_max_queries"]:
        raise ValueError("The candidate exceeded its frozen initial query budget.")
    planned_at = perf_counter()
    initial = literature_discovery.discover(plan, get=get, limit=config["initial_per_query"], sleeper=pace)
    initial_at = perf_counter()
    decision, extra = None, []
    calls = initial["api_calls"]
    if arm != "best_match" and not exact:
        decision = literature_adaptive.adapt(
            fields, question, receipts=initial["variants"], limit=config["supplemental_max_queries"],
        )
        if decision["variants"]:
            supplemental = literature_discovery.discover(
                decision["variants"], get=get, limit=config["supplemental_per_query"], sleeper=pace,
            )
            extra = supplemental["variants"]
            calls += supplemental["api_calls"]
    receipts = initial["variants"] + extra
    ranked = literature_discovery.merge_ranked(receipts)
    ids = ranked[:config["presented_cap"]]
    ranked_at = perf_counter()
    page, page_status, hydration_calls = hydrate(ids[:config["hydrated_first_page"]], get, pace)
    discovery_errors = sum(item["status"] == "failed" for item in receipts)
    outcome = ("candidates" if ids else "undetermined" if discovery_errors or not receipts else "zero")
    if outcome == "undetermined" and not page:
        page_status = outcome
    result = {
        "outcome": outcome, "page_status": page_status, "first_page": page, "ranked_ids": ids,
        "pool_ids": ranked, "queries": receipts, "adaptive_decision": decision,
        "search_calls": calls, "hydration_calls": hydration_calls, "discovery_errors": discovery_errors,
        "capped_queries": sum(bool(item["capped"]) for item in receipts),
        "planning_seconds": round(planned_at - start, 4),
        "initial_seconds": round(initial_at - planned_at, 4),
        "additional_seconds": round(ranked_at - initial_at, 4),
        "ranked_seconds": round(ranked_at - start, 4),
    }
    # Include serialization of the first screen in the request-to-result timer.
    json.dumps({"ranked_ids": ids, "first_page": page}, allow_nan=False)
    result["end_to_end_seconds"] = round(perf_counter() - start, 4)
    return result


def run(args):
    freeze = frozen_manifest(args.freeze)
    arms = FOUR_QUERY_ARMS if freeze.get("experiment") == "four_query" else ARMS
    fixture_digests = {str(p): digest(p) for p in args.inputs + ([args.controls] if args.controls else [])}
    fixture = load_inputs(args.inputs, args.controls)
    forms = [(case, variant["id"], variant["question"], variant["fields"])
             for case in fixture for variant in (
                 {"id": "original", "question": case["question"], "fields": case["fields"]}, *case.get("paraphrases", ())
             )]
    identity = {"freeze_sha256": digest(args.freeze), "input_sha256": fixture_digests,
                "harness_sha256": digest(Path(__file__).resolve())}
    result = {**identity, "started_at_utc": datetime.now(timezone.utc).isoformat(),
              "configuration": freeze["configuration"], "observations": []}
    if args.out.exists():
        saved = json.loads(args.out.read_bytes())
        if saved.get("finished_at_utc") or any(saved.get(k) != v for k, v in identity.items()):
            raise ValueError("The output already exists. Only matching incomplete observations can be resumed.")
        result = saved
    done = {(row["id"], row["form"]) for row in result["observations"]}
    with tempfile.TemporaryDirectory(prefix="hippo-blind-pubmed-") as workspace:
        for index, (case, form, question, fields) in enumerate(forms):
            if (case["id"], form) in done:
                continue
            order = arms[index % len(arms):] + arms[:index % len(arms)]
            observation = {"id": case["id"], "domain": case["domain"], "form": form, "arms": {}}
            if case.get("exact_query"):
                order = ("best_match", "four_query_structured") if arms == FOUR_QUERY_ARMS else ("best_match",)
            for arm in order:
                moment = perf_counter()
                try:
                    with ai_gateway.scope(workspace):
                        row = run_arm(arm, case, question, fields, freeze["configuration"])
                except (egress.EgressBlocked, data_policy.PolicyViolation):
                    row = {"outcome": "denied", "page_status": "denied", "ranked_ids": [], "pool_ids": [],
                           "first_page": [], "queries": [], "search_calls": None, "hydration_calls": 0,
                           "discovery_errors": 1, "capped_queries": 0, "ranked_seconds": None,
                           "end_to_end_seconds": round(perf_counter() - moment, 4)}
                observation["arms"][arm] = row
            result["observations"].append(observation)
            write_json(args.out, result)
            outcomes = " ".join(f"{arm}={len(row['ranked_ids'])}" for arm, row in observation["arms"].items())
            print(f"{case['id']} / {form} {outcomes}", flush=True)
    frozen_manifest(args.freeze)
    if any(digest(Path(path)) != expected for path, expected in fixture_digests.items()):
        raise ValueError("Qualification inputs changed during retrieval.")
    result["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
    write_json(args.out, result)
    print("Sealed observations", digest(args.out), flush=True)


def times(values):
    ordered = sorted(v for v in values if v is not None)
    if not ordered:
        return {"n": 0, "p50": None, "p95": None}
    return {"n": len(ordered), "p50": median(ordered), "p95": ordered[math.ceil(.95 * len(ordered)) - 1]}


def summarize(observations):
    if not observations:
        return {}
    summaries = {}
    for arm in observations[0]["arms"]:
        rows = [observation["arms"][arm] for observation in observations]
        hydrated = [row for row in rows if row["page_status"] == "ready"]
        summaries[arm] = {
            "questions": len(rows),
            "outcomes": Counter(row["outcome"] for row in rows),
            "page_outcomes": Counter(row["page_status"] for row in rows),
            "ranked_latency": times(row["ranked_seconds"] for row in rows),
            "end_to_end_latency": times(row["end_to_end_seconds"] for row in rows),
            "hydrated_end_to_end_latency": times(row["end_to_end_seconds"] for row in hydrated),
            "over_four_searches": sum((row["search_calls"] or 0) > 4 for row in rows),
            "search_calls": sum(row["search_calls"] or 0 for row in rows),
            "efetch_calls": sum(row["hydration_calls"] for row in rows),
            "median_pool_size": median(len(row["pool_ids"]) for row in rows),
            "hit_at_10": sum(bool(row["metrics"]["recall_at"]["10"]) for row in rows),
            "hit_at_100": sum(bool(row["metrics"]["recall_at"]["100"]) for row in rows),
            "hit_in_pool": sum(bool(row["pool_recall"]) for row in rows),
            "macro_recall_at": {str(k): mean(row["metrics"]["recall_at"][str(k)] for row in rows)
                                for k in (5, 10, 20, 50, 100)},
            "mrr": mean(row["metrics"]["reciprocal_rank"] for row in rows),
        }
        if arm in FOUR_QUERY_CANDIDATES:
            fused = [row["unreranked_metrics"] for row in rows]
            rerank_changes = [row["metrics"]["recall_at"]["10"] - baseline["recall_at"]["10"]
                              for row, baseline in zip(rows, fused)]
            summaries[arm].update({
                "discovery_latency": times(row.get("discovery_seconds") for row in rows),
                "unreranked_hit_at_10": sum(bool(row["recall_at"]["10"]) for row in fused),
                "unreranked_macro_recall_at_10": mean(row["recall_at"]["10"] for row in fused),
                "reranking_macro_recall_at_10_change": {"mean": mean(rerank_changes),
                                                         "bootstrap_95": confidence_interval(rerank_changes)},
                "maximum_search_calls": max(row["search_calls"] or 0 for row in rows),
            })
    return summaries


def paired(originals):
    reports = {}
    for arm in (name for name in originals[0]["arms"] if name != "best_match"):
        empty = [r for r in originals if r["arms"]["best_match"]["outcome"] == "zero"]
        changes = {}
        for depth in ("10", "100"):
            values = [r["arms"][arm]["metrics"]["recall_at"][depth]
                      - r["arms"]["best_match"]["metrics"]["recall_at"][depth] for r in originals]
            changes[depth] = {"mean": mean(values), "bootstrap_95": confidence_interval(values)}
        reports[arm] = {
            "macro_changes": changes, "original_baseline_empty": len(empty),
            "empty_recovered_at_100": sum(bool(r["arms"][arm]["metrics"]["recall_at"]["100"]) for r in empty),
        }
    return reports


def four_query_comparisons(rows):
    comparisons = {}
    for input_mode in ("structured", "question_only"):
        changes = {}
        for depth in ("10", "100"):
            values = [row["arms"][f"four_query_{input_mode}"]["metrics"]["recall_at"][depth]
                      - row["arms"][f"adaptive_{input_mode}"]["metrics"]["recall_at"][depth] for row in rows]
            changes[depth] = {"mean": mean(values), "bootstrap_95": confidence_interval(values)}
        comparisons[input_mode] = changes
    return comparisons


def score(args):
    if digest(args.observations) != args.seal:
        raise ValueError("The observation file does not match its sealed SHA-256.")
    observations = json.loads(args.observations.read_bytes())
    if not observations.get("finished_at_utc"):
        raise ValueError("Finish and seal the live retrieval before grading.")
    labels = {}
    for path in args.judgments:
        for item in json.loads(path.read_bytes()):
            if item["id"] in labels:
                raise ValueError("Reference judgments must be unique by topic.")
            refs = item["references"]
            if (not any(ref["relevance"] == 3 for ref in refs)
                    or len({ref["pmid"] for ref in refs}) != len(refs)
                    or any(not _PMID.fullmatch(ref["pmid"]) or ref["relevance"] not in (2, 3) for ref in refs)):
                raise ValueError("Each topic needs distinct, valid and directly relevant reference IDs.")
            labels[item["id"]] = item
    originals = [r for r in observations["observations"] if r["form"] == "original" and r["domain"] != "synthetic-control"]
    if not originals or {r["id"] for r in originals} != labels.keys():
        raise ValueError("The judgments must match every original holdout topic.")
    controls = [r for r in observations["observations"] if r["domain"] == "synthetic-control"]
    for row in observations["observations"]:
        for arm in row["arms"].values():
            for entry in arm["first_page"]:
                entry["abstract_available"] = bool(entry.pop("abstract"))
            if row["id"] in labels:
                arm["metrics"] = metrics(labels[row["id"]], arm["ranked_ids"])
                arm["pool_recall"] = metrics(labels[row["id"]], arm["pool_ids"])["recall"]
                if "four_query_structured" in row["arms"]:
                    arm["unreranked_metrics"] = metrics(labels[row["id"]], arm.get("unreranked_ids", arm["ranked_ids"]))
    categories = {name: [row for row in originals if row["domain"] == name]
                  for name in sorted({r["domain"] for r in originals})}
    observations["analysis"] = {
        "scored_at_utc": datetime.now(timezone.utc).isoformat(), "sealed_observations_sha256": args.seal,
        "judgment_sha256": {p.name: digest(p) for p in args.judgments},
        "all": summarize(originals), "paired_comparison": paired(originals),
        "by_category": {category: summarize(rows) for category, rows in categories.items()},
        "paraphrases": summarize([r for r in observations["observations"] if r["form"] != "original"]),
        "zero_exact_controls": all(r["arms"]["best_match"]["outcome"] == "zero" for r in controls),
        "exact_control_count": len(controls),
    }
    if "four_query_structured" in originals[0]["arms"]:
        observations["analysis"]["four_query_vs_phase2"] = {
            "all": four_query_comparisons(originals),
            "by_category": {category: four_query_comparisons(rows) for category, rows in categories.items()},
        }
        observations["analysis"]["four_query_controls_passed"] = all(
            r["arms"]["four_query_structured"]["outcome"] == "zero"
            and r["arms"]["four_query_structured"]["search_calls"] == 1 for r in controls
        )
    observations["judgments"] = labels
    write_json(args.out, observations)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(required=True)
    collect = actions.add_parser("run", help="Retrieve results using only the holdout questions.")
    collect.add_argument("inputs", type=Path, nargs="+")
    collect.add_argument("--controls", type=Path)
    collect.add_argument("--freeze", type=Path, required=True)
    collect.add_argument("--out", type=Path, required=True)
    collect.set_defaults(action=run)
    grade = actions.add_parser("score", help="Open the separate labels after sealing the finished observations.")
    grade.add_argument("judgments", type=Path, nargs="+")
    grade.add_argument("--observations", type=Path, required=True)
    grade.add_argument("--seal", required=True)
    grade.add_argument("--out", type=Path, required=True)
    grade.set_defaults(action=score)
    args = parser.parse_args()
    args.action(args)


if __name__ == "__main__":
    main()
