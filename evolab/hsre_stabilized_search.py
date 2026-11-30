"""Isolated direct HSRE discovery, bounded enrichment, and progressive ranking."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from contextvars import copy_context
from math import isfinite
from threading import Lock
from time import monotonic, perf_counter, sleep, thread_time
from xml.etree.ElementTree import ParseError, tostring

from defusedxml.ElementTree import fromstring
from defusedxml.common import DefusedXmlException

from . import hsre_direct_planning, hsre_independent_discovery, hsre_ranked_delivery
from . import hsre_scientific_judging, hsre_scientific_ranking, literature_four_query, pubmed_review


EFETCH_BATCH = 100
EFETCH_WORKERS = 2
ASSESSMENT_WORKERS = 2
PUBMED_MIN_INTERVAL = .37
CROSS_DEPTH = 50
PRIORITIES = ("deterministic", "medcpt")


class PubMedPacer:
    """Share a dispatch interval across cases and overlapping metadata requests."""

    def __init__(self):
        self._next = 0.0
        self._lock = Lock()

    def wait(self):
        with self._lock:
            delay = self._next - monotonic()
            if delay > 0:
                sleep(delay)
            self._next = monotonic() + PUBMED_MIN_INTERVAL


class MetadataCache:
    """An explicit, in-memory cache of authorized public EFetch records by exact PMID."""

    def __init__(self):
        self._rows = {}
        self._lock = Lock()

    def records(self, identifiers):
        with self._lock:
            return {pid: self._rows[pid][1] for pid in identifiers if pid in self._rows}

    def raw_records(self, identifiers):
        with self._lock:
            return {pid: self._rows[pid][0] for pid in identifiers if pid in self._rows}

    def remember(self, raw, requested):
        try:
            entries = fromstring(raw)
            records = pubmed_review.parse_records(raw)
        except (ParseError, DefusedXmlException):
            # Keep the transport fail-closed even when XML parsing is only for cache admission.
            raise ValueError("PubMed returned invalid or unsafe XML.") from None
        if not records.keys() <= set(requested):
            raise ValueError("PubMed returned metadata outside the requested identifiers.")
        rows = {pmid: (tostring(entry, encoding="utf-8"), records[pmid])
                for pmid, entry in zip(records, entries, strict=True)}
        with self._lock:
            self._rows.update(rows)
        return {pid: row[0] for pid, row in rows.items()}


def _seconds(start):
    return round(perf_counter() - start, 6)


def _interval_total(rows, start_key, elapsed_key):
    """Measure elapsed work across possibly overlapping recorded calls."""
    right = total = 0.0
    for left, duration in sorted((row[start_key], row[elapsed_key]) for row in rows):
        end = left + duration
        total += max(0.0, end - max(left, right))
        right = max(right, end)
    return round(total, 6)


def _metadata_batches(ids):
    return [ids[offset:offset + EFETCH_BATCH] for offset in range(0, len(ids), EFETCH_BATCH)]


def _page(ordered, metadata):
    return [{"id": pid, **{key: metadata[pid][key] for key in ("pmid", "title", "abstract", "journal", "date")}}
            for pid in hsre_scientific_ranking.displayed_ids(ordered, metadata)]


def _cross_order(question, pool, metadata, scorer):
    head = pool[:CROSS_DEPTH]
    candidates = {pid: metadata[pid] for pid in head if pid in metadata}
    scores = scorer(question, candidates) if candidates else {}
    if (not isinstance(scores, dict) or not scores.keys() <= candidates.keys() or
            any(type(score) not in (int, float) or not isfinite(score) for score in scores.values())):
        raise ValueError("Cross-Encoder scores do not match the submitted slate.")
    occupied = [index for index, pid in enumerate(head) if pid in scores]
    scored = sorted((pool[index] for index in occupied), key=scores.__getitem__, reverse=True)
    order = list(pool)
    for index, pid in zip(occupied, scored, strict=True):
        order[index] = pid
    return order, len(scores)


def search(question, *, evidence_mode=None, priority="deterministic", cross_scores=None,
           planner=hsre_direct_planning.plan_routes, assess_batch=hsre_scientific_judging.assess_batch,
           get=literature_four_query._get_once, metadata_cache=None, plan_receipt=None,
           pacer=None, model_slot=nullcontext, publish=None, discover=None):
    """Execute the isolated staged pipeline. The caller owns the governed AI/literature scope.

    A warm caller can keep the case's MetadataCache and optionally its direct plan. ESearch
    and scientific assessment remain live. A ready ranked page never replaces the early page.
    The four-query discovery implementation, parser, and lexical fallback are reused as is.
    """
    if not isinstance(question, str) or not question.strip() or len(question) > 8000:
        raise ValueError("Enter a nonempty research question of at most 8000 characters.")
    if priority not in PRIORITIES or (priority == "medcpt" and cross_scores is None):
        raise ValueError("Choose an available stabilised ranking priority.")
    start = perf_counter()
    cache = metadata_cache if metadata_cache is not None else MetadataCache()
    pace = pacer if pacer is not None else PubMedPacer()
    events, requests, model_calls = [], [], []
    counters = {"efetch_requested_ids": 0, "efetch_reused_ids": 0, "cache_ingestion_cpu_seconds": 0.0}
    counter_lock = Lock()

    def emit(kind, papers, **status):
        if not papers:
            return
        event = {"kind": kind, "ids": [paper["id"] for paper in papers],
                 "elapsed_seconds": _seconds(start), **status}
        events.append(event)
        if publish is not None:
            publish({**event, "papers": papers})

    def model(operation, stage, value):
        admitted_start = perf_counter()
        usage = {}
        with model_slot():
            began = perf_counter()
            result = operation(value, usage=usage)
        model_calls.append({"stage": stage, "status": result.get("status"),
                            "start_seconds": round(began - start, 6), "elapsed_seconds": _seconds(began),
                            "admission_seconds": round(began - admitted_start, 6), "usage": usage})
        return result

    def request(endpoint, **params):
        pace.wait()
        begun = perf_counter()
        receipt = {"endpoint": endpoint, "start_seconds": round(begun - start, 6), "status": "failed"}
        if endpoint == "efetch.fcgi":
            receipt["requested_ids"] = params["id"].split(",")
        try:
            raw = get(endpoint, **params)
            receipt.update(status="completed", bytes=len(raw.encode("utf-8") if isinstance(raw, str) else raw))
            return raw
        finally:
            requests.append({**receipt, "elapsed_seconds": _seconds(begun)})

    def cached_get(endpoint, **params):
        if endpoint != "efetch.fcgi":
            return request(endpoint, **params)
        ids = params["id"].split(",")
        found = cache.raw_records(ids)
        with counter_lock:
            counters["efetch_requested_ids"] += len(ids)
            counters["efetch_reused_ids"] += len(found)
        missing = [pid for pid in ids if pid not in found]
        if missing:
            raw = request(endpoint, **{**params, "id": ",".join(missing)})
            parsing_started = thread_time()
            fresh = cache.remember(raw, missing)
            with counter_lock:
                counters["cache_ingestion_cpu_seconds"] += thread_time() - parsing_started
            if not found:
                return raw
            found.update(fresh)
        return b"<PubmedArticleSet>" + b"".join(found[pid] for pid in ids if pid in found) + b"</PubmedArticleSet>"

    # With only PubMed enabled and no graph, discovery has nothing to do while waiting for the
    # planner. Calling it directly makes actual rate-admission waits observable without racing
    # the gateway's transport timeout in the discovery wrapper's auxiliary thread.
    planned_at = perf_counter()
    plan = model(planner, "planner", question) if plan_receipt is None else plan_receipt
    planner_seconds = _seconds(planned_at)

    def first(page):
        if not events:
            emit("first_page", page["first_page"], replace_visible_page=False)

    discovery = hsre_independent_discovery.search_question if discover is None else discover
    answer = discovery(
        question, planner=lambda _: plan, get=cached_get, pace=lambda _: None, on_first_page=first,
    )
    if not events:
        first({"first_page": answer["first_page"]})
    discovery_seconds = _seconds(start)
    pool = answer["unreranked_ids"]
    if (len(pool) != len(set(pool)) or set(pool) != set(answer["ranked_ids"])
            or answer["pubmed_search_calls"] > hsre_independent_discovery.MAX_PUBMED_SEARCHES):
        raise ValueError("The frozen discovery implementation returned an inconsistent pool.")

    hydration_start = perf_counter()
    cached_ids = cache.records(pool)
    candidates = pool[:CROSS_DEPTH] if priority == "medcpt" else pool
    batches = _metadata_batches([pid for pid in candidates if pid not in cached_ids])
    hydration = []
    if batches:
        with ThreadPoolExecutor(max_workers=EFETCH_WORKERS) as workers:
            fetches = [workers.submit(copy_context().run, literature_four_query._fetch,
                                     batch, cached_get, lambda _: None) for batch in batches]
            for batch, future in zip(batches, fetches, strict=True):
                records, status, _ = future.result()
                hydration.append({"requested_ids": batch, "returned_ids": list(records), "status": status})
    metadata = cache.records(pool)
    hydration_seconds = _seconds(hydration_start)

    priority_status, cross_count, cross_seconds = "ready", 0, None
    prior_start, prior_cpu = perf_counter(), thread_time()
    if priority == "medcpt":
        cross_start = perf_counter()
        try:
            ordered, cross_count = _cross_order(question, pool, metadata, cross_scores)
            if not cross_count:
                priority_status = "fusion_fallback"
        except (OSError, RuntimeError, TypeError, ValueError, KeyError):
            priority_status = "fusion_fallback"
            ordered = list(pool)
        cross_seconds = _seconds(cross_start)
    if priority == "deterministic":
        ordered = hsre_scientific_ranking.deterministic_rank(
            "staged_priority", question, pool, answer["pubmed_queries"], metadata,
        )
    prioritisation_seconds = _seconds(prior_start)
    prioritisation_cpu_seconds = round(thread_time() - prior_cpu, 6)

    assessment_start = perf_counter()
    evidence_cpu = thread_time()
    head = ordered[:hsre_ranked_delivery.SCIENTIFIC_SLATE]
    size = hsre_scientific_judging.BATCH_SIZE
    evidence = {"evidence_mode": evidence_mode} if evidence_mode is not None else {}
    packets = [hsre_scientific_judging.prepare_batch(
        question, {pid: metadata.get(pid, {}) for pid in head[offset:offset + size]},
        salt=f"staged-standalone-{offset}", **evidence,
    ) for offset in range(0, len(head), size)]
    evidence_preparation_seconds = _seconds(assessment_start)
    evidence_preparation_cpu_seconds = round(thread_time() - evidence_cpu, 6)
    labels, assessment = {}, []
    if packets:
        with ThreadPoolExecutor(max_workers=ASSESSMENT_WORKERS) as workers:
            calls = [workers.submit(copy_context().run, model, assess_batch, "scientific", packet)
                     for packet in packets if packet["papers"]]
            for future in calls:
                result = future.result()
                labels.update({pid: item for pid, item in result["judgments"].items() if pid in head})
                assessment.append({key: result[key] for key in ("status", "reason", "submitted_count", "withheld_ids")
                                   if key in result})
    assessment_seconds = _seconds(assessment_start)

    ordering_start, ordering_cpu = perf_counter(), thread_time()
    ranked = hsre_ranked_delivery.reorder_assessed(ordered, labels)
    ranked_page = _page(ranked, metadata)
    ordering_seconds = _seconds(ordering_start)
    ordering_cpu_seconds = round(thread_time() - ordering_cpu, 6)
    emit("ranked_page_ready", ranked_page, replace_visible_page=False,
         scientific_assessment={"requested": len(head), "assessed": len(labels)})
    completion_seconds = _seconds(start)
    by_kind = {event["kind"]: event["elapsed_seconds"] for event in events}
    metadata_requests = [row for row in requests if row["endpoint"] == "efetch.fcgi"]

    return {
        "question": question, "events": events, "ranked_ids": ranked, "discovery": answer,
        "policy": {"priority": priority, "priority_status": priority_status,
                   "evidence_mode": evidence_mode, "cross_depth": CROSS_DEPTH if priority == "medcpt" else None,
                   "cross_assessed": cross_count, "reused_plan": plan_receipt is not None},
        "scientific_assessment": {"requested": len(head), "assessed": len(labels), "batches": assessment},
        "metadata": {"available": len(metadata), "abstracts": sum(bool(row.get("abstract")) for row in metadata.values()),
                     "pool_ids": len(pool), "additional_batches": hydration, **counters},
        "provider_requests": sorted(requests, key=lambda row: row["start_seconds"]),
        "model_calls": sorted(model_calls, key=lambda row: row["start_seconds"]),
        "timings": {
            "first_screen_seconds": by_kind.get("first_page"),
            "ranked_page_seconds": by_kind.get("ranked_page_ready"),
            "completion_seconds": completion_seconds, "discovery_seconds": discovery_seconds,
            "planner_seconds": planner_seconds, "additional_metadata_seconds": hydration_seconds,
            "efetch_network_window_seconds": _interval_total(metadata_requests, "start_seconds", "elapsed_seconds"),
            "prioritisation_seconds": prioritisation_seconds, "cross_encoder_seconds": cross_seconds,
            "evidence_preparation_seconds": evidence_preparation_seconds,
            "evidence_preparation_cpu_seconds": evidence_preparation_cpu_seconds,
            "scientific_assessment_seconds": assessment_seconds, "ordering_seconds": ordering_seconds,
            "ranking_main_thread_cpu_seconds": round(prioritisation_cpu_seconds + ordering_cpu_seconds, 6),
            "inference_gateway_window_seconds": _interval_total(model_calls, "start_seconds", "elapsed_seconds"),
        },
    }
