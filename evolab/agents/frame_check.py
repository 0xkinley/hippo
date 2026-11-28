"""Bounded appraisal of a pinned Frame opportunity before a study is designed."""
from dataclasses import replace
import re

from .. import data_policy, feasibility, frame, frame_equity, lifecycle, openai_review, search_concepts, study_types
from . import design_review, ethics, novelty, runtime, validation
from .contracts import PUBLIC, USER, _tool, array, choice, obj, text


INPUT = "frame_opportunity"
EVIDENCE = "frame_saved_evidence"
SEARCHES = ("pubmed_search", "trials_search")
ASSESSMENTS = ("interesting", "relevant", "equity")
RATINGS = ("strong", "ok", "weak", "unknown")
HIPPO = "hippo · rules and saved evidence"
VERDICTS = {"confirmed gap": "strong", "partly answered": "ok", "already answered": "weak", "could not check": "unknown"}
REFS = array(text(24, 2), 12, 1)
GROUND = {"reason": text(350, 1), "receipts": REFS, "quote": text(400)}
ISSUES = ("evidence", "confounding", "measurement", "sampling", "feasibility", "ethics", "equity", "applicability")
DESIGN_LABELS = {"clinical study", "clinical trial", "controlled clinical trial", "randomized controlled trial",
                 "observational study", "comparative study", "multicenter study", "evaluation study",
                 "validation study", "systematic review", "meta-analysis", "review", "case reports"}
ACTUAL_RESULT = re.compile(r"\b(?:found|observed|showed|increased|decreased|improved|reduced|declined|"
                           r"higher|lower|did not differ|no (?:significant )?difference|was associated|were associated|"
                           r"did not (?:cause|result in|show) (?:a |an )?(?:statistically )?(?:significant )?"
                           r"(?:increase|reduction|decrease|difference|change))\b", re.I)
PROSPECTIVE = re.compile(r"\b(?:will|would|hypothesi\w+|planned|proposed|if successful|expected to)\b", re.I)
RESULT_SECTION = re.compile(r"^(?:results|findings)(?:\s*(?:/|:|$))", re.I)
EQUITY_QUESTION = "Would outcomes, burden or access differ across the groups mentioned here?"


def _route(identifier, label):
    return {"id": identifier, "label": label}


def _opportunity(project, item, lens):
    clinical = project["study_type"] == study_types.CLINICAL
    settings = feasibility.quick(project["study_type"], item["fields"])
    needs = ("Eligible records, verified data access and a consistent outcome definition." if clinical else
             "An appropriate experimental model, outcome measurements and confirmed facilities.")
    routes = [_route("user_data", "Reanalyse data you already have")]
    if lens == "public_health":
        routes = [_route("public_data", "Compare populations using a public dataset"),
                  _route("user_data", "Study a cohort or evaluate a programme using existing data"),
                  _route("survey_registry", "Use survey, surveillance or registry records")]
        needs = "Data that cover the intended population, setting and period, with relevant outcomes and authorised access."
        settings["questions"] = ["Who is included and who may be missing from the records?",
                                 "Which variables capture the exposure or policy, the outcome and the groups of interest?",
                                 "What population does each rate describe?",
                                 "Which public health decision could this study inform?"]
    elif clinical:
        routes.append(_route("chart_review", "Review existing patient records"))
    else:
        routes.append(_route("animal_experiment", "Plan an animal experiment"))
    return {"title": item["title"], "lens": lens, "routes": routes, "needs": needs,
            "equity_factors": [name for name, _ in frame_equity.FACTORS] if lens == "public_health" else [],
            "scope": {key: item["fields"].get(key, "") if lens == "public_health" else ""
                      for key in frame.POPULATION_FIELDS},
            "questions": settings["questions"], "ethics": ethics.opportunity(project["study_type"], public_health=lens == "public_health")}


def _inputs(ctx, _):
    context = runtime.load_run(ctx.store, ctx.project["id"], ctx.run_id)["context"]
    return _opportunity(ctx.project, context["opportunity"], context["lens"])


