"""A bounded cross-database search and the investigator's handoff to Know screening."""

import hashlib
import json
import re
from textwrap import shorten

from .. import lifecycle, pubmed_review
from ..storage import file_lock, read_json, write_json
from . import contracts as t, literature, validation


METHODS = ("confirmed concepts", "synonyms", "MeSH terms", "alternative exposure", "population filter", "focused meaning",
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
MEANING_LIMIT = 120
CONTEXT_LIMIT = 260
QUERY_FIELDS = ("pubmed_query", "europe_pmc_query")


_OPERATORS = {"AND", "OR", "NOT"}


def _parse_operands(text):
    """Split one bracket level into operands and operators, or return None if the brackets or quotes are unbalanced."""
    items, current, i = [], [], 0
    while i < len(text):
        c = text[i]
        if c == '"':
            end = text.find('"', i + 1)
            if end < 0:
                return None
            current.append(text[i:end + 1]); i = end + 1
        elif c == "(":
            depth, j, quoted = 0, i, False
            while j < len(text):
                if text[j] == '"':
                    quoted = not quoted
                elif not quoted and text[j] == "(":
                    depth += 1
                elif not quoted and text[j] == ")":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            if depth:
                return None
            inner = group_boolean(text[i + 1:j])
            if inner is None:
                return None
            current.append("(" + inner + ")"); i = j + 1
        elif c == ")":
            return None
        elif c == "[":
            end = text.find("]", i)
            if end < 0:
                return None
            current.append(text[i:end + 1]); i = end + 1
        elif c.isspace():
            current.append(" "); i += 1
        else:
            j = i
            while j < len(text) and not text[j].isspace() and text[j] not in '()"[':
                j += 1
            word = text[i:j]
            if word in _OPERATORS:
                operand = "".join(current).strip()
                if not operand:
                    return None
                items.extend([operand, word]); current = []
            else:
                current.append(word)
            i = j
    operand = "".join(current).strip()
    if not operand:
        return None
    items.append(operand)
    return [" ".join(item.split()) if item not in _OPERATORS else item for item in items]


def group_boolean(query):
    """Bracket OR groups between AND/NOT so PubMed's left-to-right evaluation matches the intended concept blocks.

    PubMed reads "A OR B AND C OR D" as ((A OR B) AND C) OR D. A query that mixes AND and OR at
    one level without brackets is rewritten to (A OR B) AND (C OR D). Any other query is returned unchanged.
    """
    if not isinstance(query, str) or not any(f" {op} " in f" {query} " for op in ("AND", "OR")):
        return query
    items = _parse_operands(query)
    if items is None:
        return query
    operators = set(items[1::2])
    rebuilt_inner = " ".join(items)
    if not ("OR" in operators and operators & {"AND", "NOT"}):
        return query if rebuilt_inner == " ".join(query.split()) else rebuilt_inner
    chunks, out = [[items[0]]], []
    for op, operand in zip(items[1::2], items[2::2]):
        if op == "OR":
            chunks[-1].append(operand)
        else:
            out.append(op)
            chunks.append([operand])
    parts = [("(" + " OR ".join(chunk) + ")") if len(chunk) > 1 else chunk[0] for chunk in chunks]
    result = parts[0]
    for op, part in zip(out, parts[1:]):
        result += f" {op} {part}"
    return result


def normalize_variant_arguments(args):
    """Keep a bounded list of literal phrases for dedicated queries."""
    if "exposure_meanings" not in args:
        return args
    raw = args["exposure_meanings"]
    if not isinstance(raw, list):
        raw = [raw]
    meanings = {}
    for item in raw:
        if not isinstance(item, str):
            continue
        # Keep operator words inside the quoted phrase and remove characters that can end it.
        phrase = " ".join(re.sub(r'["\\]', " ", item).split())
        phrase = shorten(phrase, MEANING_LIMIT, placeholder="") or phrase[:MEANING_LIMIT]
        if any(char.isalnum() for char in phrase):
            meanings.setdefault(phrase.casefold(), phrase)
        if len(meanings) == 3:
            break
    return {**args, "exposure_meanings": list(meanings.values())}


def _query_pair(queries):
    return tuple(group_boolean(queries[field]).strip().casefold() for field in QUERY_FIELDS)


def _meaning_queries(opening):
    meanings = opening.get("exposure_meanings") or []
    if len(meanings) < 2:
        return {}
    # Without a separate context, preserve the full opening query if the pair fits.
    context = opening.get("meaning_context") or opening
    planned = {}
    for meaning in meanings:
        queries = {field: f'"{meaning}" AND ({context[field]})' for field in QUERY_FIELDS}
        if all(len(query) <= t.QUERY["maxLength"] for query in queries.values()):
            planned[meaning] = queries
    return planned


def follow_up_tools(receipts, fresh):
    """Queue a dedicated search per meaning as soon as the opening search succeeds."""
    opening = next((r for r in receipts.values() if r["tool"] == "search_variant"), None)
    if opening is None or opening not in fresh:
        return []
    value = opening["value"]
    return [{"name": "search_variant", "arguments": {**queries, "method": "focused meaning", "filters": [],
            "step_note": "Search one meaning of the ambiguous wording."}}
            for queries in _meaning_queries(value).values() if _query_pair(queries) != _query_pair(value)]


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
        args = {k: v for k, v in args.items() if k not in {"exposure_meanings", "meaning_context"}}
    # Execute and record the bracketed form, so the receipt shows what the databases actually searched.
    args = {**args, **{field: group_boolean(args[field]) for field in QUERY_FIELDS}}
    query = _query_pair(args)
    if any(query == _query_pair(v) for v in previous):
        raise validation.ReportProblems(["search_variant: this query already ran. Use a distinct query."])
    pubmed = literature.pubmed_search(ctx, {"query": args["pubmed_query"], "filters": args["filters"], "max": 20},
                                      with_totals=True, best_match=True, pmid_limit=PUBMED_CANDIDATES)
    europe = literature.europepmc_search(ctx, {"query": args["europe_pmc_query"], "include_preprints": True}, with_totals=True)
    target = next((meaning for meaning, planned in _meaning_queries(previous[0] if previous else args).items()
                   if _query_pair(planned) == query), None)
    if target is not None:
        args = {**args, "target_meaning": target}
    return {**args, "pubmed": pubmed["papers"], "pmids": pubmed["pmids"],
            "europe_pmc": europe["papers"],
            "pubmed_hits": pubmed["total"], "europe_pmc_hits": europe["total"],
            "pubmed_returned": len(pubmed["pmids"]), "europe_pmc_returned": len(europe["papers"])}


def _capped(query):
    return any(query[src + "_hits"] is None or query[src + "_hits"] > query[src + "_returned"]
               for src in ("pubmed", "europe_pmc"))


def search_yield(ctx, args):
    records = [r for r in (ctx.evidence or {}).values() if r["tool"] == "search_variant"]
    variants = [r["value"] for r in records]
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
    meanings = variants[0].get("exposure_meanings") or []
    completed = {r["value"]["target_meaning"]: r["id"] for r in records if r["value"].get("target_meaning")}
    meaning_searches = [{"meaning": meaning, "receipt": completed.get(meaning)}
                        for meaning in meanings] if len(meanings) > 1 else []
    missing = [row["meaning"] for row in meaning_searches if row["receipt"] is None]
    last = queries[-1]
    saturated = last["unique_returned"] > 0 and last["overlap"] > last["new_records"]
    capped = any(_capped(v) for v in queries)
    gaps = []
    if missing:
        gaps.append({"kind": "unsearched_meanings", "meanings": missing,
                     "guidance": "Retry a missing dedicated search using its planned query pair."})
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
            "meaning_searches": meaning_searches,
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
        if "meaning_searches" in value:
            note += " Dedicated searches still needed for " + ", ".join(value["unsearched_meanings"]) + "."
        else:
            note += " Some meanings of the exposure were not searched separately."
    return note


def synthesis_evidence(receipts):
    latest = _latest_yield(receipts)
    value = latest["value"]
    return {"final_yield_receipt": latest["id"], "queries": value["queries"],
            "variant_count": value.get("variant_count", len(value["queries"])),
            "unique_candidates": value["unique"],
            "capped_retrieval": value["capped_retrieval"], "gaps": value.get("gaps", []),
            "meaning_searches": value.get("meaning_searches", []),
            "saturation_note": _saturation_note(value),
            "study_counts": {r["id"]: r["value"] for r in receipts.values() if r["tool"] == "count_records"}}


def tool_definitions():
    criteria = {"pubmed_query": t.QUERY, "europe_pmc_query": t.QUERY, "filters": t.array(t.choice(*literature.FILTERS), 3),
                "method": t.choice(*METHODS)}
    base = {k: criteria[k] for k in ("pubmed_query", "europe_pmc_query", "method")}
    meaning = t.text(MEANING_LIMIT, 1)
    meanings = t.array(meaning, 3)
    context = t.obj(dict.fromkeys(QUERY_FIELDS, t.text(CONTEXT_LIMIT, 2)))
    inputs = {**criteria, "exposure_meanings": meanings, "meaning_context": context}
    count = {"type": "integer", "minimum": 0, "maximum": MAX_CANDIDATES}
    sources = t.obj({"source": t.text(8, 2), "reference": t.text(40, 1)})
    totals = dict.fromkeys(("pubmed_hits", "europe_pmc_hits"), {"type": ["integer", "null"], "minimum": 0})
    variant_fields = {**inputs, **totals, "target_meaning": meaning, "pubmed_returned": count, "europe_pmc_returned": count,
                     "pubmed": t.array(t.obj({"pmid": t.PMID, "title": t.text(2000), "year": t.text(4), "journal": t.text()})),
                     "pmids": t.array(t.PMID, PUBMED_CANDIDATES),
                     "europe_pmc": t.array(t.obj({"source": t.text(), "reference": t.text(), "pmcid": t.text(12),
                                                  "title": t.text(2000), "preprint": {"type":"boolean"}}), 10)}
    optional_plan = ("exposure_meanings", "meaning_context")
    variant = t.obj(variant_fields, required=[k for k in variant_fields if k not in (*optional_plan, "target_meaning")])
    query_result = t.obj({**base, **totals, "filters": criteria["filters"], **dict.fromkeys(("pubmed_returned", "europe_pmc_returned", "unique_returned", "new_records", "overlap"), count)})
    gap = t.obj({"kind": t.choice("unsearched_meanings", "small_retrieval", "not_saturated", "capped_retrieval"),
                 "guidance": t.text(240), "meanings": meanings}, required=["kind", "guidance"])
    summary = t.obj({"queries": t.array(query_result, 6, 3), "variant_count": {"type": "integer", "minimum": 3, "maximum": 6},
                     "unique": count,
                     "pmids": t.array(t.PMID, MAX_CANDIDATES), "other_sources": t.array(t.array(sources, 10), 6),
                     "saturated": {"type":"boolean"}, "capped_retrieval": {"type":"boolean"},
                     "unsearched_meanings": meanings, "gaps": t.array(gap, 4),
                     "meaning_searches": t.array(t.obj({"meaning": meaning, "receipt": {"type": ["string", "null"]}}), 3),
                     "variants_remaining": {"type": "integer", "minimum": 0, "maximum": 3}})
    return (t._tool("search_variant", "Search one distinct variant in PubMed and Europe PMC including preprints. "
                    "Use method 'confirmed concepts' and no separate PubMed filters for the first variant, and list "
                    "up to three distinct meanings of ambiguous wording as literal phrases in exposure_meanings. "
                    "Use [] for clear wording. For multiple meanings, meaning_context contains the common concepts "
                    "for each database. Hippo pairs these with each meaning and runs the dedicated searches.",
                    inputs, variant, search_variant, t.PUBLIC, 4, optional=optional_plan,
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
    return AgentSpec(name="search_strategist", version="8", model_tier="fast", synthesis_tier="strong", max_parallel=1,
        tools=("get_project", "search_variant", "search_yield","count_records"),
        instructions=("Find relevant literature for the confirmed question. Inspect the project question and Ask fields. "
            "If Ask has blank fields or an outcome that repeats the full question, identify the concepts from the question. "
            + CORE_VARIANT + " Run that first pair of queries before reading titles or planning narrower variants. "
            "Build three to six distinct variants. Call search_variant sequentially. Use database-appropriate syntax "
            "and keep the Europe PMC title and abstract terms usable for preprints. Use the confirmed Ask details "
            "to interpret ambiguous language in exposures, populations, or outcomes. If more than one meaning still "
            "fits, list up to three in exposure_meanings on the first variant (short literal publication phrases, "
            "such as major depression and ST-segment depression for depression). Treat synonyms for one concept as one meaning. Use "
            "an empty list for clear wording. For multiple meanings, supply meaning_context for both databases with "
            "the other confirmed concepts joined by AND, excluding the ambiguous term and its meanings. Hippo will "
            "combine each meaning with that context and execute the dedicated variants immediately. They count "
            "toward the six-variant limit. Send the opening variant alone, then review its results and the dedicated "
            "searches before choosing further variants. "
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
                             "reason":t.text(500, 1), "saturation_note":t.text(650, 1), "receipts":t.array(t.text(12,2),8,1)}),
        validate_output=validate_final_problems, prepare_synthesis=prepare_synthesis, synthesize_when=synthesize_when,
        synthesis_schema=synthesis_schema, synthesis_evidence=synthesis_evidence, follow_up_tools=follow_up_tools)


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
