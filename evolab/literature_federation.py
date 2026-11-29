"""Fuse ranked public identifiers from PubMed and Europe PMC for Phase 2."""

from .literature_discovery import merge_ranked


def _record(registry, identifier):
    pmid = identifier if identifier.isascii() and identifier.isdecimal() else None
    return registry.setdefault(identifier, {
        "identifiers": {"pmid": pmid, "pmcids": [], "dois": [], "europe_pmc": []},
        "discoveries": [],
    })


def _event(receipt, provider, rank, stage):
    event = {"provider": provider, "name": receipt.get("name"), "query": receipt.get("query"),
             "rank": rank, "stage": receipt.get("stage", stage)}
    if receipt.get("searched_at"):
        event["searched_at"] = receipt["searched_at"]
    return event


def _add_pubmed(registry, receipts, stage):
    for receipt in receipts:
        for rank, pmid in enumerate(receipt["ids"], 1):
            _record(registry, pmid)["discoveries"].append(_event(receipt, "PubMed", rank, stage))


def _add_europe(registry, receipts):
    for receipt in receipts:
        represented = set()
        for candidate in receipt.get("candidates", ()):
            identifier = candidate["id"]
            represented.add(identifier)
            record = _record(registry, identifier)
            identifiers = record["identifiers"]
            native = {"source": candidate["source"], "id": candidate["source_id"]}
            if native not in identifiers["europe_pmc"]:
                identifiers["europe_pmc"].append(native)
            for field in ("pmcid", "doi"):
                value = candidate.get(field)
                if value and value not in identifiers[field + "s"]:
                    identifiers[field + "s"].append(value)
            event = _event(receipt, "Europe PMC", candidate["rank"], "planned")
            event.update(source=native["source"], source_id=native["id"], preprint=candidate.get("preprint", False))
            if candidate.get("pmid") and identifier != candidate["pmid"]:
                event["reported_pmid"] = candidate["pmid"]
            record["discoveries"].append(event)
        for rank, identifier in enumerate(receipt["ids"], 1):
            if identifier not in represented:
                _record(registry, identifier)["discoveries"].append(_event(receipt, "Europe PMC", rank, "planned"))


def fuse(pubmed_receipts, europe_receipts, *, supplemental_pubmed=()):
    """Return source-balanced ranks with the original rank of each discovery.

    Provider adapters supply canonical identifiers. Verified published PMIDs match
    across sources. Other identifiers and preprints retain their adapter identity.
    DOI and PMCID metadata do not imply version equivalence.
    """
    pubmed_receipts = tuple(pubmed_receipts)
    supplemental_pubmed = tuple(supplemental_pubmed)
    europe_receipts = tuple(europe_receipts)
    registry = {}
    _add_pubmed(registry, pubmed_receipts, "planned")
    _add_pubmed(registry, supplemental_pubmed, "adaptive")
    _add_europe(registry, europe_receipts)

    pubmed_ids = merge_ranked(pubmed_receipts + supplemental_pubmed)
    europe_ids = merge_ranked(europe_receipts)
    # Fuse the two source lists once so running more variants for one source
    # does not give that source additional votes in the inter-source ranking.
    ids = merge_ranked([{"ids": pubmed_ids}, {"ids": europe_ids}])
    return {"ids": ids, "pubmed_ids": pubmed_ids, "europe_ids": europe_ids, "records": registry}