def _publication(source, title, quote, location, design=""):
    return {"source": source, "title": title, "quote": quote, "location": location, "study_design": design}


def _local_evidence(context):
    item = context["opportunity"]
    relevant = {str(receipt["id"]).removeprefix("PMID ") for receipt in item.get("receipts", [])}
    rows = {str(row["pmid"]): row for row in context.get("rows", []) if str(row["pmid"]) in relevant}
    publications = []
    for receipt in item.get("receipts", []):
        pmid = str(receipt["id"]).removeprefix("PMID ")
        row = rows.get(pmid)
        # The shortlist may hold citations without an actual source excerpt. A title or a generated
        # explanation does not establish a reported finding.
        quote = receipt.get("quote", "")
        excerpts = [finding.get("quote", "") for finding in row.get("findings", [])] if row else []
        if quote and quote in excerpts:
            kinds = list(dict.fromkeys(label for label in row.get("publication_types", []) if label.casefold() in DESIGN_LABELS))
            publications.append(_publication("PMID " + pmid, row["title"], quote, "Abstract", ", ".join(kinds)))
    # A researcher-entered locator is not public article text. Expose the verified citation;
    # the specialist can use the literature tools to retrieve the actual passage.
    located = [_publication("PMID " + row["pmid"], "", "", "Saved full-text reference")
               for row in context.get("full_text", []) if row.get("locator")]
    return {"papers": publications[:10], "full_text_locations": located[:10]}


def _evidence(ctx, _):
    from .. import frame

    target = runtime.load_run(ctx.store, ctx.project["id"], ctx.run_id)["launch"]["frame_target"]
    project = lifecycle.load(ctx.store, ctx.project["id"])
    current = frame.context(ctx.store, project, target["ref"])
    if current["inputs_fingerprint"] != target["inputs_fingerprint"]:
        raise ValueError("The evidence changed while this opportunity was being checked.")
    return _local_evidence(current)


def tool_definitions():
    publication = obj({"source": text(24), "title": text(2000), "quote": text(1800), "location": text(300),
                       "study_design": text(250)})
    items = obj({"field": text(80), "status": text(80), "detail": text(350),
                 "source_text": text(500), "clarification": text(24)})
    return (
        _tool(INPUT, "Read the pinned opportunity, possible routes and local planning questions.", {},
              obj({"title": text(500), "lens": choice("clinical_lab", "public_health"),
                   "routes": array(obj({"id": text(24), "label": text(120)}), 5), "needs": text(500),
                   "questions": array(text(350), 60), "ethics": array(items, 12),
                   "scope": obj({key: text(300) for key in frame.POPULATION_FIELDS}),
                   "equity_factors": array(text(100), len(frame_equity.FACTORS))}), _inputs, USER, .1),
        _tool(EVIDENCE, "Read relevant verified abstract quotes and saved full-text locations from Know.", {},
              obj({"papers": array(publication, 10), "full_text_locations": array(publication, 10)}), _evidence, PUBLIC, .1),
    )


def _call(name, note, **arguments):
    return {"name": name, "arguments": {**arguments, "step_note": note}}


def _target(design, scope=()):
    fields = design["fields"]
    if not fields["exposure"] or not fields["outcome"]:
        query = search_concepts.pubmed_query((design["question"],), group_each=True, question=True)
    else:
        terms = [fields[key] for key in ("exposure", "outcome", "comparator", "population", "species", "timing")]
        query = search_concepts.pubmed_query([*terms, *scope], group_each=True)
    # Preserve complete phrases. The tool will treat overlong text as missing rather than truncating a concept.
    return query if 2 <= len(query) <= 400 else ""


def _first(receipts, tool):
    return next((item for item in receipts.values() if item["tool"] == tool), None)


def _wider(design):
    fields = design["fields"]
    return search_concepts.pubmed_query((fields[key] for key in ("exposure", "outcome", "population", "species")), group_each=True)


