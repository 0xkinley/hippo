"""Probe historical PubMed candidate caps without changing queries or ranking pools."""

import argparse
from collections import Counter
from pathlib import Path
import sys
from time import perf_counter, sleep

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab import ai_gateway, data_policy, egress, literature_discovery, literature_four_query
from evolab.storage import write_json
from scripts.eval_hsre_decoupled import JUDGMENT_FILES, _load_sealed, _read, _seal, _utc
from scripts.eval_literature_qualification import digest


ALLOWED_DIAGNOSTIC_DEPTH = 9999
REPORT_DEPTHS = (100, 500, 1000, ALLOWED_DIAGNOSTIC_DEPTH)
_DIAGNOSTIC = (
    "Select previously exposed misses retrospectively using reference labels, then reuse their exact "
    "successful capped PubMed Best Match queries. Labels are excluded from query instructions and "
    "provider requests. This diagnostic does not change the ranking experiment's candidate pools."
)


def _labels(paths):
    return {row["id"]: {reference["pmid"] for reference in row["references"] if reference["relevance"] == 3}
            for path in paths for row in _read(path)}


def _available(frozen):
    for row in frozen["cases"]:
        if row["form"] != "original":
            continue
        for index, receipt in enumerate(row["answer"]["pubmed_queries"], start=1):
            if receipt["status"] == "complete" and receipt["capped"] and receipt.get("provider") == "PubMed":
                yield row, index, receipt


def _route(row, index, receipt):
    return {"id": row["id"], "domain": row["domain"], "index": index, "query": receipt["query"],
            "original_translation": receipt.get("translation", ""),
            "original_total": receipt["total"], "original_ids": receipt["ids"],
            "requested_depth": ALLOWED_DIAGNOSTIC_DEPTH}


def plan(args):
    frozen = _load_sealed(args.freeze)
    labels = _labels(args.judgments)
    misses = {
        row["id"] for row in frozen["cases"] if row["form"] == "original"
        and not labels[row["id"]].intersection(row["answer"]["ranked_ids"])
    }
    routes = [_route(row, index, receipt) for row, index, receipt in _available(frozen) if row["id"] in misses]
    if args.out.exists() or not routes:
        raise ValueError("Choose a new plan path with capped routes to probe.")
    _seal(args.out, {"started_at_utc": _utc(), "policy": _DIAGNOSTIC, "freeze_sha256": digest(args.freeze),
                     "judgments_sha256": {path.name: digest(path) for path in args.judgments},
                     "all_missed_cases": sorted(misses), "routes": routes})
    print(f"Planned {len(routes)} existing capped routes across {len({route['id'] for route in routes})} misses.",
          flush=True)


def _retrieve(route, get=literature_four_query._get_once):
    started = perf_counter()
    payload = {}

    def transport(endpoint, **parameters):
        if (endpoint != "esearch.fcgi" or parameters["term"] != route["query"]
                or parameters["retmax"] != route["requested_depth"] or parameters["sort"] != "relevance"):
            raise ValueError("The diagnostic can only reuse the frozen PubMed route and depth.")
        raw = get(endpoint, **parameters)
        payload["response_bytes"] = len(raw)
        return raw

    try:
        current = literature_discovery._search(route["query"], route["requested_depth"], transport)
    except (egress.EgressBlocked, data_policy.PolicyViolation):
        current = {"status": "denied", "ids": []}
    except (OSError, ValueError, TypeError, KeyError) as error:
        current = {"status": "failed", "ids": [], "error_type": type(error).__name__}
    old = route["original_ids"]
    observed_prefix = current["ids"][:len(old)]
    return {
        **route, "retrieved": current, "requests": 1, "response_bytes": payload.get("response_bytes", 0),
        "elapsed_seconds": round(perf_counter() - started, 5),
        "exact_original_prefix": observed_prefix == old, "original_prefix_overlap": len(set(old) & set(observed_prefix)),
        "translation_unchanged": current.get("translation") == route["original_translation"],
    }


def run(args):
    frozen = _load_sealed(args.freeze)
    selected = _load_sealed(args.plan)
    if args.out.exists() or selected["freeze_sha256"] != digest(args.freeze):
        raise ValueError("Supply the matching freeze and a new observation path.")
    available = {(row["id"], index): _route(row, index, receipt)
                 for row, index, receipt in _available(frozen)}
    if any(available.get((row["id"], row["index"])) != row for row in selected["routes"]):
        raise ValueError("The plan contains a changed or formerly uncapped query.")
    if len({(row["id"], row["index"]) for row in selected["routes"]}) != len(selected["routes"]):
        raise ValueError("The plan repeats a query route.")
    started = perf_counter()
    started_at = _utc()
    routes = []
    with ai_gateway.scope(args.workspace, user="fixture", literature_search=True):
        for row in selected["routes"]:
            sleep(0.36)
            receipt = _retrieve(row)
            routes.append(receipt)
            print(row["id"], row["index"], receipt["retrieved"]["status"], len(receipt["retrieved"]["ids"]),
                  "exact prefix", receipt["exact_original_prefix"], flush=True)
    _seal(args.out, {"started_at_utc": started_at, "policy": _DIAGNOSTIC, "plan_sha256": digest(args.plan),
                     "freeze_sha256": digest(args.freeze), "elapsed_seconds": round(perf_counter() - started, 5),
                     "routes": routes})


