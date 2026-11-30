"""Isolated HSRE retrieval with progressive PubMed and optional discovery sources."""

import re
from time import perf_counter, sleep
from xml.etree.ElementTree import ParseError

from defusedxml.ElementTree import fromstring

from . import data_policy, egress, hsre_term_routes, literature_adaptive, literature_discovery
from . import literature_europe_pmc, literature_federation, literature_first_page
from .literature_four_query import _fetch, _get_once


_PMID = re.compile(r"[1-9][0-9]{0,11}")
_FIELDS = {"condition": "population", "population": "population", "species": "species",
           "intervention": "exposure", "exposure": "exposure", "comparison": "comparison",
           "comparator": "comparison", "reference_standard": "comparison", "outcome": "outcomes",
           "measurement_method": "exposure", "mediator": "exposure"}
MAX_PUBMED_SEARCHES = 4
_PAGE = 10


def _pubmed(routes, get, pace, *, checkpoint_for=None, check_stop=None):
    receipts = []
    for route in routes:
        if check_stop is not None:
            check_stop()
        try:
            checkpoint = checkpoint_for(route) if checkpoint_for is not None else None
            answer = literature_discovery.discover([route], get=get, limit=100, sleeper=pace, checkpoint=checkpoint)
            receipts.extend(answer["variants"])
        except (egress.EgressBlocked, data_policy.PolicyViolation):
            receipts.append({**route, "provider": "PubMed", "status": "denied", "ids": [],
                             "total": None, "capped": None, "warnings": {}})
    return receipts


def _next_pass(initial, remaining):
    signals = literature_adaptive._signals(initial)
    reason = literature_adaptive._decision(signals)
    if reason == "provider_unavailable" or not remaining:
        return reason, []
    if reason == "sufficient":
        # A mapped, uncapped and sufficient first pass still gets one complementary branch.
        return reason, remaining[:1]
    return reason, remaining


def _optional(name, callback, *inputs):
    if callback is None:
        return None
    try:
        receipt = callback(*inputs)
        ids = receipt["ids"]
        if (not isinstance(ids, list) or len(ids) > 100 or len(ids) != len(set(ids))
                or any(not isinstance(i, str) or not i.strip() for i in ids)):
            raise ValueError("Invalid discovery receipt.")
        return {"status": "complete", **receipt, "provider": name}
    except (egress.EgressBlocked, data_policy.PolicyViolation):
        return {"provider": name, "status": "denied", "ids": []}
    except (OSError, ValueError, KeyError, TypeError):
        return {"provider": name, "status": "failed", "ids": []}


def pubmed_references(seeds, *, get=_get_once, pace=sleep):
    """Discover published backward links from the returned PubMed seed metadata."""
    if any(not isinstance(i, str) or not _PMID.fullmatch(i) for i in seeds) or len(seeds) > 2:
        raise ValueError("Citation discovery needs at most two returned PubMed identifiers.")
    if not seeds:
        return {"ids": [], "status": "empty", "api_calls": 0, "links": []}
    pace(.36)
    try:
        document = fromstring(get("efetch.fcgi", id=",".join(seeds), retmode="xml"))
        if document.tag != "PubmedArticleSet":
            raise ValueError("Expected PubMed articles with reference metadata.")
        links = []
        seen = set()
        for entry in document:
            seed = entry.findtext("MedlineCitation/PMID")
            if seed not in seeds:
                continue
            seen.add(seed)
            for rank, reference in enumerate(entry.findall("PubmedData/ReferenceList//Reference")[:25], 1):
                for node in reference.findall("ArticleIdList/ArticleId"):
                    if node.get("IdType") == "pubmed" and _PMID.fullmatch(node.text or ""):
                        links.append({"seed": seed, "id": node.text, "rank": rank, "direction": "references"})
        status = "failed" if not seen else "partial" if seen != set(seeds) else "complete" if links else "no_edges"
        return {"ids": list(dict.fromkeys(link["id"] for link in links if link["id"] not in seeds)),
                "status": status, "api_calls": 1, "links": links}
    except (egress.EgressBlocked, data_policy.PolicyViolation):
        return {"ids": [], "status": "denied", "api_calls": 1, "links": []}
    except (OSError, ValueError, TypeError, ParseError):
        return {"ids": [], "status": "failed", "api_calls": 1, "links": []}


def _ranking_intent(graph):
    entities = {node["id"]: node["label"] for node in graph["entities"] if node["status"] != "unresolved"}
    fields = {}
    for frame in graph["frames"]:
        for binding in frame["role_bindings"]:
            name, label = _FIELDS.get(binding["role"]), entities.get(binding["entity_id"])
            if name and label and label not in fields.setdefault(name, []):
                fields[name].append(label)
    return {"question": graph["original_wording"], "fields": {name: " OR ".join(terms) for name, terms in fields.items()}}


