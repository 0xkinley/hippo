"""Collect cold HSRE development comparisons, seal receipts, and score delivered pages."""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from threading import Event, Lock
from time import monotonic, perf_counter, sleep

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab import ai_gateway, hsre_discovery, literature_first_page, literature_four_query, literature_intent
from evolab.storage import file_lock, write_json
from scripts.eval_hsre_pipeline import _without_abstracts
from scripts.eval_literature_qualification import digest, times
from scripts.eval_literature_retrieval import metrics
from scripts.validate_hsre_question_graph import validate_graph

DEV = ROOT / "evals/literature/four-query-holdout"
QUESTION_FILES = tuple(DEV / f"{group}-questions.json" for group in ("surgery", "general"))
JUDGMENT_FILES = tuple(DEV / f"{group}-judgments.json" for group in ("surgery", "general"))
PROFILES = ("lexical", "graph_first", "direct", "graph_assisted")
MAX_PUBMED_SEARCHES = 4


def _utc():
    return datetime.now(timezone.utc).isoformat()


def _read(path):
    return json.loads(path.read_bytes())


def questions(paths=QUESTION_FILES):
    """Load exposed wording only. The archived structured fields do not enter prompts."""
    rows = []
    for path in paths:
        for row in _read(path):
            base = {"id": row["id"], "domain": row["domain"]}
            rows.append({**base, "form": "original", "question": row["question"]})
            rows.extend({**base, "form": form["id"], "question": form["question"]}
                        for form in row.get("paraphrases", ()))
    if not rows or len(set(map(_identity, rows))) != len(rows):
        raise ValueError("Development form identifiers must be distinct.")
    return rows


def _identity(row):
    return row["id"], row["form"]


class _Pacer:
    """Keep concurrent independent cases within the provider's dispatch rate."""

    def __init__(self, interval):
        self.interval = interval
        self.next_dispatch = 0.0
        self.lock = Lock()

    def wait(self):
        with self.lock:
            sleep(max(0.0, self.next_dispatch - monotonic()))
            self.next_dispatch = monotonic() + self.interval


class _ModelPacer:
    """Mirror the configured gateway limit without spending a call on a rejected slot."""

    def __init__(self, workspace):
        self.limit = int(ai_gateway._decimal("EVOLAB_AI_CALLS_PER_MINUTE_PER_USER", 10))
        if self.limit < 1:
            raise ValueError("The configured OpenAI request budget is disabled.")
        self.path = workspace / "benchmark-openai-dispatches.json"

    @contextmanager
    def slot(self):
        while True:
            with file_lock(self.path.with_suffix(".lock"), blocking=True):
                now = monotonic()
                calls = [stamp for stamp in (_read(self.path) if self.path.exists() else [])
                         if 0 <= now - stamp < 61]
                if len(calls) < self.limit:
                    write_json(self.path, [*calls, now])
                    break
                delay = 61 - (now - calls[0])
            sleep(max(.05, delay))
        yield


def _legacy_answer(answer):
    return {**answer, "ranked_ids": answer["pool_ids"], "unreranked_ids": answer["unreranked_ids"],
            "first_page": [{"id": row["pmid"], **row} for row in answer["first_page"]],
            "pubmed_search_calls": answer["search_calls"], "pubmed_queries": answer["queries"],
            "metadata_calls": answer["hydration_calls"], "completion_seconds": answer["end_to_end_seconds"]}


def _preparer(profile):
    if profile == "graph_first":
        from evolab import hsre_graph_components

        return hsre_graph_components.generate_legacy
    if profile in {"direct", "graph_assisted"}:
        from evolab import hsre_direct_planning

        return hsre_direct_planning.plan_routes
    return None


def _as_routes(result):
    from evolab import hsre_term_routes

    graph = result.get("graph")
    return hsre_term_routes.routes(graph, limit=MAX_PUBMED_SEARCHES) if graph else []