def _score_route(receipt, refs):
    recovered = []
    original_depth = len(receipt["original_ids"])
    exact = receipt["exact_original_prefix"] and receipt["translation_unchanged"]
    for position, identifier in enumerate(receipt["retrieved"]["ids"], start=1):
        if identifier not in refs:
            continue
        if position <= original_depth:
            inference = "within_current_prefix_provider_drift"
        elif exact:
            inference = "below_stable_original_prefix"
        else:
            inference = "below_current_prefix_with_provider_drift"
        recovered.append({"id": identifier, "current_source_rank": position, "classification": inference})
    return recovered


def score(args):
    selected = _load_sealed(args.plan)
    observed = _load_sealed(args.observations)
    if args.out.exists() or observed["plan_sha256"] != digest(args.plan):
        raise ValueError("Supply the matching plan and a new score path.")
    if selected["judgments_sha256"] != {path.name: digest(path) for path in args.judgments}:
        raise ValueError("Judgments changed after selecting the diagnostic cohort.")
    if len(observed["routes"]) != len(selected["routes"]) or any(
        {key: receipt[key] for key in route} != route
        for receipt, route in zip(observed["routes"], selected["routes"])
    ):
        raise ValueError("Observed route settings differ from the sealed plan.")
    labels = _labels(args.judgments)
    routes = [{**row, "known_direct_recovered": _score_route(row, labels[row["id"]])} for row in observed["routes"]]
    recovery = Counter(hit["classification"] for row in routes for hit in row["known_direct_recovered"])
    depth_recovery = {}
    for depth in REPORT_DEPTHS:
        recovered = [(route["id"], hit) for route in routes for hit in route["known_direct_recovered"]
                     if hit["current_source_rank"] <= depth]
        depth_recovery[str(depth)] = {
            "cases": len({identifier for identifier, _ in recovered}),
            "unique_known_direct_papers": len({hit["id"] for _, hit in recovered}),
            "route_recoveries": len(recovered),
            "cases_with_below_stable_prefix_hit": len({
                identifier for identifier, hit in recovered
                if hit["classification"] == "below_stable_original_prefix"
            }),
        }
    result = {
        "policy": _DIAGNOSTIC, "judgment_sha256": selected["judgments_sha256"],
        "plan_sha256": digest(args.plan), "observations_sha256": digest(args.observations),
        "elapsed_seconds": observed["elapsed_seconds"],
        "requested_attempts": sum(row["requests"] for row in routes),
        "egress_denied": sum(row["retrieved"]["status"] == "denied" for row in routes),
        "observed_provider_responses": sum(bool(row["response_bytes"]) for row in routes),
        "response_bytes": sum(row["response_bytes"] for row in routes),
        "original_misses": len(selected["all_missed_cases"]), "cases_probed": len({row["id"] for row in routes}),
        "routes_completed": sum(row["retrieved"]["status"] == "complete" for row in routes),
        "routes_with_exact_original_prefix": sum(row["exact_original_prefix"] for row in routes),
        "cases_with_reference_recovered": len({row["id"] for row in routes if row["known_direct_recovered"]}),
        "recovered_route_occurrences": dict(recovery),
        "known_direct_recovery_within_current_prefix": depth_recovery,
        "limits": (
            "A matching prefix and query translation strengthen the cap explanation. Changes in ordering or "
            "translation prevent reconstructing the exact historical full list. A miss through the measured "
            "depth does not establish absence from PubMed or causal responsibility of any terminology choice. "
            "Egress-denied requests never reached a provider, so their absence of recovered references "
            "is not evidence about ranking or candidate depth."
        ),
        "routes": routes,
    }
    write_json(args.out, result)
    print("Recovered:", result["cases_with_reference_recovered"], "cases", result["recovered_route_occurrences"],
          flush=True)
    print("Depths:", depth_recovery, flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(required=True)
    planning = commands.add_parser("plan")
    planning.add_argument("--freeze", required=True, type=Path)
    planning.add_argument("--judgments", nargs="+", type=Path, default=JUDGMENT_FILES)
    planning.add_argument("--out", required=True, type=Path)
    planning.set_defaults(action=plan)
    search = commands.add_parser("run")
    search.add_argument("--freeze", required=True, type=Path)
    search.add_argument("--plan", required=True, type=Path)
    search.add_argument("--workspace", required=True, type=Path)
    search.add_argument("--out", required=True, type=Path)
    search.set_defaults(action=run)
    grading = commands.add_parser("score")
    grading.add_argument("--plan", required=True, type=Path)
    grading.add_argument("--observations", required=True, type=Path)
    grading.add_argument("--judgments", nargs="+", type=Path, default=JUDGMENT_FILES)
    grading.add_argument("--out", required=True, type=Path)
    grading.set_defaults(action=score)
    args = cli.parse_args()
    args.action(args)


if __name__ == "__main__":
    main()