def _page(ids, metadata):
    return [{"id": identifier, **{key: metadata[identifier][key] for key in
                                  ("pmid", "title", "abstract", "journal", "date")}}
            for identifier in ids[:_PAGE] if identifier in metadata]


def search_graph(graph, *, validate, term_resolver=None, europe=False, citations=False, dense=None,
                 get=_get_once, pace=sleep, on_first_page=None):
    """Search a validated graph using at most four PubMed discovery requests.

    Supplemental sources are opt-in. Each receives one fusion vote. Progress and
    final results carry separate timings and provenance. The caller owns the
    existing literature gateway scope and the graph-validation policy.
    """
    start = perf_counter()
    validate(graph)
    plan = hsre_term_routes.routes(graph, term_resolver=term_resolver, limit=MAX_PUBMED_SEARCHES)
    if len(plan) > MAX_PUBMED_SEARCHES or len({route["query"] for route in plan}) != len(plan):
        raise ValueError("The discovery plan exceeds its distinct PubMed request budget.")
    initial = _pubmed(plan[:2], get, pace)
    metadata_calls = 0
    first_page_seconds = None
    if on_first_page and initial:
        first_ids = literature_discovery.merge_ranked(initial)[:_PAGE]
        early, status, metadata_calls = _fetch(first_ids, get, pace)
        first_page_seconds = round(perf_counter() - start, 4)
        on_first_page({"ids": first_ids, "first_page": _page(first_ids, early), "page_status": status,
                       "elapsed_seconds": first_page_seconds})

    reason, remaining = _next_pass(initial, plan[2:])
    more = _pubmed(remaining, get, pace)
    pubmed = initial + more
    pubmed_ids = literature_discovery.merge_ranked(pubmed)
    europe_query = next((route["europe_pmc_query"] for route in plan if route.get("europe_pmc_query")), None)
    europe_row = _optional("Europe PMC", literature_europe_pmc.search if europe and europe_query else None,
                           europe_query)
    dense_row = _optional("Dense", dense, graph["original_wording"]) if plan else None
    citation_row = pubmed_references(pubmed_ids[:2], get=get, pace=pace) if citations else None
    base = literature_federation.fuse(initial, [europe_row] if europe_row else [], supplemental_pubmed=more)
    sources = [{"provider": "PubMed", "ids": pubmed_ids}, {
        "provider": "Europe PMC", "ids": base["europe_ids"]}]
    for entry, source in ((dense_row, "Dense"), (citation_row, "Citations")):
        if not entry:
            continue
        sources.append({"provider": source, "ids": entry["ids"]})
        for rank, identifier in enumerate(entry["ids"], 1):
            record = literature_federation._record(base["records"], identifier)
            record["discoveries"].append({"provider": source, "rank": rank, "stage": "supplemental"})
    fused = literature_discovery.merge_ranked(sources)
    shortlist = fused[:literature_first_page.RERANK_LIMIT]
    fetchable = [i for i in shortlist if _PMID.fullmatch(i)]
    records, page_status, calls = _fetch(fetchable, get, pace)
    head = literature_first_page.rank(shortlist, records, _ranking_intent(graph), pubmed) if records else shortlist
    ranked = head + fused[len(shortlist):]
    if europe_row:
        for paper in europe_row.get("candidates", ()):
            if paper.get("title"):
                records.setdefault(paper["id"], {"pmid": paper.get("pmid"), "title": paper["title"],
                                                  "abstract": [], "journal": "", "date": ""})
    page = _page(ranked, records)
    if page and len(page) < min(_PAGE, len(ranked)):
        page_status = "partial"
    elif page and not fetchable:
        page_status = "ready"
    incomplete = (not pubmed or any(r["status"] != "complete" for r in pubmed)
                  or any(r and r["status"] in {"denied", "failed", "partial"}
                         for r in (europe_row, dense_row, citation_row)))
    return {
        "outcome": "candidates" if fused else "undetermined" if incomplete else "zero",
        "ranked_ids": ranked, "unreranked_ids": fused, "first_page": page, "page_status": page_status,
        "first_page_seconds": first_page_seconds, "completion_seconds": round(perf_counter() - start, 4),
        "metadata_calls": metadata_calls + calls, "pubmed_search_calls": len(pubmed), "pubmed_queries": pubmed,
        "adaptive_reason": reason, "source_lists": sources, "records": base["records"],
        "europe": europe_row, "dense": dense_row, "citations": citation_row,
    }


def search_question(question, *, interpret, validate, **discovery_options):
    """Generate and validate a graph, then execute the same isolated discovery path."""
    start = perf_counter()
    interpretation = interpret(question)
    if interpretation.get("graph") is None:
        return {"outcome": "undetermined", "interpretation": interpretation, "ranked_ids": [],
                "end_to_end_seconds": round(perf_counter() - start, 4)}
    result = search_graph(interpretation["graph"], validate=validate, **discovery_options)
    return {**result, "interpretation": interpretation, "end_to_end_seconds": round(perf_counter() - start, 4)}
