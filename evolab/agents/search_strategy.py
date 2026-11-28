"""A bounded cross-database search and the investigator's handoff to Know screening."""

import hashlib
import json
import re
from textwrap import shorten

from .. import lifecycle, pubmed_review
from ..storage import file_lock, read_json, write_json
from . import contracts as t, literature, validation


METHODS = ("confirmed concepts", "synonyms", "MeSH terms", "alternative exposure", "population filter",
           "broader population", "broader exposure", "broader outcome", "broader terms")
WIDENING = frozenset(METHODS[-4:])
CORE_VARIANT = (
    "Start with method 'confirmed concepts' and no separate PubMed filters. Search the confirmed exposure or "
    "intervention and main outcome as concept blocks joined by AND. Within each block join the confirmed "
    "wording with phrases used in primary study titles using OR. Translate general words like management "
    "into the clinical action (control, lowering, treatment target) and outcomes into specific endpoints "
    "(events, mortality, hospitalization) that fit the question. Avoid requiring a generic word shared by "
    "only some of the synonyms. In PubMed, OR plain terms with known MeSH headings for the "
    "same concepts so unindexed records can still match. Keep both exposures in a focused joint-exposure "
    "question. Leave out genes, pathways and other mechanisms unless the confirmed question names them."
)
PUBMED_CANDIDATES = 100
MAX_CANDIDATES = 6 * (PUBMED_CANDIDATES + 10)  # Six variants, including ten Europe PMC records each.
MEANING_FILLER = frozenset(
    "a an the as of for in on to or and with by from used acting factor factors agent agents role roles "
    "type types effect effects".split()
)


def normalize_variant_arguments(args):
    """Meanings are optional planning hints. Keep a bounded list even if a model describes them at length."""
    if "exposure_meanings" not in args:
        return args
    raw = args["exposure_meanings"]
    if not isinstance(raw, list):
        raw = [raw]
    # Keep whole words so a clipped descriptor does not become a spurious search term.
    meanings = [shorten(m, 120, placeholder="") or m.strip()[:120] for m in raw if isinstance(m, str) and m.strip()]
    return {**args, "exposure_meanings": list(dict.fromkeys(meanings))[:3]}


def _tokens(text):
    return set(re.findall(r"\w+", text.casefold())) - MEANING_FILLER


def unsearched_meanings(variants):
    """Declared exposure meanings that no variant has searched with all of their distinctive words."""
    meanings = (variants[0].get("exposure_meanings") or []) if variants else []
    if len(meanings) < 2:
        return []
    searched = [_tokens(v["pubmed_query"] + " " + v["europe_pmc_query"]) for v in variants]
    words = [_tokens(meaning) for meaning in meanings]
    shared = set.intersection(*words)
    return [meaning for meaning, tokens in zip(meanings, words)
            if not any(tokens - shared <= query for query in searched)]


def _confirmed(project):
    if not project.get("confirmed_at") or not project.get("review_id"):
        raise ValueError("Confirm the question and search terms in Ask before starting this search.")


def _records(result):
    previews = {p["pmid"]: p for p in result["pubmed"]}
    for pmid in result.get("pmids", previews):
        yield pmid, previews.get(pmid)
    for p in result["europe_pmc"]:
        source, ref = p["source"], p["reference"]
        if source == "MED" and re.fullmatch(r"PMID [1-9][0-9]{0,8}", ref):
            yield ref[5:], p
        elif re.fullmatch(r"[A-Z]{2,8}", source):
            native = ref.removeprefix(source + ":")
            if re.fullmatch(r"[A-Za-z0-9._-]{1,40}", native):
                yield source + ":" + native, p


def _variants(evidence):
    return [r["value"] for r in evidence.values() if r["tool"] == "search_variant"]