def _checked_searches(receipts, query):
    return {r["tool"]: r for r in receipts.values() if query and r["tool"] in SEARCHES and
            r["arguments"].get("query") == query and not r["arguments"].get("filters")}


def _search_receipts(receipts):
    design = _first(receipts, "novelty_design")
    query = _target(design["value"], _scope(receipts)) if design else ""
    return query, _checked_searches(receipts, query)


def _scope(receipts):
    planning = _first(receipts, INPUT)
    scope = (planning or {}).get("value", {}).get("scope", {})
    return tuple(value for value in scope.values() if value)


def _prepare_challenge(receipts):
    return [_call(tool, note) for tool, note in ((INPUT, "Read the candidate's planning questions."),
             (EVIDENCE, "Read supporting publications and full-text locations.")) if not _first(receipts, tool)]


def _prepare_check(receipts):
    missing = _prepare_challenge(receipts)
    if not _first(receipts, "novelty_design"):
        missing.append(_call("novelty_design", "Read the pinned comparison."))
    if missing:
        return missing
    query, checks = _search_receipts(receipts)
    if not query:
        return []
    if "pubmed_search" not in checks:
        missing.append(_call("pubmed_search", "Search PubMed for the specific comparison.", query=query, filters=[], max=3))
    if "trials_search" not in checks:
        missing.append(_call("trials_search", "Look for planned or completed registered studies.", query=query))
    if missing:
        return missing
    wider = _wider(_first(receipts, "novelty_design")["value"])
    broad = _checked_searches(receipts, wider).get("pubmed_search")
    if 2 <= len(wider) <= 400 and wider != query and not broad:
        return [_call("pubmed_search", "Widen the PubMed search to the exposure, outcome and population.",
                      query=wider, filters=[], max=3)]
    ranked = checks["pubmed_search"]["value"]["papers"] or (broad or {}).get("value", {}).get("papers", ())
    if not ranked:
        return []
    pmid = ranked[0]["pmid"]
    if not any(r["tool"] == "read_abstract" and r["arguments"].get("pmid") == pmid for r in receipts.values()):
        return [_call("read_abstract", "Open the leading PubMed result to check its study details.", pmid=pmid)]
    if _verdict(receipts)[0] in ("already answered", "partly answered"):
        return _read_results(receipts)
    methods = next((r for r in receipts.values() if r["tool"] == "read_full_text"
                    and r["arguments"].get("pmid_or_pmcid") == pmid
                    and (r["arguments"].get("section") or "").casefold() == "methods"), None)
    if not methods:
        return [_call("read_full_text", "Read the leading publication's open Methods if available.",
                      pmid_or_pmcid=pmid, section="Methods")]
    index = next((r for r in receipts.values() if r["tool"] == novelty.INDEX_METHODS
                  and methods["id"] in r["arguments"]["methods"]), None)
    if index is None:
        return [_call(novelty.INDEX_METHODS, "Index exact Methods terms and source locations.",
                      design=_first(receipts, "novelty_design")["id"], methods=[methods["id"]])]
    compared = any(r["tool"] == novelty.SELECT_FIELDS and r["arguments"]["index"] == index["id"]
                   for r in receipts.values())
    if not compared and index["value"]["automatic"]:
        return [_call(novelty.SELECT_FIELDS, "Compare uniquely supported Methods fields.",
                      index=index["id"], selections=[])]
    return []


def _read_results(receipts):
    verdict, reason, references, _ = _verdict(receipts)
    if verdict != "partly answered" or not reason.startswith("Published Methods describe"):
        return []
    match = receipts[references[0]]["value"]
    identifier = match["citation"].removeprefix("PMID ")
    if any(r["tool"] == "read_full_text" and r["arguments"].get("pmid_or_pmcid") == identifier
           and (r["arguments"].get("section") or "").casefold() in ("", "results") for r in receipts.values()):
        return []
    return [_call("read_full_text", "Check whether the matched publication reports the outcome.",
                  pmid_or_pmcid=identifier, section=None)]


