"""Run an isolated question-first search with optional interpretation and discovery sources."""

from concurrent.futures import FIRST_COMPLETED, Future, wait
from contextvars import copy_context
from threading import Thread
from time import perf_counter, sleep

from . import hsre_direct_planning, literature_adaptive, literature_budget_plan, literature_discovery
from . import literature_europe_pmc, literature_federation, literature_first_page, literature_intent
from .hsre_discovery import MAX_PUBMED_SEARCHES, _PMID, _next_pass, _optional, _page, _pubmed, pubmed_references
from .literature_four_query import PAGE_SIZE, _fetch, _get_once


def _start(callback, *args):
    if callback is None:
        return None
    future = Future()
    context = copy_context()

    def invoke():
        if not future.set_running_or_notify_cancel():
            return
        try:
            future.set_result(context.run(callback, *args))
        except BaseException as error:
            future.set_exception(error)

    # Auxiliary tasks own no mutable search state. A timed-out task can finish
    # within its provider timeout without holding up any search response.
    Thread(target=invoke, daemon=True).start()
    return future


def _observe(job, seconds):
    if job is None:
        return {"status": "not_attempted"}
    try:
        result = job.result(timeout=max(0.0, seconds))
    except TimeoutError:
        return {"status": "timeout"}
    except (ValueError, OSError, TypeError, KeyError, RuntimeError):
        return {"status": "failed"}
    if not isinstance(result, dict) or not isinstance(result.get("status"), str):
        return {"status": "invalid"}
    return result


def _routes(routes, source, *, used=(), limit=MAX_PUBMED_SEARCHES):
    if not isinstance(routes, (list, tuple)):
        return []
    seen = {literature_adaptive._canonical(route["query"]) for route in used}
    selected = []
    for route in routes:
        if len(selected) == limit:
            break
        if not isinstance(route, dict) or not isinstance(route.get("query"), str) or not route["query"].strip():
            continue
        key = literature_adaptive._canonical(route["query"])
        if key not in seen:
            seen.add(key)
            selected.append({**route, "strategy_source": source})
    return selected


def _interpretation(job, seconds, question):
    result = _observe(job, seconds)
    graph = result.get("graph")
    if graph is not None and (not isinstance(graph, dict) or graph.get("original_wording") != question):
        return {**result, "graph": None, "status": "rejected", "reason": "inconsistent_original_question"}
    return result


def _graph_expansion(interpretation, compiler, initial, planned):
    if (not planned or not compiler or not interpretation.get("graph")
            or interpretation["status"] not in {"ready", "incomplete"}):
        return planned, "not_used"
    try:
        # Replace one planned later strategy. Both arms spend the same number
        # of requests and keep the initial page experiment identical.
        graph = _routes(compiler(interpretation), "graph", used=[*initial, *planned], limit=1)
    except (ValueError, OSError, TypeError, KeyError):
        return planned, "invalid"
    return ([*graph, *planned[:-1]], "used") if graph else (planned, "no_distinct_route")


def _unresolved(*receipts):
    criteria = []
    for receipt in receipts:
        reported = receipt.get("unresolved_criteria")
        if isinstance(reported, list):
            criteria.extend(item for item in reported if item not in criteria)
    return criteria


def _metadata(receipt):
    if not receipt or not isinstance(receipt.get("candidates"), list):
        return {}
    result = {}
    for paper in receipt["candidates"]:
        if not isinstance(paper, dict) or not isinstance(paper.get("id"), str) or paper["id"] not in receipt["ids"]:
            continue
        if not isinstance(paper.get("title"), str) or not paper["title"].strip():
            continue
        abstract = paper.get("abstract", [])
        if isinstance(abstract, str):
            abstract = [abstract]
        result[paper["id"]] = {"pmid": paper.get("pmid"), "title": paper["title"],
            "journal": paper.get("journal", ""), "date": paper.get("date", ""),
            "abstract": [part for part in abstract if isinstance(part, str)] if isinstance(abstract, list) else []}
    return result