def search_variant(ctx, args):
    _confirmed(ctx.project)
    previous = _variants(ctx.evidence or {})
    if len(previous) >= 6:
        raise validation.ReportProblems(["search_variant: six variants already ran. Call search_yield."])
    if not previous:
        # Keep the opening variant free of separate filters, including indexing filters
        # that would omit newly published records. Preserve the actual concept blocks.
        args = {**normalize_variant_arguments(args), "method": "confirmed concepts", "filters": []}
    else:
        args = {k: v for k, v in args.items() if k != "exposure_meanings"}
    query = (args["pubmed_query"], args["europe_pmc_query"])
    normalized = tuple(s.strip().casefold() for s in query)
    if any(normalized == (v["pubmed_query"].strip().casefold(), v["europe_pmc_query"].strip().casefold())
           for v in previous):
        raise validation.ReportProblems(["search_variant: this query already ran. Use a distinct query."])
    pubmed = literature.pubmed_search(ctx, {"query": query[0], "filters": args["filters"], "max": 20},
                                      with_totals=True, best_match=True, pmid_limit=PUBMED_CANDIDATES)
    europe = literature.europepmc_search(ctx, {"query": query[1], "include_preprints": True}, with_totals=True)
    return {**args, "pubmed": pubmed["papers"], "pmids": pubmed["pmids"],
            "europe_pmc": europe["papers"],
            "pubmed_hits": pubmed["total"], "europe_pmc_hits": europe["total"],
            "pubmed_returned": len(pubmed["pmids"]), "europe_pmc_returned": len(europe["papers"])}


def _capped(query):
    return any(query[src + "_hits"] is None or query[src + "_hits"] > query[src + "_returned"]
               for src in ("pubmed", "europe_pmc"))


def search_yield(ctx, args):
    variants = _variants(ctx.evidence or {})
    _confirmed(ctx.project)
    if not 3 <= len(variants) <= 6:
        raise validation.ReportProblems([f"search_yield: {len(variants)} variants succeeded. Run three to six distinct variants."])
    # MED and PubMed share PMIDs. Europe PMC associates some MED citations with a
    # PMC record explicitly; matching a title alone could conflate distinct papers.
    aliases = {p["pmcid"]: p["reference"][5:] for v in variants for p in v["europe_pmc"]
               if p["source"] == "MED" and p.get("pmcid") and re.fullmatch(r"PMID [1-9][0-9]{0,8}", p["reference"])}
    seen, queries, other = set(), [], []
    for v in variants:
        found = {}
        for identifier, paper in _records(v):
            if identifier.startswith("PMC:"):
                identifier = aliases.get(identifier[4:], identifier)
            found[identifier] = paper
        fresh = found.keys() - seen
        external = [{"source": ref.split(":", 1)[0], "reference": ref.split(":", 1)[1]}
                    for ref in sorted(fresh) if ":" in ref]
        if external:
            other.append(external)
        queries.append({k: v[k] for k in ("pubmed_query", "europe_pmc_query", "method", "filters", "pubmed_hits", "europe_pmc_hits", "pubmed_returned", "europe_pmc_returned")}
                       | {"unique_returned": len(found), "new_records": len(fresh), "overlap": len(found) - len(fresh)})
        seen.update(found)
    missing = unsearched_meanings(variants)
    last = queries[-1]
    saturated = last["unique_returned"] > 0 and last["overlap"] > last["new_records"]
    capped = any(_capped(v) for v in queries)
    gaps = []
    if missing:
        gaps.append({"kind": "unsearched_meanings", "meanings": missing,
                     "guidance": "Try a focused query using the missing meaning and the other confirmed concepts."})
    if len(seen) < 10 and not any(v["method"] in WIDENING for v in variants[1:]):
        gaps.append({"kind": "small_retrieval", "guidance": "Try a broader exposure, outcome or population."})
    if not saturated:
        gaps.append({"kind": "not_saturated", "guidance": "A distinct query using another core synonym could find more candidates."})
    if capped:
        gaps.append({"kind": "capped_retrieval", "guidance": "Only ranked candidates were retrieved. Try a common title phrase "
                     "or an intervention versus comparator query to surface different studies."})
    return {"queries": queries, "variant_count": len(queries), "unique": len(seen),
            "pmids": sorted(ref for ref in seen if ref.isdecimal()), "other_sources": other,
            "saturated": saturated, "capped_retrieval": capped, "unsearched_meanings": missing,
            "gaps": gaps, "variants_remaining": 6 - len(queries)}


def prepare_synthesis(receipts):
    variants = _variants(receipts)
    if len(variants) < 3:
        raise validation.ReportProblems(["search_variant: run at least three distinct searches before rating adequacy."])
    if any(r["tool"] == "search_yield" and len(r["value"]["queries"]) == len(variants) for r in receipts.values()):
        return []
    return [{"name": "search_yield", "arguments": {"step_note": "Calculate the yield of the completed search variants."}}]