def _collecting_done(receipts, remaining_steps):
    verdict, _, _, _ = _verdict(receipts)
    design = _first(receipts, "novelty_design")
    fields = (design or {}).get("value", {}).get("fields", {})
    if design and not all(fields.get(key) for key in ("exposure", "comparator", "outcome")):
        return True
    return verdict in ("confirmed gap", "already answered") or (
        verdict == "partly answered" and not _read_results(receipts)) or remaining_steps <= 2


def _sources(receipt):
    tool, value = receipt["tool"], receipt["value"]
    if tool == EVIDENCE:
        return [*value["papers"], *value["full_text_locations"]]
    if tool == "read_abstract":
        return [_publication("PMID " + value["pmid"], value["title"], value["text"], value["location"])]
    if tool == "read_full_text":
        return [_publication(value["source"], "", quote, location) for item in value["sections"]
                for quote, location in ((item["text"], item["location"]), *((cell["text"], cell["location"]) for cell in item["cells"]))]
    if tool in novelty.COMPARISONS:
        return [_publication(value["citation"], value["title"], item["quote"], item["location"])
                for item in value["fields"] if item["quote"]]
    if tool == "trials_search":
        return [_publication(item["nct_id"], item["title"], item["title"], "Registry title") for item in value["trials"]]
    return []


def _validate_grounded(item, receipts, *, public):
    cited = [receipts[key] for key in item["receipts"] if key in receipts]
    quote = item["quote"].strip()
    snippets = [source["quote"] for receipt in cited for source in _sources(receipt)]
    if quote:
        if len(quote) < 12 or not any(quote in snippet for snippet in snippets):
            return ["Copy a verbatim excerpt from one of this finding's receipts."]
    elif public or not any(r["tool"] == INPUT for r in cited):
        return ["Use a verbatim public excerpt, or cite the local planning receipt for a question or unknown rating."]
    if not item["reason"].strip():
        return ["Supply a reason for every proposed finding or rating."]
    try:
        validation.check_numbers(item["reason"], cited)
        validation.check_numbers(quote, cited, require_computed_counts=False)
    except validation.ReportProblems as error:
        return error.problems
    if re.search(r"\d", item["reason"]):
        return ["Use a qualitative reason. Leave numerical details in the verbatim source excerpt."]
    return []


def _equity_factors(item, receipts):
    quote = item["quote"].strip()
    if len(quote) < 12:
        return []
    publications = {EVIDENCE, "read_abstract", "read_full_text", *novelty.COMPARISONS}
    found = any(quote in source["quote"] for key in item["receipts"] if key in receipts
                and receipts[key]["tool"] in publications for source in _sources(receipts[key]))
    return frame_equity.mentioned(quote) if found else []


_LOCAL_QUESTIONS = {
    "interesting": "Would the outcome change a research or practice decision?",
    "relevant": "Which decision or group would this comparison help?",
    "equity": "What evidence would show differences in outcomes, burden or access?",
}


def _appraisal_criteria(planning):
    return ASSESSMENTS if planning["value"]["lens"] == "public_health" else ASSESSMENTS[:2]


def _usable_appraisal(item, receipts):
    return (all(ref in receipts for ref in item["receipts"])
            and not _validate_grounded(item, receipts, public=item["rating"] != "unknown")
            and (item["quote"] or item["reason"].endswith("?")))


def _canonical_appraisal(output, receipts):
    planning = _first(receipts, INPUT)
    if not planning:
        return output
    assessed = {}
    for item in output["appraisal"]:
        key = item["criterion"]
        if key == "equity" and _equity_factors(item, receipts):
            item.update(rating="weak", reason=EQUITY_QUESTION)
        if _usable_appraisal(item, receipts) and (key != "equity" or item["quote"] and _equity_factors(item, receipts)):
            assessed.setdefault(key, item)
    output["appraisal"] = [
        assessed.get(key, {"criterion": key, "rating": "unknown", "reason": _LOCAL_QUESTIONS[key],
                           "quote": "", "receipts": [planning["id"]]}) for key in _appraisal_criteria(planning)]
    output["why_untested"] = [item for item in output.get("why_untested", [])
                             if item["quote"] and item["reason"].endswith("?")
                             and _usable_appraisal({**item, "rating": "ok"}, receipts)]
    output["receipts"] = list(dict.fromkeys([planning["id"], *(key for key in output.get("receipts", []) if key in receipts)]))[:12]
    return output