def _run_case(row, profile, workspace, rate, model_rate, *, paired=None):
    question = row["question"]
    pages, calls = [], []
    model = {}
    graph_finished = Event()

    def fetch(endpoint, **parameters):
        rate.wait()
        started = perf_counter()
        try:
            response = literature_four_query._get_once(endpoint, **parameters)
        except Exception:
            calls.append({"endpoint": endpoint, "elapsed_seconds": round(perf_counter() - started, 4),
                          "status": "failed"})
            raise
        calls.append({"endpoint": endpoint, "elapsed_seconds": round(perf_counter() - started, 4),
                      "status": "completed", "bytes": len(response)})
        return response

    def capture(page):
        pages.append({**page, "elapsed_seconds": round(perf_counter() - start, 4)})

    def call_model(operation, name, *args, **options):
        usage = {}
        waiting = perf_counter()
        with model_rate.slot():
            began = perf_counter()
            result = operation(*args, usage=usage, **options)
        model[name] = {"usage": usage, "gateway_seconds": round(perf_counter() - began, 4),
                       "dispatch_queue_seconds": round(began - waiting, 4)}
        return result

    fold = workspace / f"{profile}-{row['id']}-{row['form']}"
    with ai_gateway.scope(fold, user="fixture", hosting_root=workspace, literature_search=True):
        start = perf_counter()
        if profile == "lexical":
            answer = _legacy_answer(literature_four_query.search(question, get=fetch, pace=lambda _: None))
        elif profile == "graph_first":
            trace = {}
            interpretation = call_model(_preparer(profile), "graph", question, validate=validate_graph,
                                        diagnostics=trace)
            start += model["graph"]["dispatch_queue_seconds"]
            answer = hsre_discovery.search_question(question, interpret=lambda _: interpretation,
                                                    validate=validate_graph, get=fetch, pace=lambda _: None,
                                                    on_first_page=capture)
            answer["diagnostics"] = trace
        else:
            from evolab import hsre_graph_components, hsre_independent_discovery

            if paired is None:
                planner_diagnostics = {}
                direct_plan = call_model(_preparer(profile), "plan", question, diagnostics=planner_diagnostics)
                model["plan"]["diagnostics"] = planner_diagnostics
                start += model["plan"]["dispatch_queue_seconds"]

            def plan(text):
                if paired is None:
                    result = direct_plan
                else:
                    # Reuse the exact OpenAI plan to isolate the effect of adding a graph route.
                    wait = paired.get("model", {}).get("plan", {}).get("gateway_seconds", 0)
                    sleep(wait)
                    result = paired["plan"]
                    model["plan"] = {"usage": {}, "replayed_gateway_seconds": wait}
                model["plan"]["result"] = result
                return result

            def interpret(text):
                try:
                    result = call_model(hsre_graph_components.generate, "graph", text, validate=validate_graph)
                    model["graph"]["result_status"] = result["status"]
                    return result
                finally:
                    graph_finished.set()

            assisted = profile == "graph_assisted"
            rank_intent = {**literature_intent.interpret(question), "question": question}
            answer = hsre_independent_discovery.search_question(
                question, planner=plan, interpret=interpret if assisted else None,
                graph_routes=_as_routes if assisted else None, rank_intent=rank_intent,
                get=fetch, pace=lambda _: None, on_first_page=capture)

        total = round(perf_counter() - start, 4)
    if answer.get("pubmed_search_calls", 0) > MAX_PUBMED_SEARCHES:
        raise ValueError("An experimental arm exceeded the four-query limit.")
    if answer.get("first_page"):
        pages.append({"first_page": answer["first_page"], "elapsed_seconds": total,
                      "page_status": answer.get("page_status")})
    # Settle benchmark accounting after recording the search completion receipt.
    if profile == "graph_assisted":
        graph_finished.wait(timeout=155)
        answer["graph_accounting_complete"] = graph_finished.is_set()
    observed_model = dict(model)
    plan_data = observed_model.get("plan", {}).get("result")
    return {**row, "profile": profile, "elapsed_seconds": total, "pages": pages, "answer": answer,
            "provider_calls": calls, "model": observed_model, "plan": plan_data}


def _load_sealed(path):
    seal_path = path.with_suffix(".sha256")
    expected = seal_path.read_text().strip()
    if expected != digest(path):
        raise ValueError(f"Observation seal differs for {path.name}.")
    data = _read(path)
    if not data.get("finished_at_utc"):
        raise ValueError("Finish collection and seal the observations before grading.")
    return data


def _seal(path, data):
    data["finished_at_utc"] = _utc()
    write_json(path, data)
    checksum = digest(path)
    path.with_suffix(".sha256").write_text(checksum + "\n")
    print(f"Sealed {path.name} {checksum}", flush=True)


