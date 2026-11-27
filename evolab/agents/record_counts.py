"""Count distinct public literature records that named tools actually returned."""
from . import search_strategy
from .contracts import PUBLIC, RECEIPTS, _tool, array, choice, obj, text


def _records(receipt, kind):
    tool, value = receipt["tool"], receipt["value"]
    if kind == "trials" and tool == "trials_search":
        return {row["nct_id"] for row in value["trials"]}
    if kind == "papers":
        if tool == "pubmed_search":
            return {row["pmid"] for row in value["papers"]}
        if tool in ("europepmc_search", "search_variant"):
            result = value if tool == "search_variant" else {"pubmed": [], "europe_pmc": value["papers"]}
            return {identifier for identifier, _ in search_strategy._records(result)}
        if tool == "search_yield":
            return set(value["pmids"]) | {row["source"] + ":" + row["reference"]
                                          for group in value["other_sources"] for row in group}
        if tool in ("read_abstract", "read_full_text"):
            identifier = value["pmid"] if tool == "read_abstract" else value["source"]
            return {"PMC:" + identifier if identifier.startswith("PMC") else identifier}
    raise ValueError("Use public search or article receipts for the selected record kind.")


def count_records(ctx, args):
    evidence = ctx.evidence or {}
    sources = args["receipts"]
    subset = args.get("subset_receipts")
    all_refs = set(sources) | set(subset or [])
    if not sources or any(ref not in evidence or evidence[ref].get("data_class") != "public" for ref in all_refs):
        raise ValueError("Choose public source receipts from this run.")
    # Reuse Europe PMC's explicit MED-to-PMC links. Never merge distinct papers by shared title.
    aliases = {}
    for ref in all_refs:
        receipt = evidence[ref]
        value = receipt["value"]
        rows = (value["papers"] if receipt["tool"] == "europepmc_search" else
                value["europe_pmc"] if receipt["tool"] == "search_variant" else [])
        for row in rows:
            if row["source"] == "MED" and row.get("pmcid") and row["reference"].startswith("PMID "):
                aliases["PMC:" + row["pmcid"]] = row["reference"][5:]

    def unique(refs):
        return {aliases.get(identifier, identifier) for ref in refs for identifier in _records(evidence[ref], args["kind"])}

    total = unique(sources)
    matched = total if subset is None else unique(subset)
    if not matched <= total:
        raise ValueError("Every matched record must be in the selected source receipts.")
    return {"kind": args["kind"], "matched": len(matched), "total": len(total)}


def tool_definition():
    kind = choice("papers", "trials")
    integer = {"type": "integer", "minimum": 0}
    return _tool("count_records", "Count distinct public papers or trial registrations returned in source receipts. "
                 "For 'matched of total', optionally pass the receipts returning only the matched subset. "
                 "Omit subset_receipts to count all. Cite this count receipt for record counts.",
                 {"kind": kind, "receipts": RECEIPTS, "subset_receipts": array(text(24, 2), 20)},
                 obj({"kind": kind, "matched": integer, "total": integer}),
                 count_records, PUBLIC, .05, optional=("subset_receipts",))