def _check_appraisal(output, receipts):
    errors = []
    lens = _first(receipts, INPUT)
    if not lens:
        return ["Read the pinned opportunity before proposing ratings."]
    expected = set(_appraisal_criteria(lens))
    criteria = [entry["criterion"] for entry in output["appraisal"]]
    if len(criteria) != len(expected) or set(criteria) != expected:
        errors.append("Propose each criterion for this study perspective once.")
    for entry in output["appraisal"]:
        errors.extend(_validate_grounded(entry, receipts, public=entry["rating"] != "unknown"))
        if entry["criterion"] == "equity":
            if entry["rating"] != "unknown" and not _equity_factors(entry, receipts):
                errors.append("To rate equity, quote a publication excerpt that explicitly names a PROGRESS-Plus factor.")
            if not entry["reason"].strip().endswith("?"):
                errors.append("Phrase the equity implication as a question to check with the researcher.")
    for entry in output["why_untested"]:
        errors.extend(_validate_grounded(entry, receipts, public=True))
        if not entry["reason"].strip().endswith("?"):
            errors.append("Frame possible reasons for limited research as questions for the researcher to verify.")
    return errors


def _check_challenge(output, receipts):
    issues = output["issues"]
    errors = []
    if len({item["kind"] for item in issues}) != len(issues):
        errors.append("Choose distinct issues for this opportunity.")
    for item in issues:
        errors.extend(_validate_grounded(item, receipts, public=False))
        if not item["reason"].strip().endswith("?"):
            errors.append("Write each possible risk as a question to investigate.")
    for item in issues:
        if item["severity"] == "high" and not item["quote"].strip():
            errors.append("A high priority issue needs a public quote.")
    return errors


CHECK = replace(novelty.make_spec(), name="frame_gap_checker", version="3", max_steps=8, max_tool_calls=17,
    max_usd=.18, timeout_s=100, synthesis_schema=None, prepare_synthesis=_prepare_check, prepare_on_start=True,
    synthesize_when=_collecting_done, canonical_output=_canonical_appraisal,
    tools=(INPUT, EVIDENCE, "novelty_design", *SEARCHES, "read_abstract", "read_full_text", *sorted(novelty.COMPARISONS),
           novelty.INDEX_METHODS), validate_output=_check_appraisal,
    output_schema=obj({"appraisal": array(obj({**GROUND, "criterion": choice(*ASSESSMENTS), "rating": choice(*RATINGS)}), 3, 2),
                       "why_untested": array(obj(GROUND), 3), "receipts": REFS}),
    instructions=("Use the pinned opportunity, evidence and searches already provided. Do not repeat successful tool calls. "
                  "Use results from the exact and wider search. For nearby studies, supplement the provided Methods comparison "
                  "with missing values only when the article identifies them, and check Results if necessary. "
                  "with their verbatim field values and source locations. Missing information and registry entries alone do not "
                  "prove a study answered the question. Code sets the gap verdict and the feasibility, novelty, ethics and certainty ratings. "
                  "Propose only Interesting and Relevant, and Equity for the public health lens. For Equity, use "
                  "the PROGRESS-Plus factors from the planning tool. Use unknown unless a cited publication passage names a "
                  "factor. Use weak for a factor mention and state a question to verify. Code displays this as limited "
                  "evidence for checking burden, outcomes or access. "
                  "Use the local planning receipt, rating unknown and an empty quote when evidence is missing. Never put a search "
                  "status or a planning question in the quote field. For supported ratings, copy a public excerpt verbatim. For "
                  "suggested explanations about why this has not been studied, ask a question based on a "
                  "public excerpt that the researcher can verify. Use an empty list if there is no credible explanation. Never claim "
                  "a systematic review, approval, or that no study has ever been done. Never guess local resources or numbers."))

