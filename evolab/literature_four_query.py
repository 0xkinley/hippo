"""Isolated PubMed candidate with a bounded search and a metadata-ranked first page."""

import json
from time import perf_counter, sleep
from urllib.parse import urlencode
from urllib.request import Request
from xml.etree.ElementTree import ParseError

from . import data_policy, egress, literature_budget_plan, literature_discovery, literature_first_page
from . import literature_intent, pubmed_review


MAX_QUERIES = 4
IDS_PER_QUERY = 100
PRESENTED_CAP = 100
PAGE_SIZE = 10
_MAX_METADATA_BYTES = 32 * 1024 * 1024


def _get_once(endpoint, **parameters):
    url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/" + endpoint + "?" + urlencode(
        {"db": "pubmed", "tool": "EvoLab", **parameters})
    request = Request(url, headers={"User-Agent": "EvoLab literature review"})
    # A failed ESearch attempt spends one slot in this candidate's request budget.
    with egress.open(request, purpose="literature", timeout=10) as response:
        raw = response.read(_MAX_METADATA_BYTES + 1)
    if len(raw) > _MAX_METADATA_BYTES:
        raise ValueError("PubMed returned more metadata than can be read at once.")
    return raw


def _fetch(ids, get, pace):
    if not ids:
        return {}, "empty", 0
    pace(.36)
    try:
        records = pubmed_review.parse_records(get("efetch.fcgi", id=",".join(ids), retmode="xml"))
        if not set(records) <= set(ids):
            raise ValueError("PubMed returned unexpected records.")
    except (egress.EgressBlocked, data_policy.PolicyViolation):
        return {}, "denied", 1
    except (OSError, ValueError, KeyError, TypeError, ParseError):
        return {}, "failed", 1
    return records, "ready" if set(records) == set(ids) else "partial", 1


def search(question, fields=None, *, exact_query=None, get=None, pace=sleep):
    """Return PubMed candidates, provenance, and a hydrated first page."""
    started_at = perf_counter()
    get = get or _get_once
    intent = literature_intent.interpret(question, fields) if exact_query is None else None
    search_fields = intent["fields"] if intent else {}
    planned = literature_budget_plan.initial(search_fields, question, exact_query=exact_query)
    planned_at = perf_counter()
    if len(planned) > 2:
        raise ValueError("The initial PubMed plan exceeds two queries.")
    initial = literature_discovery.discover(planned, get=get, limit=IDS_PER_QUERY, sleeper=pace)
    initial_at = perf_counter()
    receipts = initial["variants"]
    decision = literature_budget_plan.supplement(search_fields, question, receipts=receipts, exact_query=exact_query)
    seen_queries = {receipt["query"] for receipt in receipts}
    extra = [variant for variant in decision["variants"] if variant["query"] not in seen_queries]
    if len(extra) > 2 or len(receipts) + len(extra) > MAX_QUERIES:
        raise ValueError("The adaptive PubMed plan exceeds its four-query budget.")
    calls = initial["api_calls"]
    if extra:
        supplemental = literature_discovery.discover(extra, get=get, limit=IDS_PER_QUERY, sleeper=pace)
        receipts = receipts + supplemental["variants"]
        calls += supplemental["api_calls"]

    fused = literature_discovery.merge_ranked(receipts)
    discovery_at = perf_counter()
    errors = sum(receipt["status"] == "failed" for receipt in receipts)
    outcome = "candidates" if fused else "undetermined" if errors or not receipts else "zero"
    window = fused[:literature_first_page.RERANK_LIMIT if intent else PAGE_SIZE]
    records, fetch_status, hydration_calls = _fetch(window, get, pace)
    ranked_head = (literature_first_page.rank(window, records, {**intent, "question": question}, receipts)
                   if records and intent else window)
    ranked = ranked_head + fused[len(window):]
    ids = ranked[:PRESENTED_CAP]
    ranked_at = perf_counter()
    page_ids = ids[:PAGE_SIZE]
    page = [{key: records[pmid][key] for key in ("pmid", "title", "abstract", "journal", "date")}
            for pmid in page_ids if pmid in records]
    page_status = ("ready" if page and len(page) == len(page_ids) else
                   "partial" if page else outcome if outcome == "undetermined" else fetch_status)
    json.dumps({"ranked_ids": ids, "first_page": page}, allow_nan=False)
    return {
        "outcome": outcome, "page_status": page_status, "metadata_status": fetch_status, "first_page": page,
        "ranked_ids": ids, "pool_ids": ranked, "unreranked_ids": fused[:PRESENTED_CAP], "queries": receipts,
        "adaptive_decision": decision, "interpretation": intent, "search_calls": calls,
        "hydration_calls": hydration_calls, "discovery_errors": errors,
        "capped_queries": sum(bool(receipt["capped"]) for receipt in receipts),
        "planning_seconds": round(planned_at - started_at, 4), "initial_seconds": round(initial_at - planned_at, 4),
        "additional_seconds": round(discovery_at - initial_at, 4),
        "discovery_seconds": round(discovery_at - started_at, 4), "ranked_seconds": round(ranked_at - started_at, 4),
        "end_to_end_seconds": round(perf_counter() - started_at, 4),
    }
