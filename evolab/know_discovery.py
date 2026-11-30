"""Collect an independently browsable Know discovery using the staged HSRE runner."""

from base64 import b64decode, b64encode
from binascii import Error as Base64Error
from functools import partial
import json

from . import ai_gateway, hsre_direct_planning, hsre_discovery, hsre_independent_discovery
from . import hsre_scientific_judging, hsre_stabilized_search, literature_discovery, literature_four_query
from .storage import read_json, write_json


_POLICY_VERSION = 1
_FIELDS = ("population", "exposure", "comparison", "outcomes", "time_frame", "species", "strain", "sex")
_PACER = hsre_stabilized_search.PubMedPacer()


def _read_receipt(path):
    try:
        receipt = read_json(path)
    except (FileNotFoundError, UnicodeError, json.JSONDecodeError):
        return None
    if not isinstance(receipt, dict) or "value" not in receipt:
        return None
    value = receipt["value"]
    return value if receipt.get("digest") == literature_discovery._digest(value) else None


def _save_receipt(path, value):
    write_json(path, {"value": value, "digest": literature_discovery._digest(value)})


class _MetadataCheckpoint(hsre_stabilized_search.MetadataCache):
    """Persist exact authorized PubMed metadata batches, including valid partial responses."""

    def __init__(self, folder):
        super().__init__()
        self.folder = folder
        for path in folder.glob("*.json"):
            if value := _read_receipt(path):
                try:
                    super().remember(b64decode(value["xml"], validate=True), value["requested"])
                except (Base64Error, KeyError, TypeError, ValueError):
                    continue

    def remember(self, raw, requested):
        records = super().remember(raw, requested)
        if records:
            # Partial batches keep only returned citations. A later resume can fill their gaps.
            xml = b"<PubmedArticleSet>" + b"".join(records.values()) + b"</PubmedArticleSet>"
            entry = {"requested": list(records), "xml": b64encode(xml).decode("ascii")}
            _save_receipt(self.folder / f"{literature_discovery._digest(entry)}.json", entry)
        return records


def collect(question, fields, *, title_only, checkpoint, publish, check_stop, get=None):
    """Publish publications early and return the complete ranked candidate registry.

    The caller serializes one search version, owns its literature and AI scope,
    and supplies an independent worker checkpoint directory for that version.
    """
    if (not isinstance(question, str) or not question.strip() or len(question) > 8000
            or not isinstance(fields, dict) or type(title_only) is not bool):
        raise ValueError("A discovery needs the original question, confirmed fields, and a search scope.")
    confirmed = {key: fields[key].strip() for key in _FIELDS
                 if isinstance(fields.get(key), str) and fields[key].strip()}
    # Default discovery keeps each planned route's scope: mapped routes use PubMed term
    # mapping and focused routes use title/abstract phrases. Title-only restricts every route.
    mode = "pubmed_title" if title_only else None
    identity = literature_discovery._digest([_POLICY_VERSION, question, confirmed, mode])
    root = checkpoint / identity
    check_stop()
    metadata = _MetadataCheckpoint(root / "metadata")
    get = get or literature_four_query._get_once

    def request(endpoint, **params):
        check_stop()
        return get(endpoint, **params)

    def plan(original, *, usage):
        path = root / "plan.json"
        if receipt := _read_receipt(path):
            return receipt
        check_stop()
        receipt = hsre_direct_planning.plan_routes(original, usage=usage, confirmed_fields=confirmed,
                                                  field_mode=mode)
        _save_receipt(path, receipt)
        return receipt

    def freeze_followup(reason, routes, initial_receipts):
        path = root / "followup.json"
        if saved := _read_receipt(path):
            return saved["reason"], saved["routes"]
        if any(receipt["status"] == "complete" for receipt in initial_receipts):
            _save_receipt(path, {"reason": reason, "routes": routes})
        return reason, routes

    def query_checkpoint(route):
        return root / "queries" / f"{literature_discovery._digest(route)}.json"

    def assess(packet, *, usage):
        path = root / "scores" / f"{literature_discovery._digest(packet)}.json"
        if receipt := _read_receipt(path):
            return receipt
        check_stop()
        receipt = hsre_scientific_judging.assess_batch(packet, usage=usage)
        if receipt["status"] == "ready":
            _save_receipt(path, receipt)
        return receipt

    def deliver(event):
        check_stop()
        publish(event)

    retrieval = partial(hsre_discovery._pubmed, checkpoint_for=query_checkpoint, check_stop=check_stop)
    discover = partial(hsre_independent_discovery.search_question, fields=confirmed, field_mode=mode,
                       pubmed_retrieval=retrieval, freeze_followup=freeze_followup)
    # Available AI capacity improves discovery. A busy gateway should yield the
    # lexical plan or deterministic rank immediately rather than wait behind review.
    with ai_gateway.background_rate_wait(None):
        result = hsre_stabilized_search.search(question, evidence_mode="query_sentences", planner=plan,
                                               assess_batch=assess, get=request, metadata_cache=metadata,
                                               pacer=_PACER, publish=deliver, discover=discover)
    check_stop()
    discovery = result["discovery"]
    ranked = result["ranked_ids"]
    records = metadata.records(ranked)
    limitations = list(discovery["limitations"])
    if len(records) < len(ranked):
        limitations.append({"source": "PubMed metadata", "status": "partial",
                            "missing_records": len(ranked) - len(records)})
    assessment = result["scientific_assessment"]
    if assessment["assessed"] < assessment["requested"]:
        limitations.append({"source": "Scientific ranking", "status": "partial" if assessment["assessed"] else "fallback"})
    return {
        "ranked_ids": ranked, "records": records,
        "discoveries": {pid: discovery["records"][pid]["discoveries"] for pid in ranked},
        "queries": [{**row, "reported_count": row.get("total")} for row in discovery["pubmed_queries"]],
        "outcome": discovery["outcome"], "used_lexical_fallback": discovery["used_lexical_fallback"],
        "limitations": limitations, "assessment": assessment,
    }
