"""Audit existing discovery misses with one reference-only PubMed metadata request."""

import argparse
from collections import Counter
from pathlib import Path
import re
import sys
from time import perf_counter
from unicodedata import normalize

from defusedxml.ElementTree import fromstring

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab import ai_gateway, literature_four_query, pubmed_review
from evolab.storage import write_json
from scripts.eval_hsre_decoupled import _load_sealed, _read, _seal, _utc
from scripts.eval_literature_qualification import digest


def _requests(diagnosis):
    misses = diagnosis["separate_discovery_cases"]
    references = sorted({identifier for case in misses for identifier in
                         case["known_direct_references_outside_pool"]}, key=int)
    if not 0 < len(references) <= 100 or not all(re.fullmatch(r"[1-9][0-9]{0,11}", p) for p in references):
        raise ValueError("Use exactly one bounded batch of canonical PubMed reference IDs.")
    return misses, references


def _parse_records(raw, requested):
    root = fromstring(raw)
    records = pubmed_review.parse_records(raw)
    if not records.keys() <= set(requested):
        raise ValueError("PubMed returned a record outside the planned reference-only batch.")
    for entry in root:
        citation = entry.find("MedlineCitation")
        identifier = entry.findtext(".//PMID")
        if identifier in records:
            record = records[identifier]
            record["citation_status"] = citation.get("Status") if citation is not None else None
            record["indexing_method"] = citation.get("IndexingMethod") if citation is not None else None
    return records


def fetch(args):
    if args.out.exists():
        raise ValueError("Choose a new observations file for the diagnostic.")
    _, requested = _requests(_read(args.diagnosis))
    started = perf_counter()
    started_at = _utc()
    with ai_gateway.scope(args.workspace, user="fixture", literature_search=True):
        raw = literature_four_query._get_once("efetch.fcgi", id=",".join(requested), retmode="xml")
    records = _parse_records(raw, requested)
    receipt = {"started_at_utc": started_at, "diagnosis_sha256": digest(args.diagnosis),
               "provider": "PubMed", "operation": "EFetch", "metadata_requests": 1,
               "esearch_requests": 0, "response_bytes": len(raw), "requested_pmids": requested,
               "elapsed_seconds": round(perf_counter() - started, 5), "records": records}
    _seal(args.out, receipt)
    print(f"PubMed returned {len(records)} of {len(requested)} nominated records.", flush=True)


def _split(text, operator):
    """Return only top-level Boolean cuts, honoring quoted strings and field tags."""
    groups, start, depth, quotes, brackets = [], 0, 0, False, False
    needle = f" {operator} "
    for pos, char in enumerate(text):
        if char == '"':
            quotes = not quotes
        if quotes:
            continue
        if char in "[]":
            brackets = char == "["
        if brackets:
            continue
        depth += (char == "(") - (char == ")")
        if depth == 0 and text.startswith(needle, pos):
            groups.append(text[start:pos].strip())
            start = pos + len(needle)
    return [*groups, text[start:].strip()]


def _unwrap(text):
    value = text.strip()
    while value.startswith("(") and value.endswith(")"):
        depth, quotes = 0, False
        end = None
        for pos, char in enumerate(value):
            if char == '"':
                quotes = not quotes
            if quotes:
                continue
            depth += (char == "(") - (char == ")")
            if depth == 0:
                end = pos
                break
        if end != len(value) - 1:
            break
        value = value[1:-1].strip()
    return value


def _pieces(expression):
    expression = _unwrap(expression)
    for operator in ("OR", "AND"):
        parts = _split(expression, operator)
        if len(parts) > 1:
            return list(dict.fromkeys(piece for part in parts for piece in _pieces(part)))
    return [_unwrap(expression)] if expression else []


def _phrase(text):
    return " ".join(re.findall(r"[^\W_]+", normalize("NFKC", text).casefold()))


def _lexical_trace(query, record):
    abstract = record.get("abstract") or []
    title_abstract = [_phrase(record["title"]), *map(_phrase, abstract)]
    indexed = [*title_abstract, *map(_phrase, record.get("indexing", []))]
    output = []
    for group in _split(_unwrap(query), "AND"):
        exact, matched = [], []
        for alias in _pieces(group):
            text = _phrase(re.sub(r"\[[^\]]+\]", "", alias))
            if not text:
                continue
            exact.append(alias)
            fields = title_abstract if alias.casefold().endswith("[title/abstract]") else indexed
            if any(f" {text} " in f" {field} " for field in fields):
                matched.append(alias)
        output.append({"clause": group, "aliases": exact, "exact_phrase_evidence": matched})
    return output