def collect(args):
    forms = questions()
    requested = args.profiles
    model_rate = _ModelPacer(args.workspace)
    rate = _Pacer(.37)
    args.workspace.mkdir(parents=True, exist_ok=True)
    collected = {}
    question_hashes = {path.name: digest(path) for path in QUESTION_FILES}
    for profile in requested:
        target = args.out / f"{profile}.json"
        if target.exists():
            data = _load_sealed(target)
            if data["question_sha256"] != question_hashes:
                raise ValueError("Previously collected questions differ from the current fixture.")
            collected[profile] = data["observations"]
            print("Reused sealed", profile, flush=True)
            continue
        if profile != "lexical" and not ai_gateway.status()["available"]:
            raise ValueError("Hippo's existing OpenAI gateway must be configured for this arm.")
        direct = {}
        if profile == "graph_assisted":
            direct_rows = collected.get("direct") or _load_sealed(args.out / "direct.json")["observations"]
            direct = {_identity(row): row for row in direct_rows}
        modules = ["literature_four_query", "literature_discovery", "literature_first_page"]
        if profile != "lexical":
            modules.extend(("hsre_discovery", "hsre_graph_components") if profile == "graph_first"
                           else ("hsre_independent_discovery", "hsre_direct_planning"))
        if profile == "graph_assisted":
            modules.extend(("hsre_graph_components", "hsre_term_routes"))
        implementations = {name: ROOT / "evolab" / f"{name}.py" for name in modules}
        implementation_hashes = {name: digest(path) for name, path in implementations.items()}
        partial = target.with_suffix(".partial.json")
        data = {"profile": profile, "question_sha256": question_hashes, "started_at_utc": _utc(),
                "model": ai_gateway.status()["model"] if profile != "lexical" else None,
                "implementation_sha256": implementation_hashes, "observations": []}
        if partial.exists():
            previous = _read(partial)
            if any(previous[key] != data[key] for key in
                   ("profile", "question_sha256", "model", "implementation_sha256")):
                raise ValueError("Cannot resume with changed questions, model or implementation.")
            data = previous
        observations = data["observations"]
        if [_identity(row) for row in observations] != [_identity(row) for row in forms[:len(observations)]]:
            raise ValueError("Cannot resume unordered benchmark observations.")
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = [pool.submit(_run_case, row, profile, args.workspace, rate, model_rate,
                                   paired=direct.get(_identity(row))) for row in forms[len(observations):]]
            for future in futures:
                result = future.result()
                observations.append(result)
                write_json(partial, data)
                answer = result["answer"]
                print(profile, result["id"], result["form"], answer["outcome"],
                      (result.get("plan") or {}).get("status", (answer.get("interpretation") or {}).get("status", "")),
                      f"page={len(answer.get('first_page', ()))}, candidates={len(answer['ranked_ids'])}, "
                      f"seconds={result['elapsed_seconds']:.2f}", flush=True)
        if (question_hashes != {path.name: digest(path) for path in QUESTION_FILES}
                or implementation_hashes != {name: digest(path) for name, path in implementations.items()}):
            raise ValueError("A frozen input or implementation changed during the run.")
        _seal(target, data)
        partial.unlink(missing_ok=True)
        collected[profile] = observations


def _known_pages(row, label, additional_direct=()):
    known = {identifier for identifier, relevance in
             (label.get("judgments", {}) | {ref["pmid"]: ref["relevance"] for ref in label["references"]}).items()
             if relevance == 3}
    relevant = known | set(additional_direct)
    pages = [(page["elapsed_seconds"], [paper["id"] for paper in page["first_page"]]) for page in row["pages"]]
    initial = next((ids for _, ids in pages if ids), [])
    final = [paper["id"] for paper in row["answer"].get("first_page", ())]
    ranked = metrics(label, row["answer"]["ranked_ids"])
    delivered = metrics(label, final)
    answer = row["answer"]
    unreranked = metrics(label, answer.get("unreranked_ids", ()))
    if delivered["recall"]:
        attribution = "known_direct_delivered"
    elif ranked["recall"]:
        rank_cut = any(0 < rank <= 10 for rank in ranked["reference_ranks"].values() if rank is not None)
        in_shortlist = any(0 < rank <= literature_first_page.RERANK_LIMIT
                           for rank in unreranked["reference_ranks"].values() if rank is not None)
        attribution = ("missing_page_metadata" if rank_cut else "rank_below_page" if in_shortlist else
                       "relevant_candidate_below_reranker_shortlist")
    elif row["profile"] == "graph_first" and not answer.get("interpretation", {}).get("graph"):
        attribution = "graph_rejected_before_retrieval"
    elif not any(query["status"] == "complete" for query in answer.get("pubmed_queries", ())):
        attribution = "no_completed_query"
    elif not answer["ranked_ids"]:
        attribution = "empty_pool"
    else:
        attribution = "no_known_direct_in_pool"
    return {"ranked": ranked, "unreranked": unreranked, "delivered": delivered,
            "initial_delivered": metrics(label, initial),
            "failure_attribution": attribution,
            "first_populated_seconds": next((elapsed for elapsed, ids in pages if ids), None),
            "first_known_seconds": next((elapsed for elapsed, ids in pages if known.intersection(ids)), None),
            "first_judged_direct_seconds": next((elapsed for elapsed, ids in pages if relevant.intersection(ids)), None),
            "masked_directs_on_final_page": sorted(set(final).intersection(additional_direct))}


