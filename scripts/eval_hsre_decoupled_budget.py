"""Run a separate larger-budget probe with a sealed four-query search prefix."""

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
from statistics import mean
import sys
from time import perf_counter, sleep

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab import ai_gateway, hsre_term_routes, literature_adaptive, literature_discovery, literature_first_page
from evolab import literature_four_query, literature_intent, literature_search_plan
from evolab.hsre_discovery import _page, _pubmed
from evolab.storage import write_json
from scripts.eval_hsre_decoupled import JUDGMENT_FILES, QUESTION_FILES, _load_sealed, _seal, questions
from scripts.eval_hsre_pipeline import _without_abstracts
from scripts.eval_literature_qualification import digest, times
from scripts.eval_literature_retrieval import metrics
from scripts.validate_hsre_question_graph import validate_graph


BASE_LIMIT = 4
SUPPLEMENT_LIMIT = 2
SAMPLE_LIMIT = 8
ARMS = ("base_observed", "base_replayed", "adaptive", "up_to_six")


def _read(path):
    return json.loads(path.read_bytes())


def _originals(path, profile):
    data = _load_sealed(path)
    expected = [row for row in questions() if row["form"] == "original"]
    hashes = {file.name: digest(file) for file in QUESTION_FILES}
    rows = [row for row in data["observations"] if row["form"] == "original"]
    if (data["profile"] != profile or data["question_sha256"] != hashes or
            [{key: row[key] for key in expected[0]} for row in rows] != expected):
        raise ValueError(f"The {profile} observations differ from the sealed development cohort.")
    return {row["id"]: row for row in rows}


def _sample(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["domain"]].append(row)
    domains = sorted(groups, key=lambda domain: (domain != "surgery", domain))
    picked = []
    for domain in domains:
        order = sorted(groups[domain], key=lambda row: hashlib.sha256(row["id"].encode()).hexdigest())
        picked.extend(order[:2 if domain == "surgery" else 1])
    return picked[:SAMPLE_LIMIT]


def _graph_routes(assisted):
    if assisted is None:
        return []
    answer = assisted["answer"]
    previous = [receipt for receipt in answer.get("pubmed_queries", ())
                if receipt.get("strategy_source") == "graph"]
    interpretation = answer.get("interpretation") or {}
    graph = interpretation.get("graph")
    if graph is None:
        return previous
    validate_graph(graph, expected_wording=assisted["question"])
    return [*previous, *hsre_term_routes.routes(graph, limit=BASE_LIMIT)]


def _proposals(row, assisted, lexical):
    prefix = row["answer"]["pubmed_queries"]
    if len(prefix) > BASE_LIMIT or len(prefix) != row["answer"]["pubmed_search_calls"]:
        raise ValueError("The recorded base prefix violates its four-query budget.")
    fields = literature_intent.interpret(row["question"])["fields"]
    candidates = (
        ("held_direct_plan", (row.get("plan") or {}).get("routes", ())),
        ("verified_graph", _graph_routes(assisted)),
        ("lexical_control", lexical["answer"].get("pubmed_queries", ()) if lexical else ()),
        ("deterministic_lexical_variant", literature_search_plan.plan(fields, row["question"])),
    )
    canonical = literature_adaptive._canonical
    used = {canonical(receipt["query"]) for receipt in prefix}
    if len(prefix) != len(used):
        raise ValueError("The recorded prefix contains duplicate query strategies.")
    routes = []
    for source, choices in candidates:
        for proposal in choices:
            query = proposal["query"]
            key = canonical(query)
            if not key or key in used:
                continue
            routes.append({"name": f"supplement_{len(routes) + 1}", "family": source, "query": query,
                           "rationale": proposal.get("rationale", ""), "strategy_source": source})
            if len(routes) == SUPPLEMENT_LIMIT:
                return prefix, routes
            used.add(key)
    return prefix, routes


def _selection(args):
    direct = _originals(args.direct, "direct")
    assisted = _originals(args.assisted, "graph_assisted") if args.assisted else {}
    lexical = _originals(args.lexical, "lexical") if args.lexical else {}
    sources = {name: digest(path) for name in ("direct", "assisted", "lexical")
               if (path := getattr(args, name)) is not None}
    cases = []
    sample = _sample(direct.values())
    for row in sample:
        prefix, supplemental = _proposals(row, assisted.get(row["id"]), lexical.get(row["id"]))
        signals = literature_adaptive._signals(prefix)
        reason = literature_adaptive._decision(signals)
        # Reuse the base provider signals without consulting relevance judgments.
        # Stop on a diverse uncapped pool or a total provider failure; allow one
        # extra query on an isolated cap and two on overlap, scarcity or translation.
        allowed = 0 if reason in {"sufficient", "provider_unavailable"} else 1 if reason == "capped" else 2
        cases.append({"id": row["id"], "domain": row["domain"], "question": row["question"],
                      "base_queries": [receipt["query"] for receipt in prefix], "supplemental": supplemental,
                      "adaptive_signals": signals, "adaptive_reason": reason,
                      "adaptive_attempts": min(allowed, len(supplemental))})
    return {"source_receipts_sha256": sources, "cases": cases, "base_budget": BASE_LIMIT,
            "additional_budget": SUPPLEMENT_LIMIT, "per_query_depth": literature_four_query.IDS_PER_QUERY}, direct