CHALLENGE = replace(design_review.ADVOCATE, name="frame_devils_advocate", version="1", max_steps=6, max_tool_calls=6,
    max_usd=.12, timeout_s=75, synthesis_tier="strong", prepare_synthesis=_prepare_challenge,
    tools=(INPUT, EVIDENCE), validate_output=_check_challenge,
    output_schema=obj({"issues": array(obj({**GROUND, "kind": choice(*ISSUES),
                                             "severity": choice("high", "moderate", "low")}), 5, 3), "receipts": REFS}),
    instructions=("Assume pursuing this opportunity did not answer the research question. Read the saved inputs and evidence, then "
                  "prioritize distinct checks for why the study could have failed. Consider confounding, outcome timing, selection, "
                  "limits on transfer to other populations and feasibility. Propose questions, not conclusions. Cite each question's "
                  "verbatim public excerpt. When a local planning item is missing, cite that receipt and leave the quote empty. "
                  "Only a specific public excerpt can support a high priority. Never sum ratings, compute a number, or approve a study."))


def _receipt(receipt):
    projection = {"id": receipt["id"], "tool": receipt["tool"], "sources": _sources(receipt)}
    value = receipt["value"]
    if receipt["tool"] == INPUT:
        projection["detail"] = receipt["value"]["needs"]
    elif receipt["tool"] in SEARCHES:
        projection["detail"] = receipt["arguments"]["query"]
        if receipt["tool"] == "pubmed_search":
            projection["sources"] = [_publication("PMID " + row["pmid"], row["title"], "", "PubMed search") for row in value["papers"]]
    return projection


def _confirmed_outcome(receipts, comparison):
    """Require a result in the same publication whose Methods matched the opportunity."""
    value = comparison["value"]
    identifier = value["citation"].removeprefix("PMID ")
    outcome = next((item["planned"] for item in value["fields"] if item["field"] == "outcome"), "")
    if not outcome or not re.fullmatch(r"(?:PMC)?[1-9][0-9]{0,8}", identifier):
        return None
    spellings = dict.fromkeys((novelty._normal(outcome), novelty._canonical("outcome", outcome)))
    finding = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, spellings)) + r")(?!\w)")
    for receipt in receipts.values():
        tool, data = receipt["tool"], receipt["value"]
        if tool == "read_abstract" and data["pmid"] == identifier:
            sections = [("Abstract / Results", part) for part in data.get("results", [])]
        elif tool == "read_full_text" and identifier in (data["source"], receipt["arguments"].get("pmid_or_pmcid")):
            sections = [(part["location"], part["text"]) for part in data["sections"] if RESULT_SECTION.match(part["location"])]
        else:
            continue
        for location, part in sections:
            for quote in re.split(r"(?<=[.!?])\s+", part):
                if (finding.search(novelty._normal(quote)) and ACTUAL_RESULT.search(quote) and not PROSPECTIVE.search(quote)
                        and len(quote) <= 600):
                    return receipt["id"], _publication(value["citation"], value["title"], quote, location)
    return None


def _confirmed_scope(receipts, comparison, scope):
    if not scope:
        return True
    citation = comparison["value"]["citation"]
    sources = [_sources(comparison)]
    sources.extend(_sources(receipt) for receipt in receipts.values() if receipt["tool"] == "read_full_text")
    heading = re.compile(r"(?:materials? and |patients and |subjects and |research design and )?methods?|methodology", re.I)
    methods = [source["quote"] for group in sources for source in group if source["source"] == citation
               and heading.fullmatch(source["location"].split(" / ", 1)[0].strip().rstrip(":"))]
    affirmative = re.compile(r"\b(?:included|recruited|enrolled|conducted|sampled|collected|compared|analysed|analyzed|covered|obtained|estimated)\b")
    excluded = re.compile(r"\b(?:no|not|never|excluded|excluding|except|ineligible|without)\b")
    covered = [text for part in methods for sentence in re.split(r"(?<=[.!?])\s+", part)
               if affirmative.search(text := novelty._normal(sentence)) and not excluded.search(text)]
    return all(any(re.search(r"(?<!\w)" + re.escape(novelty._normal(term)) + r"(?!\w)", part) for part in covered)
               for term in scope)