def _measurement(rows):
    def average(key, subkey=None):
        values = [row["grade"]["ranked"][key] for row in rows if row["grade"]["ranked"][key] is not None]
        if subkey is not None:
            values = [value[subkey] for value in values if subkey in value]
        return sum(values) / len(values) if values else None

    answers = [row["answer"] for row in rows]
    direct = {pmid for row in rows for pmid, rank in row["grade"]["ranked"]["reference_ranks"].items()
              if rank is not None}
    costs = [step.get("usage", {}).get("cost_usd") for row in rows for step in row["model"].values()]
    return {
        "questions": len(rows),
        "known_direct_initial_page": sum(bool(row["grade"]["initial_delivered"]["recall"]) for row in rows),
        "known_direct_first_page": sum(bool(row["grade"]["delivered"]["recall"]) for row in rows),
        "known_direct_pre_rerank_top_10": sum(bool(row["grade"]["unreranked"]["recall_at"].get("10"))
                                              for row in rows),
        "known_direct_in_pool": sum(bool(row["grade"]["ranked"]["recall"]) for row in rows),
        "known_direct_ids": sorted(direct),
        "known_direct_macro_recall": average("recall"),
        "recall_at": {str(depth): average("recall_at", str(depth)) for depth in (10, 50, 100)},
        "mean_reciprocal_rank": average("reciprocal_rank"),
        "outcomes": Counter(answer["outcome"] for answer in answers),
        "empty_delivered": sum(not answer.get("first_page") for answer in answers),
        "execution_success": sum(any(query["status"] == "complete" for query in answer.get("pubmed_queries", ()))
                                 for answer in answers),
        "interpretation_status": Counter((answer.get("interpretation") or {}).get("status", "not_attempted")
                                         for answer in answers),
        "planner_status": Counter((answer.get("planning") or {}).get("status", "not_attempted")
                                  for answer in answers),
        "graph_expansion_status": Counter(answer.get("graph_strategy", "not_attempted") for answer in answers),
        "failure_attribution": Counter(row["grade"]["failure_attribution"] for row in rows),
        "first_populated_screen": times(row["grade"]["first_populated_seconds"] for row in rows),
        "first_known_direct_screen": times(row["grade"]["first_known_seconds"] for row in rows),
        "first_judged_direct_screen": times(row["grade"]["first_judged_direct_seconds"] for row in rows),
        "completion_latency": times(row["elapsed_seconds"] for row in rows),
        "masked_direct_first_page": sum(bool(row["grade"]["masked_directs_on_final_page"]) for row in rows),
        "model_calls_with_usage": sum(cost is not None for cost in costs),
        "model_cost_usd": round(sum(cost for cost in costs if cost is not None), 8),
        "database_requests": Counter(call["endpoint"] for row in rows for call in row["provider_calls"]),
        "database_failures": sum(call["status"] != "completed" for row in rows for call in row["provider_calls"]),
        "provider_bytes": sum(call.get("bytes", 0) for row in rows for call in row["provider_calls"]),
        "query_limit": MAX_PUBMED_SEARCHES,
    }


def _consistency(rows):
    originals = {row["id"]: row for row in rows if row["form"] == "original"}
    pairs = []
    for row in rows:
        if row["form"] == "original":
            continue
        original = originals[row["id"]]
        left, right = (set(item["answer"]["ranked_ids"][:100]) for item in (original, row))
        original_hit, paraphrase_hit = (bool(item["grade"]["delivered"]["recall"]) for item in (original, row))
        pairs.append({"id": row["id"], "form": row["form"], "both_hit": original_hit and paraphrase_hit,
                      "same_first_page_hit": original_hit == paraphrase_hit,
                      "top_100_jaccard": len(left & right) / len(left | right) if left or right else None})
    return pairs