def _view(ranked, receipts, metadata, intent):
    ordered = literature_first_page.rank(ranked, metadata, intent, receipts)
    return {"ranked_ids": ordered, "first_page": _page(ordered, metadata),
            "rrf_ids": ranked, "pubmed_search_calls": len(receipts)}


def _observe(case, direct, workspace):
    answer = direct["answer"]
    prefix = answer["pubmed_queries"]
    observed = {"ranked_ids": answer["ranked_ids"], "first_page": answer["first_page"],
                "pubmed_search_calls": answer["pubmed_search_calls"],
                "observed_end_to_end_seconds": direct["elapsed_seconds"]}
    new_requests = []

    def get(endpoint, **args):
        started = perf_counter()
        receipt = {"endpoint": endpoint, "status": "failed"}
        try:
            result = literature_four_query._get_once(endpoint, **args)
            receipt.update(status="complete", bytes=len(result))
            return result
        finally:
            receipt["seconds"] = round(perf_counter() - started, 4)
            new_requests.append(receipt)

    start = perf_counter()
    with ai_gateway.scope(workspace / case["id"], user="fixture", hosting_root=workspace, literature_search=True):
        new = []
        incremental_wall = []
        for route in case["supplemental"]:
            attempt = perf_counter()
            new.extend(_pubmed([route], get, sleep))
            incremental_wall.append(round(perf_counter() - attempt, 4))
        variants = {"base_replayed": prefix, "adaptive": [*prefix, *new[:case["adaptive_attempts"]]],
                    "up_to_six": [*prefix, *new]}
        ranks = {arm: literature_discovery.merge_ranked(receipts) for arm, receipts in variants.items()}
        shortlist = list(dict.fromkeys(identifier for ids in ranks.values()
                                       for identifier in ids[:literature_first_page.RERANK_LIMIT]))
        metadata_at = perf_counter()
        metadata, status, _ = literature_four_query._fetch(shortlist, get, sleep)
        hydration_wall = round(perf_counter() - metadata_at, 4)
    intent = {**literature_intent.interpret(case["question"]), "question": case["question"]}
    views = {arm: _view(ids, variants[arm], metadata, intent) for arm, ids in ranks.items()}
    return {**case, "views": {"base_observed": observed, **views}, "new_pubmed_receipts": new,
            "new_database_requests": new_requests, "supplement_search_wall_seconds": incremental_wall,
            "shared_hydration_wall_seconds": hydration_wall, "shared_hydration_status": status,
            "replay_with_live_supplement_wall_seconds": round(perf_counter() - start, 4)}


def run(args):
    selection, direct = _selection(args)
    schedule = args.out.with_suffix(".schedule.json")
    if args.out.exists() or schedule.exists():
        raise ValueError("Choose a new budget observation path.")
    _seal(schedule, selection)
    rows = []
    for case in selection["cases"]:
        row = _observe(case, direct[case["id"]], args.workspace)
        rows.append(row)
        print(row["id"], len(row["base_queries"]), len(row["new_pubmed_receipts"]), row["adaptive_attempts"],
              row["views"]["up_to_six"]["pubmed_search_calls"], flush=True)
    _seal(args.out, {"selection_sha256": digest(schedule), "observations": rows})


def _grade(row, label):
    for view in row["views"].values():
        view["scores"] = metrics(label, view["ranked_ids"])
        view["delivered_scores"] = metrics(label, [paper["id"] for paper in view["first_page"]])
    base_ids = set(row["views"]["base_replayed"]["ranked_ids"])
    for arm in ("adaptive", "up_to_six"):
        view = row["views"][arm]
        added = [identifier for identifier in view["ranked_ids"] if identifier not in base_ids]
        view["new_pool_candidates"] = len(added)
        grades = metrics(label, added)
        view["new_known_direct_papers"] = sorted(identifier for identifier, rank in grades["reference_ranks"].items()
                                                  if rank is not None)