def _verdict(receipts):
    query, searches = _search_receipts(receipts)
    design = _first(receipts, "novelty_design")
    refs = [r["id"] for r in searches.values()]
    if design:
        refs.append(design["id"])
        wider = _wider(design["value"])
        broad = _checked_searches(receipts, wider).get("pubmed_search") if wider != query else None
        if broad:
            refs.append(broad["id"])
    else:
        broad = None
    comparisons = [r for r in receipts.values() if r["tool"] in novelty.COMPARISONS]
    exact = []
    structure = None
    defined = False
    saved = _first(receipts, EVIDENCE)
    located = saved and saved["value"]["full_text_locations"]
    scope = _scope(receipts)
    if design:
        fields = design["value"]["fields"]
        population = "species" if fields["species"] else "population"
        core = {population, "exposure", "comparator", "outcome"}
        defined = all(fields[key] for key in core)
        if defined:
            required = {key for key in fields if fields[key] and key != "n"}
            for match in comparisons:
                mapped = {item["field"]: item["match"] for item in match["value"]["fields"]}
                aligned = {key for key in required if mapped.get(key) == "match"}
                if required <= aligned and _confirmed_scope(receipts, match, scope):
                    exact.append(match)
                elif {"outcome", "exposure"} <= aligned:
                    structure = match
    if exact:
        for match in exact:
            if support := _confirmed_outcome(receipts, match):
                return ("already answered", "The same publication describes the comparison and reports this outcome in its Results.",
                        [match["id"], support[0], *refs], support)
        return ("partly answered", "Published Methods describe the same comparison. Check the Results for the reported outcome.",
                [exact[0]["id"], *refs], None)
    if structure:
        return ("partly answered", "A related publication reports the same exposure and outcome, with differences or details still to check.",
                [structure["id"], *refs], None)
    if (defined and set(searches) == set(SEARCHES) and broad and not located and
            searches["pubmed_search"]["value"].get("total") == 0 and broad["value"].get("total") == 0 and
            searches["trials_search"]["value"].get("empty_page") is True):
        return ("confirmed gap", "The exact and wider PubMed searches and the registry search returned no records for these terms. Further searches can still find relevant work.",
                refs, None)
    if located:
        return ("could not check", "The saved review points to a full-text location for this comparison. Check the paper before drawing a conclusion.",
                [saved["id"], *refs], None)
    return ("could not check", "The available searches or source details do not settle this comparison.", refs or ["planning"], None)


def _rating(value, reason, receipts, by=HIPPO):
    return {"rating": value, "reason": reason, "receipts": receipts, "by": by}