def _latest_yield(receipts):
    variants = _variants(receipts)
    return next((r for r in reversed(list(receipts.values())) if r["tool"] == "search_yield"
                 and len(r["value"]["queries"]) == len(variants)), None)


def synthesize_when(receipts, remaining_steps):
    """Offer a planner turn on actionable gaps while reserving a turn for the final report."""
    completed = len(_variants(receipts))
    if completed == 6 or completed >= 3 and remaining_steps <= 1:
        return True
    latest = _latest_yield(receipts)
    return latest is not None and not latest["value"]["gaps"]


def _saturation_note(value):
    if value["saturated"]:
        note = "The last variant returned more previously retrieved candidates than new candidates."
    else:
        note = "The last variant did not show saturation among the returned candidates."
    if value["capped_retrieval"]:
        note += " Complete database retrieval was not established for every variant."
    if value.get("unsearched_meanings"):
        note += " Some meanings of the exposure were not searched separately."
    return note


def synthesis_evidence(receipts):
    latest = _latest_yield(receipts)
    value = latest["value"]
    return {"final_yield_receipt": latest["id"], "queries": value["queries"],
            "variant_count": value.get("variant_count", len(value["queries"])),
            "unique_candidates": value["unique"],
            "capped_retrieval": value["capped_retrieval"], "gaps": value.get("gaps", []),
            "saturation_note": _saturation_note(value),
            "study_counts": {r["id"]: r["value"] for r in receipts.values() if r["tool"] == "count_records"}}


def tool_definitions():
    criteria = {"pubmed_query": t.QUERY, "europe_pmc_query": t.QUERY, "filters": t.array(t.choice(*literature.FILTERS), 3),
                "method": t.choice(*METHODS)}
    base = {k: criteria[k] for k in ("pubmed_query", "europe_pmc_query", "method")}
    meanings = t.array(t.text(120, 1), 3)
    inputs = {**criteria, "exposure_meanings": meanings}
    count = {"type": "integer", "minimum": 0, "maximum": MAX_CANDIDATES}
    sources = t.obj({"source": t.text(8, 2), "reference": t.text(40, 1)})
    totals = dict.fromkeys(("pubmed_hits", "europe_pmc_hits"), {"type": ["integer", "null"], "minimum": 0})
    variant_fields = {**inputs, **totals, "pubmed_returned": count, "europe_pmc_returned": count,
                     "pubmed": t.array(t.obj({"pmid": t.PMID, "title": t.text(2000), "year": t.text(4), "journal": t.text()})),
                     "pmids": t.array(t.PMID, PUBMED_CANDIDATES),
                     "europe_pmc": t.array(t.obj({"source": t.text(), "reference": t.text(), "pmcid": t.text(12),
                                                  "title": t.text(2000), "preprint": {"type":"boolean"}}), 10)}
    variant = t.obj(variant_fields, required=[k for k in variant_fields if k != "exposure_meanings"])
    query_result = t.obj({**base, **totals, "filters": criteria["filters"], **dict.fromkeys(("pubmed_returned", "europe_pmc_returned", "unique_returned", "new_records", "overlap"), count)})
    gap = t.obj({"kind": t.choice("unsearched_meanings", "small_retrieval", "not_saturated", "capped_retrieval"),
                 "guidance": t.text(240), "meanings": meanings}, required=["kind", "guidance"])
    summary = t.obj({"queries": t.array(query_result, 6, 3), "variant_count": {"type": "integer", "minimum": 3, "maximum": 6},
                     "unique": count,
                     "pmids": t.array(t.PMID, MAX_CANDIDATES), "other_sources": t.array(t.array(sources, 10), 6),
                     "saturated": {"type":"boolean"}, "capped_retrieval": {"type":"boolean"},
                     "unsearched_meanings": meanings, "gaps": t.array(gap, 4),
                     "variants_remaining": {"type": "integer", "minimum": 0, "maximum": 3}})
    return (t._tool("search_variant", "Search one distinct variant in PubMed and Europe PMC including preprints. "
                    "Use method 'confirmed concepts' and no separate PubMed filters for the first variant, and list "
                    "up to three distinct exposure_meanings as short phrases. Use [] for an unambiguous exposure.",
                    inputs, variant, search_variant, t.PUBLIC, 4, optional=("exposure_meanings",),
                    normalize_arguments=normalize_variant_arguments),
            t._tool("search_yield", "After three variants, deduplicate candidates and return coverage gaps, possible next "
                    "queries and the number of variants remaining. Recalculate after further searches.",
                    {}, summary, search_yield, t.PUBLIC, .05))


