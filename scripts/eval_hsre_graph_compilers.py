"""Run isolated paired PubMed diagnostics on the same reviewed question graphs."""

import argparse
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
from statistics import mean, median
import sys
import tempfile
from time import perf_counter, sleep

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab import ai_gateway, data_policy, egress, literature_discovery
from evolab.literature_four_query import _fetch, _get_once
from evolab.storage import write_json
from scripts.eval_hsre_oracles import _checked
from scripts.eval_literature_phase1 import confidence_interval
from scripts.eval_literature_qualification import digest, frozen_manifest, times
from scripts.eval_literature_retrieval import metrics
from scripts.hsre_graph_compilers import compile_plans
from scripts.validate_hsre_question_graph import validate_graph


ARMS = ("flat_phase1", "typed_atm", "typed_tiab")
QUERY_BUDGET = 4
PER_QUERY = 100
SCREEN = 10


def load_reviewed(question_file, graph_file):
    questions = json.loads(question_file.read_bytes())
    graphs = json.loads(graph_file.read_bytes())
    index = {row["case_id"]: row["graph"] for row in graphs}
    if not questions or len(index) != len(graphs) or len(index) != len(questions) or set(index) != {q["id"] for q in questions}:
        raise ValueError("The reviewed graph packet must contain exactly one graph for each question.")
    for row in questions:
        if set(row) != {"id", "domain", "question"}:
            raise ValueError("Collection accepts only case IDs, domains, question wording, and graphs.")
        validate_graph(index[row["id"]], expected_wording=row["question"])
    return [(row, index[row["id"]]) for row in questions]


def _plans(graph):
    isolated = deepcopy(graph)
    plans = compile_plans(isolated)
    if isolated != graph or set(plans) != set(ARMS):
        raise ValueError("Comparison requires immutable inputs and the registered compiler arms.")
    shared_lexicon = {}
    constraints = {constraint["id"] for constraint in graph["constraints"]}
    for arm, routes in plans.items():
        terms = [_checked(route["query"]) for route in routes]
        if len(terms) > QUERY_BUDGET or len(set(terms)) != len(terms):
            raise ValueError(f"{arm} must produce distinct queries within the common request budget.")
        for route in routes:
            for identifier, term in route["lexicon"].items():
                if shared_lexicon.setdefault(identifier, term) != term:
                    raise ValueError("A compiler changed the shared lexical rendering of an entity.")
            if {r["constraint_id"] for r in route["relaxations"] if "constraint_id" in r} != constraints:
                raise ValueError("Compiled routes must record every attached discovery constraint.")
    atm, title_abstract = (plans[arm] for arm in ("typed_atm", "typed_tiab"))
    if [{k: v for k, v in route.items() if k != "query"} for route in atm] != [
            {k: v for k, v in route.items() if k != "query"} for route in title_abstract]:
        raise ValueError("The typed rendering controls must use the same plans apart from query syntax.")
    return plans


def _retrieve(plan, get, pace):
    start = perf_counter()
    receipts = []
    for item in plan:
        try:
            stage = literature_discovery.discover([item], get=get, sleeper=pace, limit=PER_QUERY)
            receipts.extend(stage["variants"])
        except (egress.EgressBlocked, data_policy.PolicyViolation):
            receipts.append({**item, "provider": "PubMed", "status": "denied", "ids": [], "capped": None,
                             "total": None, "translation": "", "warnings": {}})
    ids = literature_discovery.merge_ranked(receipts)
    failures = sum(receipt["status"] != "complete" for receipt in receipts)
    return {"receipts": receipts, "pool_ids": ids, "search_requests": len(receipts), "failures": failures,
            "search_seconds": round(perf_counter() - start, 4),
            "outcome": "candidates" if ids else "undetermined" if failures or not receipts else "zero"}