def _rank_and_page(fused, known, intent, receipts, get, pace):
    shortlist = fused[:literature_first_page.RERANK_LIMIT]
    metadata, status, calls = _fetch([identifier for identifier in shortlist if _PMID.fullmatch(identifier)
                                      and identifier not in known], get, pace)
    metadata = {**known, **metadata}
    ranked = literature_first_page.rank(shortlist, metadata, intent, receipts) + fused[len(shortlist):]
    page = _page(ranked, metadata)
    if page:
        status = "ready" if len(page) == min(PAGE_SIZE, len(ranked)) else "partial"
    return ranked, page, status, calls, metadata


def search_question(question, *, planner=hsre_direct_planning.plan_routes, interpret=None, graph_routes=None,
                    dense=None, rank_intent=None, get=None, pace=sleep, on_first_page=None,
                    europe=False, citations=False, fallback=True, graph_wait_seconds=0.0,
                    planner_wait_seconds=25.0, dense_wait_seconds=5.0, fields=None, field_mode=None,
                    pubmed_retrieval=None, freeze_followup=None):
    """Search under one four-ESearch budget shared by direct and graph routes.

    A planner accepts the original question and returns a status and compiled
    route list. ``planner=None`` selects the deterministic question-only control.
    The graph interpreter runs independently, and the optional graph compiler
    accepts an interpretation containing verified components. The optional dense
    adapter receives the original question and returns ranked IDs, with candidate
    metadata for native IDs. The caller owns the AI and literature egress scope.
    """
    if not isinstance(question, str) or not question.strip() or len(question) > 8000:
        raise ValueError("Enter a nonempty research question of at most 8000 characters.")
    start = perf_counter()
    get = get or _get_once
    retrieve = pubmed_retrieval if pubmed_retrieval is not None else _pubmed
    lexical = literature_intent.interpret(question, fields)
    intent = {**(rank_intent if rank_intent is not None else lexical), "question": question}
    graph_job = _start(interpret, question)
    dense_job = _start(_optional, "Dense", dense, question) if dense is not None else None
    planner_job = _start(planner, question)
    first_page_at = None
    metadata_calls = 0
    metadata = {}

    def preview(ids, receipts, known):
        nonlocal first_page_at, metadata_calls, metadata
        if first_page_at is None and ids:
            ranked, page, status, calls, metadata = _rank_and_page(ids, known, intent, receipts, get, pace)
            metadata_calls += calls
            if page:
                first_page_at = round(perf_counter() - start, 4)
                if on_first_page is not None:
                    on_first_page({"ids": ranked[:PAGE_SIZE], "first_page": page, "page_status": status,
                                   "elapsed_seconds": first_page_at})

    # A responsive dense source may deliver useful papers while the planner is
    # still waiting for OpenAI. A pending graph cannot delay either source.
    dense_result = None
    if dense_job is not None and planner_job is not None:
        wait([dense_job, planner_job], timeout=planner_wait_seconds, return_when=FIRST_COMPLETED)
        if dense_job.done():
            dense_result = _observe(dense_job, 0)
            preview(dense_result.get("ids", []), [], _metadata(dense_result))

    planning = _observe(planner_job, planner_wait_seconds - (perf_counter() - start))
    direct = _routes(planning.get("routes"), "direct") if planning["status"] == "ready" else []
    if not direct and planning["status"] == "ready":
        planning = {**planning, "status": "invalid", "reason": "no_valid_routes"}
    use_lexical = planner is None or (not direct and fallback)
    initial = (direct[:2] if direct or not use_lexical else
               _routes(literature_budget_plan.initial(lexical["fields"], question, field_mode=field_mode), "lexical"))
    initial_receipts = retrieve(initial, get, pace)
    dense_result = _observe(dense_job, 0) if dense_result is None and dense_job and dense_job.done() else dense_result
    ready_dense = dense_result or {}
    early_ids = literature_discovery.merge_ranked([{"ids": literature_discovery.merge_ranked(initial_receipts)},
                                                   {"ids": ready_dense.get("ids", [])}])
    preview(early_ids, initial_receipts, {**metadata, **_metadata(ready_dense)})

    if use_lexical:
        decision = literature_budget_plan.supplement(lexical["fields"], question, receipts=initial_receipts,
                                                     field_mode=field_mode)
        reason = decision["reason"]
        remaining = _routes(decision["variants"], "lexical", used=initial, limit=MAX_PUBMED_SEARCHES - len(initial))
    else:
        reason, remaining = _next_pass(initial_receipts, direct[2:])
    interpretation = _interpretation(graph_job, graph_wait_seconds if graph_routes and remaining else 0, question)
    remaining, graph_strategy = _graph_expansion(interpretation, graph_routes, initial, remaining)
    if freeze_followup is not None:
        reason, remaining = freeze_followup(reason, remaining, initial_receipts)
    additional_receipts = retrieve(remaining, get, pace)
    pubmed = initial_receipts + additional_receipts
    pubmed_ids = literature_discovery.merge_ranked(pubmed)
    europe_query = next((route["europe_pmc_query"] for route in [*initial, *remaining]
                         if route.get("europe_pmc_query")), None)
    europe_result = _optional("Europe PMC", literature_europe_pmc.search if europe and europe_query else None,
                              europe_query)
    citations_result = pubmed_references(pubmed_ids[:2], get=get, pace=pace) if citations else None
    if dense_job is not None and dense_result is None:
        dense_result = {"provider": "Dense", "ids": [], **_observe(dense_job, dense_wait_seconds)}
    base = literature_federation.fuse(initial_receipts, [europe_result] if europe_result else [],
                                      supplemental_pubmed=additional_receipts)
    records = base["records"]
    sources = [{"provider": "PubMed", "ids": pubmed_ids}, {"provider": "Europe PMC", "ids": base["europe_ids"]}]
    for receipt, provider in ((dense_result, "Dense"), (citations_result, "Citations")):
        if receipt is not None:
            ids = receipt.get("ids", [])
            sources.append({"provider": provider, "ids": ids})
            for rank, identifier in enumerate(ids, 1):
                literature_federation._record(records, identifier)["discoveries"].append(
                    {"provider": provider, "rank": rank, "stage": "supplemental"})
    route_sources = {route["query"]: route["strategy_source"] for route in pubmed}
    for record in records.values():
        for event in record["discoveries"]:
            if event["provider"] == "PubMed":
                event["strategy_source"] = route_sources[event["query"]]

    fused = literature_discovery.merge_ranked(sources)
    available = {**_metadata(dense_result), **_metadata(europe_result), **metadata}
    ranked, page, status, calls, _ = _rank_and_page(fused, available, intent, pubmed, get, pace)
    metadata_calls += calls
    elapsed = round(perf_counter() - start, 4)
    if first_page_at is None and page:
        first_page_at = elapsed
        if on_first_page is not None:
            on_first_page({"ids": ranked[:PAGE_SIZE], "first_page": page, "page_status": status,
                           "elapsed_seconds": first_page_at})
    if interpretation["status"] == "timeout" and graph_job.done():
        interpretation = _interpretation(graph_job, 0, question)
    limitations = []
    if planner is not None and planning["status"] != "ready":
        limitations.append({"source": "planner", "status": planning["status"], "lexical_fallback": use_lexical})
    if interpret is not None and interpretation["status"] != "ready":
        limitations.append({"source": "interpretation", "status": interpretation["status"]})
    provider_failures = []
    for name, receipt in (("Europe PMC", europe_result), ("Dense", dense_result), ("Citations", citations_result)):
        if receipt and receipt["status"] in {"failed", "timeout", "denied", "partial", "invalid"}:
            provider_failures.append({"source": name, "status": receipt["status"]})
    pubmed_failed = any(row["status"] != "complete" for row in pubmed)
    if pubmed_failed:
        provider_failures.append({"source": "PubMed", "status": "partial" if pubmed_ids else "failed"})
    executed = bool(pubmed or europe_result or dense_result)
    return {"outcome": "candidates" if fused else "undetermined" if provider_failures or not executed else "zero",
            "ranked_ids": ranked, "unreranked_ids": fused, "first_page": page, "page_status": status,
            "first_page_seconds": first_page_at, "completion_seconds": elapsed, "end_to_end_seconds": elapsed,
            "metadata_calls": metadata_calls, "pubmed_search_calls": len(pubmed), "pubmed_queries": pubmed,
            "adaptive_reason": reason, "source_lists": sources, "records": records,
            "europe": europe_result, "dense": dense_result, "citations": citations_result,
            "planning": planning, "interpretation": interpretation, "graph_strategy": graph_strategy,
            "used_lexical_fallback": use_lexical, "unresolved_criteria": _unresolved(planning, interpretation),
            "limitations": [*limitations, *provider_failures]}