def _limited_yield(report):
    # Older receipts predate the structured gap list.
    return (report["unique"] < 10 or not report["saturated"] or report["capped_retrieval"] or
            bool(report.get("unsearched_meanings") or report.get("gaps")))


def validate_final_problems(output, receipts, *, bound_note=True):
    problems = []
    cited = [receipts[key] for key in output["receipts"] if key in receipts]
    yields = [r for r in cited if r["tool"] == "search_yield"]
    if len(yields) != 1:
        problems.append("receipts: cite exactly one final search_yield with the queries and deduplicated results.")
    for r in cited:
        if r["tool"] not in {"search_yield", "count_records"}:
            problems.append(f"receipts: {r['id']} must be a final search_yield or study count.")
    variants = _variants(receipts)
    for record in yields:
        report = record["value"]
        if len(report["queries"]) != len(variants):
            problems.append(f"receipts: recalculate {record['id']} after adding variants.")
        if output["adequacy"] == "adequate" and _limited_yield(report):
            problems.append(f"adequacy: {record['id']} shows limited coverage. Choose limited or inadequate.")
        if bound_note and output["saturation_note"] != _saturation_note(report):
            problems.append(f"saturation_note: copy the verified saturation note supplied for {record['id']}.")
    return problems


def validate_final(output, receipts, *, bound_note=True):
    problems = validate_final_problems(output, receipts, bound_note=bound_note)
    if problems:
        raise ValueError("\n".join(problems))


def synthesis_schema(schema, receipts):
    latest = _latest_yield(receipts)
    if latest:
        fields = schema["properties"]
        fields["receipts"]["items"]["enum"] = [latest["id"], *(
            r["id"] for r in receipts.values() if r["tool"] == "count_records")]
        totals = latest["value"]
        fields["saturation_note"]["enum"] = [_saturation_note(totals)]
        if _limited_yield(totals):
            fields["adequacy"]["enum"] = ["limited", "inadequate"]
    return schema


def make_spec():
    from .runtime import AgentSpec
    return AgentSpec(name="search_strategist", version="7", model_tier="fast", synthesis_tier="strong", max_parallel=1,
        tools=("get_project", "search_variant", "search_yield","count_records"),
        instructions=("Find relevant literature for the confirmed question. Inspect the project question and Ask fields. "
            "If Ask has blank fields or an outcome that repeats the full question, identify the concepts from the question. "
            + CORE_VARIANT + " Run that first pair of queries before reading titles or planning narrower variants. "
            "Build three to six distinct variants. Call search_variant sequentially. Use database-appropriate syntax "
            "and keep the Europe PMC title and abstract terms usable for preprints. When an exposure word has several "
            "plausible meanings, list up to three in exposure_meanings on the first variant (short searchable phrases, "
            "e.g. psychosocial stress and oxidative stress). Use an empty list for an unambiguous exposure. Search "
            "each distinct meaning using its words in both queries. When one meaning "
            "dominates the broad result list, search for the less represented meaning explicitly. Keep the other "
            "confirmed concepts in these focused variants. "
            "Use titles to find alternative names for the confirmed concepts, not new targets. For a drug class include "
            "common generic drug names as OR alternatives. For an intervention comparison, run a focused title-style "
            "variant phrased as '<intervention> versus <comparator>' (e.g. intensive versus standard treatment), "
            "dropping redundant outcome or population restrictions. If reviews dominate, narrow to primary "
            "reports with a study design or publication-type filter. If the relevant set is sparse, widen the query "
            "with the matching broader method and explain the change in step_note. For a sparse outcome or population, "
            "also try core exposure terms without that constraint. "
            "Call search_yield after at least three variants. Inspect its gaps and variants_remaining. If an informative "
            "variant remains, run it and recalculate yield. Otherwise return ready_for_synthesis=true. Stop after six "
            "variants. Rate adequacy and explain scope, retrieval limits, remaining gaps and saturation. Titles are "
            "candidates for human-approved screening. Cite the latest yield and any count_records receipt used for study counts. "
            "Use one short sentence on the query coverage and one on its limitations. Describe candidate records "
            "only. Leave eligible-study counts to screening. Copy the supplied saturation note."),
        output_schema=t.obj({"headline":t.text(350, 1), "adequacy":t.choice("adequate", "limited", "inadequate"),
                             "reason":t.text(500, 1), "saturation_note":t.text(350, 1), "receipts":t.array(t.text(12,2),8,1)}),
        validate_output=validate_final_problems, prepare_synthesis=prepare_synthesis, synthesize_when=synthesize_when,
        synthesis_schema=synthesis_schema, synthesis_evidence=synthesis_evidence)


