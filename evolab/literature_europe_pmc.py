"""Europe PMC retrieval for the standalone literature search experiment."""

import json
from pathlib import Path
import re
from urllib.parse import urlencode

from . import ai_gateway, data_policy, egress, literature_http
from .literature_discovery import _digest
from .public_errors import validation_message
from .storage import read_json, utc_now, write_json


SEARCH_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
_PAGE_SIZE = 10
_MAX_LIMIT = 30
_VERSION = 1
_PMID = re.compile(r"[1-9][0-9]{0,11}")
_PMCID = re.compile(r"PMC[1-9][0-9]{0,11}")
_SOURCE = re.compile(r"[A-Z][A-Z0-9]{1,11}")
_NATIVE_ID = re.compile(r"[A-Za-z0-9._:/()-]{1,160}")
_CURSOR = re.compile(r"[A-Za-z0-9+/=_-]{1,512}")
_DOI = re.compile(r"10\.\d{4,9}/[^\s\x00-\x1f\x7f]{1,256}")


def _match(pattern, value):
    return value if isinstance(value, str) and pattern.fullmatch(value) else ""


def _candidate(record, rank):
    source = _match(_SOURCE, record.get("source"))
    native = _match(_NATIVE_ID, record.get("id"))
    if not source or not native or (source == "MED" and not _match(_PMID, native)):
        raise ValueError("Europe PMC returned an invalid article identifier.")
    pmid = native if source == "MED" else _match(_PMID, record.get("pmid"))
    pmcid = _match(_PMCID, record.get("pmcid")) or (_match(_PMCID, native) if source == "PMC" else "")
    publication_type = record.get("pubType", "")
    preprint = source == "PPR" or "preprint" in str(publication_type).casefold()
    identifier = (pmid or pmcid or f"{source}:{native}") if not preprint else f"{source}:{native}"
    title = record.get("title")
    return {
        "id": identifier, "source": source, "source_id": native, "rank": rank,
        "pmid": pmid, "pmcid": pmcid, "doi": _match(_DOI, record.get("doi")).casefold(),
        "preprint": preprint, "title": title[:4096] if isinstance(title, str) else "",
    }


def _page(query, cursor, start, transport, paged, synonyms):
    params = {"query": query, "format": "json", "resultType": "lite", "pageSize": _PAGE_SIZE}
    if paged:
        params["cursorMark"] = cursor
    if synonyms:
        params["synonym"] = "true"
    reply = json.loads(transport(SEARCH_URL + "?" + urlencode(params)))
    if not isinstance(reply, dict) or reply.get("error") or reply.get("errCode"):
        raise ValueError("Europe PMC rejected the search.")
    count = reply["hitCount"]
    rows = reply["resultList"]["result"]
    if (type(count) is not int or count < 0 or not isinstance(rows, list) or len(rows) > min(_PAGE_SIZE, count)
            or not all(isinstance(row, dict) for row in rows)):
        raise ValueError("Europe PMC returned an invalid result count or article list.")
    next_cursor = _match(_CURSOR, reply.get("nextCursorMark"))
    echoed = reply.get("request")
    echoed_query = echoed.get("queryString") if isinstance(echoed, dict) else None
    return {
        "cursor": cursor, "next_cursor": next_cursor or None, "total": count,
        "returned": len(rows), "candidates": [_candidate(row, start + i) for i, row in enumerate(rows, 1)],
        "provider_query": echoed_query[:8192] if isinstance(echoed_query, str) else None,
        "searched_at": utc_now(),
    }


def _restore(path, key):
    if path is None:
        return []
    try:
        saved = read_json(path)
    except (FileNotFoundError, UnicodeError, json.JSONDecodeError):
        return []
    if not isinstance(saved, dict) or saved.get("plan_key") != key:
        return []
    pages = saved.get("pages")
    return pages if isinstance(pages, list) and saved.get("digest") == _digest(pages) else []


def search(query, *, limit=10, synonyms=False, read=None, checkpoint=None):
    """Retrieve up to 30 provider positions and preserve all original page ranks.

    The normal egress policy permits the existing first-page request only.
    An injected reader can support paging for the public-fixture experiment.
    Checkpoints belong to the caller and may be reused to resume a failed page.
    """
    if not isinstance(query, str) or not query.strip():
        raise ValueError("Enter a Europe PMC query.")
    if type(limit) is not int or not 1 <= limit <= _MAX_LIMIT or type(synonyms) is not bool:
        raise ValueError("Choose a Europe PMC limit from 1 to 30 and a boolean synonym option.")
    if read is None and (limit > _PAGE_SIZE or synonyms):
        raise ValueError("Paging and synonym expansion require the standalone benchmark reader.")
    ai_gateway.check_search_term(query)
    transport = literature_http.read if read is None else read
    path = Path(checkpoint) if checkpoint is not None else None
    key = _digest([_VERSION, query, limit, synonyms, read is not None])
    pages = _restore(path, key)
    maximum_pages = (limit + _PAGE_SIZE - 1) // _PAGE_SIZE
    calls = 0
    error = None
    for _ in range(len(pages), maximum_pages):
        observed = sum(page["returned"] for page in pages)
        if pages and observed >= min(limit, pages[-1]["total"]):
            break
        cursor = _match(_CURSOR, pages[-1]["next_cursor"]) if pages else "*"
        if not cursor or any(page["cursor"] == cursor for page in pages):
            break
        calls += 1
        try:
            page = _page(query, cursor, observed, transport, read is not None, synonyms)
        except (egress.EgressBlocked, data_policy.PolicyViolation):
            raise
        except (OSError, KeyError, TypeError, ValueError) as exc:
            error = validation_message(exc, "This Europe PMC page could not finish. Retry the search.")
            break
        pages.append(page)
        if path is not None:
            write_json(path, {"plan_key": key, "pages": pages, "digest": _digest(pages)})
        if not page["returned"]:
            break

    candidates = [record for page in pages for record in page["candidates"]][:limit]
    ids = list(dict.fromkeys(record["id"] for record in candidates))
    total = pages[0]["total"] if pages else None
    received = sum(page["returned"] for page in pages)
    reached_budget = received >= limit or len(pages) == maximum_pages
    capped = total is not None and total > len(candidates) and reached_budget
    warnings = []
    if any(page["total"] != total for page in pages):
        warnings.append("Europe PMC's reported count changed between pages.")
    if total is not None and received < min(total, limit) and not error and not reached_budget:
        warnings.append("Europe PMC stopped paging before its reported result count.")
    partial = bool(error or capped or warnings)
    return {
        "provider": "Europe PMC", "query": query, "synonyms": synonyms, "ids": ids, "candidates": candidates,
        "total": total, "returned": len(ids), "provider_returned": received, "pages": pages,
        "status": "failed" if not pages else "partial" if partial else "complete",
        "outcome": "candidates" if ids else "undetermined" if partial or not pages else "zero",
        "capped": capped, "retryable": error is not None, "error": error, "warnings": warnings, "api_calls": calls,
    }