def collect(args, *, get=_get_once, pace=sleep):
    freeze = frozen_manifest(args.freeze)
    identity = {"questions_sha256": digest(args.questions), "graphs_sha256": digest(args.graphs),
                "freeze_sha256": digest(args.freeze)}
    if any(identity[key] != freeze[key] for key in ("questions_sha256", "graphs_sha256")):
        raise ValueError("Input packet differs from the frozen question and graph hashes.")
    rows = [(q, _plans(g)) for q, g in load_reviewed(args.questions, args.graphs)]
    result = {**identity, "started_at_utc": datetime.now(timezone.utc).isoformat(), "observations": []}
    if args.out.exists():
        saved = json.loads(args.out.read_bytes())
        if saved.get("finished_at_utc") or any(saved.get(key) != value for key, value in identity.items()):
            raise ValueError("Only matching incomplete observations can be resumed.")
        result = saved
    done = {row["id"] for row in result["observations"]}
    with tempfile.TemporaryDirectory(prefix="hsre-paired-compilers-") as workspace, ai_gateway.scope(workspace):
        for index, (q, plans) in enumerate(rows):
            if q["id"] in done:
                continue
            rotation = index % len(ARMS)
            arm_order = (*ARMS[rotation:], *ARMS[:rotation])
            observations = {arm: _retrieve(plans[arm], get, pace) for arm in arm_order}
            ids = list(dict.fromkeys(pmid for arm in ARMS for pmid in observations[arm]["pool_ids"][:SCREEN]))
            records, metadata_status, metadata_calls = _fetch(ids, get, pace)
            page = {pmid: {key: records[pmid][key] for key in ("title", "abstract")} for pmid in ids if pmid in records}
            result["observations"].append({"id": q["id"], "domain": q["domain"], "arms": observations,
                                           "top_records": page, "metadata_status": metadata_status,
                                           "metadata_calls": metadata_calls})
            write_json(args.out, result)
            totals = " ".join(f"{arm}={len(observations[arm]['pool_ids'])}" for arm in ARMS)
            print(q["id"], totals, flush=True)
    frozen_manifest(args.freeze)
    if (digest(args.freeze), digest(args.questions), digest(args.graphs)) != (
            identity["freeze_sha256"], identity["questions_sha256"], identity["graphs_sha256"]):
        raise ValueError("Frozen files changed during retrieval.")
    result["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
    write_json(args.out, result)
    print("Sealed observations", digest(args.out), flush=True)


def _summaries(rows):
    data = {}
    for arm in ARMS:
        subset = [row["arms"][arm] for row in rows]
        data[arm] = {
            "topics": len(subset), "outcomes": Counter(item["outcome"] for item in subset),
            "hit_at_10": sum(bool(item["scores"]["recall_at"]["10"]) for item in subset),
            "hit_at_100": sum(bool(item["scores"]["recall_at"]["100"]) for item in subset),
            "hit_in_pool": sum(bool(item["scores"]["recall"]) for item in subset),
            "hit_in_first_two_route_pool": sum(bool(item["two_route_scores"]["recall"]) for item in subset),
            "hit_in_common_request_pool": sum(bool(item["common_budget_scores"]["recall"]) for item in subset),
            "macro_recall_at": {depth: mean(item["scores"]["recall_at"][depth] for item in subset)
                                for depth in ("10", "100")},
            "full_pool_macro_recall": mean(item["scores"]["recall"] for item in subset),
            "direct_papers_in_pool": len({pmid for item in subset for pmid, rank in
                                         item["scores"]["reference_ranks"].items() if rank is not None}),
            "unique_direct_papers_vs_other_arms": len({pmid for item in subset for pmid in item["direct_unique"]}),
            "total_search_requests": sum(item["search_requests"] for item in subset),
            "per_topic_requests": Counter(item["search_requests"] for item in subset),
            "search_failures": sum(item["failures"] for item in subset),
            "median_pool_size": median(len(item["pool_ids"]) for item in subset),
            "discovery_latency": times(item["search_seconds"] for item in subset),
        }
    return data


def _comparisons(rows):
    result = {}
    for arm, baseline in (("typed_atm", "flat_phase1"), ("typed_tiab", "typed_atm")):
        changes = {}
        for depth in ("10", "100"):
            values = [row["arms"][arm]["scores"]["recall_at"][depth] -
                      row["arms"][baseline]["scores"]["recall_at"][depth] for row in rows]
            changes[depth] = {"mean": mean(values), "bootstrap_95": confidence_interval(values)}
        result[f"{arm}_vs_{baseline}"] = changes
    return result


def score(args):
    if digest(args.observations) != args.seal:
        raise ValueError("The observations do not match the retrieval seal.")
    result = json.loads(args.observations.read_bytes())
    if not result.get("finished_at_utc"):
        raise ValueError("Finish and seal retrieval before opening judgments.")
    labels = {row["id"]: row for path in args.judgments for row in json.loads(path.read_bytes())}
    for row in result["observations"]:
        label = labels[row["id"]]
        arms = row["arms"]
        common = min(len(item["receipts"]) for item in arms.values())
        row["common_request_count"] = common
        for arm, data in arms.items():
            data["scores"] = metrics(label, data["pool_ids"])
            data["two_route_scores"] = metrics(label, literature_discovery.merge_ranked(data["receipts"][:2]))
            data["common_budget_scores"] = metrics(label, literature_discovery.merge_ranked(data["receipts"][:common]))
            other = {pmid for name, alt in arms.items() if name != arm for pmid in alt["pool_ids"]}
            data["direct_unique"] = [pmid for pmid, rank in data["scores"]["reference_ranks"].items()
                                     if rank is not None and pmid not in other]
        for paper in row["top_records"].values():
            paper["abstract_available"] = bool(paper.pop("abstract"))
    rows = result["observations"]
    surgery = [row for row in rows if row["domain"] == "surgery"]
    result["analysis"] = {"all": _summaries(rows), "surgery": _summaries(surgery), "paired_all": _comparisons(rows),
                          "paired_surgery": _comparisons(surgery), "seal_sha256": args.seal,
                          "judgment_sha256": {path.name: digest(path) for path in args.judgments}}
    write_json(args.out, result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(required=True)
    run = actions.add_parser("run")
    run.add_argument("--questions", required=True, type=Path)
    run.add_argument("--graphs", required=True, type=Path)
    run.add_argument("--freeze", required=True, type=Path)
    run.add_argument("--out", required=True, type=Path)
    run.set_defaults(action=collect)
    grade = actions.add_parser("score")
    grade.add_argument("--observations", required=True, type=Path)
    grade.add_argument("--seal", required=True)
    grade.add_argument("--judgments", required=True, nargs="+", type=Path)
    grade.add_argument("--out", required=True, type=Path)
    grade.set_defaults(action=score)
    args = parser.parse_args()
    args.action(args)


if __name__ == "__main__":
    main()