def _external_record(identifier, item):
    source, ref = identifier.split(":", 1)
    record = {"pmid": identifier, "source": source, "reference": ref, "title": item["title"],
              "author": "", "journal": "Europe PMC", "date": "", "abstract": [],
              "types": ["Preprint"] if item.get("preprint") else [], "indexing": [], "notices": []}
    record["digest"] = hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()
    return record


def apply(store, project_id, run_id):
    """Human-reviewed candidate import. Never set an inclusion, refetch a query or start a paid job."""
    from .. import journey_history
    from . import runtime
    folder = lifecycle.project_dir(store, project_id)
    run = runtime.load_run(store, project_id, run_id)
    if run["status"] != "done" or run["name"] != "search_strategist":
        raise ValueError("Choose a completed search strategy from this project.")
    receipts = {r["id"]: r for r in run["receipts"]}
    # Earlier completed runs used free-text saturation notes with the same verified yield.
    validate_final(run["output"], receipts, bound_note=run.get("version") not in (None, "1", "2"))
    summary = next(receipts[key]["value"] for key in run["output"]["receipts"] if receipts[key]["tool"] == "search_yield")
    with file_lock(folder / "project.lock", blocking=True):
        project = lifecycle.load(store, project_id)
        if not run.get("review_id") or project.get("review_id") != run["review_id"]:
            raise ValueError("The confirmed search changed. Review a new search strategy.")
        review = store.root / "review-plans" / project["review_id"]
        try:
            with file_lock(lifecycle.evidence_dir(store, project) / "know-worker.lock"), file_lock(review / "pubmed.lock", blocking=True):
                path = review / "approved-searches.json"
                approved = read_json(path) if path.is_file() else {"runs": [], "records": []}
                snapshot_path = review / "pubmed.json"
                snapshot = read_json(snapshot_path) if snapshot_path.is_file() else {}
                existing = {r["pmid"]: r for r in snapshot.get("records", [])}
                saved = {r["pmid"] for r in approved["records"]}
                added = 0
                if run_id not in approved["runs"]:
                    candidates = set(summary["pmids"])
                    approved["records"].extend(existing[i] for i in sorted(candidates & existing.keys() - saved))
                    ids = sorted(candidates - existing.keys() - saved)
                    added = len(ids)
                    for start in range(0, len(ids), 100):
                        batch = ids[start:start + 100]
                        records = pubmed_review.parse_records(pubmed_review._get("efetch.fcgi", id=",".join(batch), retmode="xml"))
                        if set(records) != set(batch):
                            raise ValueError("PubMed did not return every selected citation. Retry the import.")
                        approved["records"].extend(records[i] for i in batch)
                    external = {key: p for v in _variants(receipts) for key, p in _records(v) if ":" in key}
                    for group in summary["other_sources"]:
                        for p in group:
                            key = p["source"] + ":" + p["reference"]
                            if key not in saved:
                                approved["records"].append(existing.get(key) or _external_record(key, external[key]))
                                added += key not in existing
                    approved["runs"].append(run_id)
                    write_json(path, approved)
                # Reconcile even after a retry interrupted between the two file writes.
                if snapshot and any(record["pmid"] not in existing for record in approved["records"]):
                    journey_history.archive(store, project)
                    pubmed_review.merge_approved(review, snapshot)
                    write_json(snapshot_path, snapshot)
                return {"added": added, "review_id": project["review_id"],
                        "status": "applied", "candidate_count": summary["unique"]}
        except BlockingIOError as error:
            raise ValueError("Pause Know before adding candidates to its screening queue.") from error