def _summary(rows):
    summary = {}
    for arm in ARMS:
        views = [row["views"][arm] for row in rows]
        grades = [view["scores"] for view in views if view["scores"]["direct_references"]]
        summary[arm] = {"cases": len(views), "queries": sum(view["pubmed_search_calls"] for view in views),
            "known_direct_in_pool": sum(bool(grade["recall"]) for grade in grades),
            "known_direct_on_page": sum(bool(view["delivered_scores"]["recall"]) for view in views),
            "pool_macro_recall": mean(grade["recall"] for grade in grades) if grades else None,
            "recall_at": {str(k): mean(grade["recall_at"][str(k)] for grade in grades) if grades else None
                          for k in (10, 50, 100)},
            "mrr": mean(grade["reciprocal_rank"] for grade in grades) if grades else None,
            "empty_pages": sum(not view["first_page"] for view in views),
            "new_pool_candidate_occurrences": sum(view.get("new_pool_candidates", 0) for view in views),
            "new_direct_pmids": sorted({identifier for view in views for identifier in view.get("new_known_direct_papers", ())})}
    return summary


def score(args):
    if args.report.exists():
        raise ValueError("Choose a new budget report path.")
    observation = _load_sealed(args.observations)
    schedule_path = args.observations.with_suffix(".schedule.json")
    selection = _load_sealed(schedule_path)
    if digest(schedule_path) != observation["selection_sha256"]:
        raise ValueError("The recorded route selection no longer matches this observation.")
    rows = observation["observations"]
    if [{key: row[key] for key in case} for case, row in zip(selection["cases"], rows, strict=True)] != selection["cases"]:
        raise ValueError("Observations do not repeat the precommitted route schedule.")
    for row in rows:
        if [item["query"] for item in row["new_pubmed_receipts"]] != [item["query"] for item in row["supplemental"]]:
            raise ValueError("Actual requests differ from the precommitted supplemental routes.")
    labels = {row["id"]: row for path in JUDGMENT_FILES for row in _read(path)}
    for row in rows:
        _grade(row, labels[row["id"]])
    requests = [request for row in rows for request in row["new_database_requests"]]
    report = {"experiment": "Exploratory nested-budget extension with exact sealed direct-planner prefixes",
              "scope": "Eight stratified exposed originals. Base replay and extensions share newly hydrated metadata.",
              "timing_scope": "Only supplementation and shared metadata fetching ran live. No cold counterfactual is inferred.",
              "observation_sha256": digest(args.observations), "route_selection_sha256": digest(schedule_path),
              "label_sha256": {path.name: digest(path) for path in JUDGMENT_FILES}, "selection": selection,
              "new_model_calls": 0, "new_model_cost_usd": 0.0,
              "new_database_requests": dict(Counter(receipt["endpoint"] for receipt in requests)),
              "new_database_failures": sum(receipt["status"] != "complete" for receipt in requests),
              "new_database_bytes": sum(receipt.get("bytes", 0) for receipt in requests),
              "live_supplement_search_seconds": times(sum(row["supplement_search_wall_seconds"]) for row in rows),
              "adaptive_replayed_supplement_seconds": times(sum(row["supplement_search_wall_seconds"][:row["adaptive_attempts"]])
                                                             for row in rows),
              "shared_hydration_seconds": times(row["shared_hydration_wall_seconds"] for row in rows),
              "replay_with_live_supplement_seconds": times(row["replay_with_live_supplement_wall_seconds"] for row in rows),
              "overview": _summary(rows), "domains": {domain: _summary([row for row in rows if row["domain"] == domain])
                                                       for domain in sorted({row["domain"] for row in rows})},
              "observations": rows}
    write_json(args.report, _without_abstracts(report))
    print(json.dumps(report["overview"], indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    stages = parser.add_subparsers(required=True)
    for name in ("plan", "run"):
        stage = stages.add_parser(name)
        stage.add_argument("--direct", type=Path, required=True)
        stage.add_argument("--assisted", type=Path)
        stage.add_argument("--lexical", type=Path)
        if name == "plan":
            stage.set_defaults(action=lambda args: print(json.dumps(_selection(args)[0], indent=2)))
        else:
            stage.add_argument("--out", type=Path, required=True)
            stage.add_argument("--workspace", type=Path, required=True)
            stage.set_defaults(action=run)
    grade = stages.add_parser("score")
    grade.add_argument("--observations", type=Path, required=True)
    grade.add_argument("--report", type=Path, required=True)
    grade.set_defaults(action=score)
    args = parser.parse_args()
    args.action(args)


if __name__ == "__main__":
    main()