def _planning_report(project, context, records):
    local = _opportunity(project, context["opportunity"], context["lens"])
    planning = (_first(records, INPUT) or {"id": "planning"})["id"]
    evidence = (_first(records, EVIDENCE) or {"id": "saved-evidence", "value": _local_evidence(context)})
    papers = evidence["value"]["papers"]
    designs = sorted({p["study_design"] for p in papers if p["study_design"]})
    count = len({p["source"] for p in papers})
    certainty = (f"This check shows excerpts from {count} related publication{'s' if count != 1 else ''}" +
                 (" with these PubMed study types: " + ", ".join(designs) if designs else " with study design details to check") +
                 ". These citations do not by themselves establish the strength of evidence for the exact comparison." if count else
                 "There are no verified related findings in the saved evidence for this opportunity.")
    verdict, reason, refs, confirmed = _verdict(records)
    rating = {"feasible": _rating("unknown", "A resource estimate needs a study plan and confirmed local inputs.", [planning]),
              "ethical": _rating("unknown", "The ethics checklist needs a study-specific plan and local review.", [planning]),
              "novel": _rating(VERDICTS[verdict], reason, refs),
              "certainty": _rating("unknown", certainty, [evidence["id"]])}
    for criterion in ASSESSMENTS if context["lens"] == "public_health" else ASSESSMENTS[:2]:
        rating[criterion] = _rating("unknown", "A source-supported assessment is still needed.", [planning])
    if context["lens"] == "public_health":
        rating["equity"]["reason"] = "Evidence of differences in outcomes, burden or access across groups is still needed."
        rating["equity"]["factors"] = []
    return {"verdict": verdict, "verdict_reason": reason, "verdict_receipts": refs, "ratings": rating,
            "feasibility": {"needs": local["needs"], "questions": local["questions"], "ethics_questions": local["ethics"],
                            "cost_band": "Needs local prices and workload", "time_band": "Needs a study schedule", "receipts": [planning]},
            "routes": local["routes"], "why_untested": [], "confirmed_outcome": confirmed}


def _draft(run, project, context, action):
    records = {item["id"]: item for item in run["receipts"]}
    by = openai_review.by(run["model"]) if run.get("model") else HIPPO
    report = {"status": run["status"], "run_id": run["id"], "by": by, "reason": run["reason"],
              "inputs_fingerprint": context["inputs_fingerprint"], "receipts": [_receipt(r) for r in records.values()]}
    if not _first(records, INPUT):
        report["receipts"].append({"id": "planning", "tool": INPUT, "detail": "Read the saved opportunity and local planning requirements."})
    if not _first(records, EVIDENCE):
        fallback = _local_evidence(context)
        report["receipts"].append({"id": "saved-evidence", "tool": EVIDENCE,
                                   "sources": [*fallback["papers"], *fallback["full_text_locations"]]})
    output = run.get("output") or {}
    if action == "challenge":
        report["issues"] = output.get("issues", [])
    else:
        report.update(_planning_report(project, context, records))
        if support := report.pop("confirmed_outcome"):
            next(entry for entry in report["receipts"] if entry["id"] == support[0])["sources"].insert(0, support[1])
        for item in output.get("appraisal", []):
            if item["criterion"] == "equity":
                factors = _equity_factors(item, records)
                if factors:
                    report["ratings"]["equity"] = {
                        **_rating("weak", EQUITY_QUESTION, item["receipts"]),
                        "quote": item["quote"], "factors": factors, "excerpt_by": by}
            else:
                author = HIPPO if not item["quote"] and item["reason"] == _LOCAL_QUESTIONS[item["criterion"]] else by
                report["ratings"][item["criterion"]] = {**_rating(item["rating"], item["reason"], item["receipts"], author),
                                                           "quote": item["quote"]}
        if report["verdict"] == "confirmed gap":
            report["why_untested"] = output.get("why_untested", [])
    return report


def run(store, project, context, action, *, user, transport=None, run_id=None, launch=None):
    spec, goal = {"check": (CHECK, "Check this opportunity against published and registered studies."),
                  "challenge": (CHALLENGE, "Challenge this opportunity before any study design is chosen.")}[action]
    item = context["opportunity"]
    payload = {"opportunity": {key: item[key] for key in ("title", "fields")}, "lens": context["lens"]}
    if run_id is None:
        target = {"ref": item["ref"], "inputs_fingerprint": context["inputs_fingerprint"]}
        try:
            record = runtime.initialise_run(spec, goal, payload, store=store, project=project["id"], user=user,
                                            launch={**(launch or {}), "frame_target": target})
        except data_policy.PolicyViolation:
            return _draft({"id": None, "status": "failed", "reason": "Hippo protected part of this opportunity. Review the local planning questions.",
                           "receipts": []}, project, context, action)
        run_id = record["id"]
    record = runtime.run_agent(spec, goal, payload, store=store, project=project["id"], user=user,
                               transport=transport, run_id=run_id)
    return _draft(record, project, context, action)