def audit(args):
    diagnosis, depth = _read(args.diagnosis), _read(args.depth)
    observed = _load_sealed(args.observations)
    misses, requested = _requests(diagnosis)
    if (args.out.exists() or observed["diagnosis_sha256"] != digest(args.diagnosis)
            or observed["requested_pmids"] != requested
            or depth["judgment_sha256"] != diagnosis["judgment_sha256"]):
        raise ValueError("Choose a new report path and supply matching diagnostic inputs.")
    records = observed["records"]
    rows = []
    for case in misses:
        case_id = case["id"]
        nominates = case["known_direct_references_outside_pool"]
        depth_routes = [route for route in depth["routes"] if route["id"] == case_id]
        if any(route["query"] not in {item["query"] for item in case["routes"]} for route in depth_routes):
            raise ValueError("The depth probe changed a historical request.")
        recovered = [hit for route in depth_routes for hit in route["known_direct_recovered"]]
        overlap = next((row for row in (diagnosis.get("existing_budget_controls") or {}).get("overlapping_cases", [])
                        if row["id"] == case_id), None)
        routes = []
        for route in case["routes"]:
            translation = route.get("translation") or ""
            routes.append({**route, "title_abstract_tags": route["query"].count("[Title/Abstract]"),
                           "translation_author_journal_tags": dict(Counter(tag.casefold() for tag in
                               re.findall(r"\[(Author|Journal)\]", translation, flags=re.IGNORECASE))),
                           "diagnostic_phrase_evidence": {
                               identifier: _lexical_trace(route["query"], records[identifier])
                               for identifier in nominates if identifier in records},
                           })
        rows.append({"id": case_id, "domain": case["domain"], "question": case["question"],
                     "candidate_count": case["candidate_count"], "observable_flags": case["observable_flags"],
                     "current_pubmed_records": [
                         {"pmid": p, "title": records[p]["title"], "citation_status": records[p]["citation_status"],
                          "indexing_method": records[p]["indexing_method"], "date": records[p]["date"],
                          "mesh": records[p]["indexing"], "abstract_available": bool(records[p]["abstract"]),
                          "record_digest": records[p]["digest"]} for p in nominates if p in records],
                     "not_returned_by_current_efetch": sorted(set(nominates) - records.keys()),
                     "known_direct_below_current_cap": recovered,
                     "capped_routes_replayed": len(depth_routes),
                     "earlier_extra_route_control": overlap, "routes": routes})
    write_json(args.out, {"diagnosis_sha256": digest(args.diagnosis), "depth_sha256": digest(args.depth),
                          "metadata_observation_sha256": digest(args.observations),
                          "case_count": len(rows), "nominated_reference_count": len(requested),
                          "observed_current_pubmed_reference_count": len(records),
                          "current_citation_status": Counter(record["citation_status"] or "unspecified"
                                                             for record in records.values()),
                          "references_with_abstract": sum(bool(record["abstract"]) for record in records.values()),
                          "references_with_mesh": sum(bool(record["indexing"]) for record in records.values()),
                          "current_metadata_requests": observed["metadata_requests"],
                          "current_esearch_requests": 0, "current_response_bytes": observed["response_bytes"],
                          "current_metadata_elapsed_seconds": observed["elapsed_seconds"],
                          "limits": ["Exact phrase checks find literal language in titles, abstract passages and MeSH "
                                     "headings. They do not emulate PubMed Automatic Term Mapping, match the complete "
                                     "provider index, establish Boolean truth or identify a causal query rewrite.",
                                     "Reference EFetch identifies current PubMed record coverage. It gives no evidence "
                                     "about historical indexing, records absent from the nominated set or absent public "
                                     "literature across other sources.",
                                     "The reference-only receipt is retrospective evaluation evidence. Its IDs, terms "
                                     "and metadata never enter planning, candidate pools or ranks."],
                          "cases": rows})
    print(f"Audited {len(rows)} misses with {len(records)}/{len(requested)} current PubMed references.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(required=True)
    collect = modes.add_parser("fetch")
    collect.add_argument("--diagnosis", type=Path, required=True)
    collect.add_argument("--workspace", type=Path, required=True)
    collect.add_argument("--out", type=Path, required=True)
    collect.set_defaults(action=fetch)
    score = modes.add_parser("audit")
    for name in ("diagnosis", "depth", "observations", "out"):
        score.add_argument(f"--{name}", type=Path, required=True)
    score.set_defaults(action=audit)
    args = parser.parse_args()
    args.action(args)


if __name__ == "__main__":
    main()
