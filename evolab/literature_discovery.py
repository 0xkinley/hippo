"""Execute and fuse bounded PubMed strategies for the search experiment."""

from collections import defaultdict
import hashlib
from itertools import zip_longest
import json
from math import fsum
from pathlib import Path
import re
import time

from . import data_policy, egress, pubmed_review
from .public_errors import validation_message
from .storage import read_json, utc_now, write_json


_PMID = re.compile(r"[1-9][0-9]{0,11}")
_RRF_OFFSET = 60
_CHECKPOINT_VERSION = 1


def _digest(value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def _restore(path, plan_key):
    if path is None:
        return {}
    try:
        saved = read_json(path)
    except (FileNotFoundError, UnicodeError, json.JSONDecodeError):
        return {}
    if not isinstance(saved, dict) or saved.get("plan_key") != plan_key:
        return {}
    receipts = saved.get("successful")
    if not isinstance(receipts, dict) or saved.get("digest") != _digest(receipts):
        return {}
    return receipts


def _search(query, limit, get):
    raw = get("esearch.fcgi", term=query, sort="relevance", retmode="json", retmax=limit)
    result = json.loads(raw)["esearchresult"]
    if not isinstance(result, dict) or result.get("error"):
        raise ValueError("PubMed could not interpret this search strategy.")
    errors = result.get("errorlist") or {}
    warnings = result.get("warninglist") or {}
    if not isinstance(errors, dict) or not isinstance(warnings, dict):
        raise ValueError("PubMed returned an unreadable search status.")
    if any(detail for key, detail in errors.items() if key != "phrasesnotfound"):
        raise ValueError("PubMed could not interpret this search strategy.")
    # One unmapped phrase can coexist with valid hits elsewhere in an OR group.
    warnings = {key: detail for key, detail in warnings.items() if detail}
    if warnings.get("outputmessages") == ["No items found."]:
        warnings.pop("outputmessages")
    if errors.get("phrasesnotfound"):
        warnings["unmapped_phrases"] = errors["phrasesnotfound"]
    count = result["count"]
    if type(count) is not int and not (isinstance(count, str) and re.fullmatch(r"[0-9]+", count)):
        raise ValueError("PubMed returned an invalid result count.")
    count = int(count)
    ids = result["idlist"]
    if (count < 0 or not isinstance(ids, list) or len(ids) != min(limit, count)
            or not all(isinstance(pmid, str) and _PMID.fullmatch(pmid) for pmid in ids)
            or len(ids) != len(set(ids))):
        raise ValueError("PubMed returned an incomplete or invalid list of ranked citations.")
    translation = result.get("querytranslation", "")
    if not isinstance(translation, str):
        raise ValueError("PubMed returned an unreadable query translation.")
    return {"translation": translation, "total": count, "ids": ids, "returned": len(ids),
            "warnings": warnings, "capped": count > len(ids), "status": "complete"}


def _distinct_lists(receipts):
    # Repeated provider lists keep their receipts and cast a single ranking vote.
    return list(dict.fromkeys(tuple(receipt["ids"]) for receipt in receipts if receipt["ids"]))


def merge_ranked(receipts, *, base_ids=()):
    """Combine ranked lists by reciprocal rank fusion without dropping candidates."""
    ranks = defaultdict(list)
    for ids in _distinct_lists(receipts):
        for rank, pmid in enumerate(ids, 1):
            ranks[pmid].append(rank)

    def priority(pmid):
        positions = ranks[pmid]
        return -fsum(1 / (_RRF_OFFSET + rank) for rank in positions), min(positions)

    # Exact ties retain first appearance in the ordered search plan.
    return list(dict.fromkeys([*sorted(ranks, key=priority), *base_ids]))


def interleave_ranked(receipts, *, base_ids=()):
    """Take one result per strategy in turn as a comparison against fusion."""
    by_position = zip_longest(*_distinct_lists(receipts))
    ids = dict.fromkeys(pmid for group in by_position for pmid in group if pmid is not None)
    return list(dict.fromkeys([*ids, *base_ids]))


def discover(variants, base_ids=(), get=pubmed_review._get, *, checkpoint=None, limit=100, sleeper=time.sleep):
    """Return ranked IDs, coverage, and PubMed Best Match receipts.

    The caller owns the checkpoint lifetime and serializes concurrent use.
    A retry of the same execution reuses completed strategies. The caller can
    request a fresh search by supplying a new checkpoint. The default transport
    uses Hippo's literature egress policy.
    """
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("The ranked retrieval limit must be between 1 and 100.")
    plan = {}
    for variant in variants:
        query = variant["query"]
        if query.strip():
            plan.setdefault(query, dict(variant))
    if len(plan) > 4:
        raise ValueError("A search can execute at most four different strategies.")
    path = Path(checkpoint) if checkpoint is not None else None
    plan_key = _digest([_CHECKPOINT_VERSION, list(plan.values()), limit])
    successful = _restore(path, plan_key)
    receipts = []
    api_calls = 0
    for query, variant in plan.items():
        if query in successful:
            receipts.append(successful[query])
            continue
        sleeper(.36)  # Keep successive requests within NCBI's unauthenticated allowance.
        api_calls += 1
        try:
            receipt = {**variant, **_search(query, limit, get), "provider": "PubMed", "searched_at": utc_now()}
        except (egress.EgressBlocked, data_policy.PolicyViolation):
            raise
        except (OSError, KeyError, TypeError, ValueError) as error:
            receipts.append({**variant, "provider": "PubMed", "searched_at": utc_now(), "status": "failed",
                             "total": None, "ids": [], "returned": 0, "translation": "", "warnings": {},
                             "capped": None, "error": validation_message(
                                 error, "This PubMed strategy could not finish. Retry the search.")})
            continue
        receipts.append(receipt)
        successful[query] = receipt
        if path is not None:
            write_json(path, {"plan_key": plan_key, "successful": successful, "digest": _digest(successful)})
    ids = merge_ranked(receipts, base_ids=base_ids)
    failed = sum(receipt["status"] == "failed" for receipt in receipts)
    capped = any(receipt["capped"] for receipt in receipts)
    status = "partial" if failed or capped else "complete"
    if failed and failed == len(receipts) and not ids:
        status = "failed"
    # PubMed reports warnings about how it translated a query, even when it
    # successfully evaluated the translation and returned an authoritative count.
    outcome = "candidates" if ids else "undetermined" if failed or not receipts else "zero"
    return {"ids": ids, "variants": receipts, "status": status, "outcome": outcome,
            "retryable": bool(failed), "capped": capped, "api_calls": api_calls}