def score(args):
    sources = {profile: args.out / f"{profile}.json" for profile in args.profiles}
    sealed = {profile: _load_sealed(path) for profile, path in sources.items()}
    review = _load_sealed(args.review) if args.review else {}
    if review and any(profile in sources and checksum != digest(sources[profile])
                      for profile, checksum in review["observation_sha256"].items()):
        raise ValueError("Masked judgments do not match the sealed observations.")
    labels = {row["id"]: row for path in JUDGMENT_FILES for row in _read(path)}
    additions = defaultdict(set)
    masked = defaultdict(dict)
    for item in review.get("judgments", ()):
        masked[item["question_id"]][item["paper_id"]] = item["label"]
        if item["label"] == "direct":
            additions[item["question_id"]].add(item["paper_id"])
    arms = {}
    assessments = {}
    expected = [_identity(row) for row in questions()]
    for profile, data in sealed.items():
        path = sources[profile]
        rows = data["observations"]
        if [_identity(row) for row in rows] != expected:
            raise ValueError("The sealed observations have incomplete or reordered questions.")
        for row in rows:
            row["grade"] = _known_pages(row, labels[row["id"]], additions[row["id"]])
        originals = [row for row in rows if row["form"] == "original"]
        domains = sorted({row["domain"] for row in originals})
        assessments[profile] = {
            "overall": _measurement(originals),
            "domains": {domain: _measurement([row for row in originals if row["domain"] == domain])
                        for domain in domains},
            "paraphrases": _consistency(rows),
            "automated_masked_final_page": Counter(
                masked[row["id"]][paper["id"]] for row in originals for paper in row["answer"].get("first_page", ())
                if paper["id"] in masked[row["id"]]),
        }
        arms[profile] = {"observation_sha256": digest(path), "data": data}
    for profile, assessment in assessments.items():
        others = set().union(*(set(item["overall"]["known_direct_ids"]) for rival, item in assessments.items()
                               if rival != profile))
        assessment["unique_known_direct_ids"] = sorted(set(assessment["overall"]["known_direct_ids"]) - others)
    if "direct" in arms and "graph_assisted" in arms:
        baseline = arms["direct"]["data"]["observations"]
        expanded = arms["graph_assisted"]["data"]["observations"]
        for first, second in zip(baseline, expanded):
            if first["plan"] != second["plan"]:
                raise ValueError("Graph assistance did not reuse the exact direct plan.")
            second["paired_graph_comparison"] = {
                "known_ids_added_in_pool": sorted(pmid for pmid, rank in second["grade"]["ranked"]["reference_ranks"].items()
                                               if rank is not None and first["grade"]["ranked"]["reference_ranks"][pmid] is None),
                "known_ids_removed_from_pool": sorted(pmid for pmid, rank in first["grade"]["ranked"]["reference_ranks"].items()
                                                   if rank is not None and second["grade"]["ranked"]["reference_ranks"][pmid] is None),
                "direct_page_hit": bool(first["grade"]["delivered"]["recall"]),
                "assisted_page_hit": bool(second["grade"]["delivered"]["recall"]),
                "equal_query_count": first["answer"].get("pubmed_search_calls") == second["answer"].get("pubmed_search_calls"),
            }
    report = {"experiment": "HSRE decoupled search on the exposed four-query development suite",
              "originals": sum(form == "original" for _, form in expected),
              "paraphrases": sum(form != "original" for _, form in expected),
              "judgments_sha256": {path.name: digest(path) for path in JUDGMENT_FILES},
              "assessments": assessments, "observations": arms, "masked_review": review}
    write_json(args.report, _without_abstracts(report))
    for profile, assessment in assessments.items():
        print(profile, json.dumps(assessment["overall"]), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(required=True)
    run = actions.add_parser("collect")
    run.add_argument("--workspace", required=True, type=Path)
    run.add_argument("--out", required=True, type=Path)
    run.add_argument("--profiles", nargs="+", choices=PROFILES, default=PROFILES)
    run.add_argument("--workers", type=int, default=3)
    run.set_defaults(action=collect)
    grade = actions.add_parser("score")
    grade.add_argument("--out", required=True, type=Path)
    grade.add_argument("--report", required=True, type=Path)
    grade.add_argument("--review", type=Path)
    grade.add_argument("--profiles", nargs="+", choices=PROFILES, default=PROFILES)
    grade.set_defaults(action=score)
    args = parser.parse_args()
    args.action(args)


if __name__ == "__main__":
    main()
