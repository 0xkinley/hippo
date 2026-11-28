"""Source-linked assessments of included animal and observational studies."""
import re
from xml.etree.ElementTree import ParseError

from .. import ai_gateway, evidence, know_job, lifecycle
from ..storage import read_json
from . import contracts as t, literature, runtime, validation

SYRCLE = ("Sequence generation", "Baseline balance", "Allocation concealment", "Random housing",
          "Caregiver blinding", "Random outcome assessment", "Outcome assessor blinding",
          "Incomplete outcome data", "Selective reporting", "Other bias")
NOS = ("Selection", "Comparability", "Outcome or exposure ascertainment")
NOS_NAME = "Newcastle–Ottawa"
UNCLASSIFIED = "Read Methods to classify"
INAPPLICABLE = "Outside these frameworks"
UNASSESSED = "No source-linked bias judgements were recorded."
REVIEWED = "Review the source-linked bias judgements."
SOURCE_TOOL = "read_appraisal_source"
SAVED_SCOPE = "Abstract and saved extraction"
NOT_ASSESSABLE = "not assessable"
FULL_TEXT = "Full text"
NO_EVIDENCE = "No evidence. Leave this paper unassessed. Do not assess it again."
NO_DESIGN = "No source text establishes an eligible study design. Leave this paper unassessed."
QUOTE_LIMIT = 350
RATING_TABLE = {
    FULL_TEXT: {"low": "required", "high": "required", "unclear": "optional"},
    SAVED_SCOPE: {"low": "required", "high": "required", NOT_ASSESSABLE: "empty"},
}
OBSERVATIONAL = re.compile(r"\b(cohort|case.control|observational)\b", re.I)
HUMAN = re.compile(r"\b(patients?|participants?|people|adults?|children|women|men)\b", re.I)
ANIMAL = re.compile(r"\b(mice|rats?|animals?|rabbits?|zebrafish|pigs?)\b", re.I)
EXPERIMENT = re.compile(r"\b(assigned|allocated|randomi[sz]ed|treated|experimental groups?)\b", re.I)


def _framework(row):
    design, population = row.get("design", ""), row.get("population", "")
    if design == "animal study" and population in ("animal", "both", "unclear", ""):
        return "SYRCLE"
    if design == "observational study" and population == "human":
        return NOS_NAME
    if design in ("", "other") or (design == "observational study" and population in ("", "unclear")):
        return UNCLASSIFIED
    return INAPPLICABLE


def included(ctx, args):
    papers = know_job.included_sources(ctx.store, ctx.project)
    start = args["offset"]
    return {"papers": [{"pmid": row["pmid"], "title": row["title"], "framework": _framework(row)}
                       for row in papers[start:start + 12] if row["pmid"].isascii() and row["pmid"].isdigit()],
            "more": len(papers) > start + 12}


def _paper(ctx, pmid):
    return next((row for row in know_job.included_sources(ctx.store, ctx.project) if row["pmid"] == pmid), None)


def _saved_source(ctx, paper):
    snapshot = ctx.store.root / "review-plans" / ctx.project["review_id"] / "pubmed.json"
    revision = (paper["pmid"], paper["digest"])
    record = next((row for row in read_json(snapshot)["records"]
                   if (row["pmid"], row["digest"]) == revision), {})
    abstract = " ".join(record.get("abstract") or [])
    sections = [{"location": "Abstract", "text": abstract[:16000], "cells": []}] if abstract else []
    saved = next((row for row in evidence.load_rows(lifecycle.evidence_dir(ctx.store, ctx.project))
                  if (row["pmid"], row.get("digest")) == revision and evidence.usable(row)), {})
    quotes = dict.fromkeys(finding["quote"] for finding in saved.get("findings", []))
    # Preserve public, verbatim passages. A saved interpretation or note is not source text.
    quotes = [quote for quote in quotes if quote and (quote in abstract or quote in record.get("title", ""))][:12]
    if quotes:
        sections.append({"location": "Saved extraction", "text": "",
                         "cells": [{"location": "Saved extraction", "text": quote} for quote in quotes]})
    return sections


def read_source(ctx, args):
    from .tools import REGISTRY

    pmid = args["pmid"]
    paper = _paper(ctx, pmid)
    if paper is None:
        raise validation.ReportProblems(["pmid: choose a currently included paper from appraisal_sources."])
    try:
        result = literature.read_full_text(ctx, {"pmid_or_pmcid": pmid, "section": "Methods"})
        validation.validate(result, REGISTRY["read_full_text"].output_schema)
        ai_gateway.check_agent_data([{"class": "public", "data": result}])
        if any(section["text"] or section["cells"] for section in result["sections"]):
            return _source_result(paper, FULL_TEXT, result["sections"])
    except (ValueError, TypeError, KeyError, OSError, ParseError):
        # The full text did not provide releasable, checked Methods. The snapshot still belongs
        # to the active review and can be considered independently.
        pass
    return _source_result(paper, SAVED_SCOPE, _saved_source(ctx, paper))


def _paper_source(receipt, pmid):
    arguments = receipt.get("arguments", {})
    if (receipt.get("tool") == SOURCE_TOOL and arguments.get("pmid") == pmid
            and receipt["value"]["pmid"] == pmid):
        return receipt["value"]
    if receipt.get("tool") == "read_full_text" and arguments.get("pmid_or_pmcid") == pmid:
        return {**receipt["value"], "basis": FULL_TEXT, "pmid": pmid}


def _source_receipt(ctx, receipt_id, pmid):
    source = _paper_source((ctx.evidence or {}).get(receipt_id, {}), pmid)
    if source is not None:
        return source
    raise ValueError("Cite the source receipt for this included paper by PMID.")


def _passages(source):
    for section in source["sections"]:
        yield section["location"], section["text"]
        for cell in section["cells"]:
            yield cell["location"], cell["text"]


_QUOTE_CHARS = {"'": "['‘’]", "‘": "['‘’]", "’": "['‘’]",
                '"': '["“”]', "“": '["“”]', "”": '["“”]'}


def _verbatim_pattern(quote):
    """Match a quote in its source despite differences in spacing or typographic quote marks."""
    parts = []
    for word in quote.split():
        parts.append("".join(_QUOTE_CHARS.get(c, re.escape(c)) for c in word))
    return re.compile(r"\s+".join(parts))


def _quoted(source, item):
    quote = item["quote"]
    if not quote.strip() or not any(c.isalnum() for c in quote):
        raise ValueError("Choose a substantive source quote.")
    passages = [(location, passage) for location, passage in _passages(source) if passage]
    for location, passage in passages:
        if location == item["location"] and quote in passage:
            return
    # Preserve the verbatim passage even when the supplied label, spacing or quotation marks differ.
    pattern = _verbatim_pattern(quote)
    for location, passage in sorted(passages, key=lambda pair: pair[0] != item["location"]):
        match = pattern.search(passage)
        if match and len(match.group()) <= QUOTE_LIMIT:
            item["location"], item["quote"] = location, match.group()
            return
    names = ", ".join(dict.fromkeys(location for location, _ in passages)) or "none"
    raise ValueError(f"A judgement needs an exact quote from its cited location. Locations in this receipt: {names}.")


def _design_quote(passage, design, population):
    """Find one bounded verbatim excerpt containing both classification signals."""
    for match in design.finditer(passage):
        start, end = match.span()
        if population is not None:
            neighbor = population.search(passage, max(0, end - QUOTE_LIMIT), min(len(passage), start + QUOTE_LIMIT))
            if neighbor is None:
                continue
            start, end = min(start, neighbor.start()), max(end, neighbor.end())
        # Prefer the whole sentence(s) to a fragment, within the citation contract.
        before = max(passage.rfind(mark, 0, start) for mark in ".!?\n") + 1
        after = re.search(r"[.!?\n]|$", passage[end:])
        sentence = passage[before:end + after.end()].strip()
        return sentence if len(sentence) <= QUOTE_LIMIT else passage[start:end]


def _design_evidence(row, source):
    for location, passage in _passages(source):
        human = _design_quote(passage, OBSERVATIONAL, None if row.get("population") == "human" else HUMAN)
        if human:
            return NOS_NAME, {"location": location, "quote": human}
        if row.get("population") != "human":
            animal = _design_quote(passage, EXPERIMENT, ANIMAL)
            if animal:
                return "SYRCLE", {"location": location, "quote": animal}
    return UNCLASSIFIED, None


def _source_result(row, basis, sections):
    source = {"pmid": row["pmid"], "framework": _framework(row), "basis": basis, "sections": sections}
    if not any(text.strip() for _, text in _passages(source)):
        source["guidance"] = NO_EVIDENCE
    elif source["framework"] == UNCLASSIFIED:
        source["framework"], citation = _design_evidence(row, source)
        if citation is None:
            source["guidance"] = NO_DESIGN
    return source


def _rating(item, source):
    policy = RATING_TABLE[source["basis"]]
    full = source["basis"] == FULL_TEXT
    alternative = ("use unclear when Methods do not report the domain" if full else
                   f"use {NOT_ASSESSABLE} with an empty quote and location {SAVED_SCOPE} for an undescribed domain")
    rule = policy.get(item["risk"])
    if rule is None:
        raise ValueError(f"For {source['basis']} evidence, {alternative}.")
    if not item["reason"].strip():
        raise ValueError(f"Explain the domain judgement. For a reporting gap, {alternative}.")
    if rule == "empty":
        if item["quote"]:
            raise ValueError(f"For an undescribed domain, {alternative}. Use low or high for a supported judgement.")
        item["location"] = SAVED_SCOPE
    elif item["quote"] or rule == "required":
        try:
            _quoted(source, item)
        except ValueError as error:
            raise ValueError(f"{error} Cite a passage from this paper, or {alternative}.") from None
    else:
        item["location"] = "Methods"


def assess(ctx, args):
    pmid = args["pmid"]
    paper = _paper(ctx, pmid)
    if paper is None:
        raise validation.ReportProblems(["pmid: appraise a currently included publication from appraisal_sources."])
    framework = _framework(paper)
    if framework == INAPPLICABLE:
        raise validation.ReportProblems(["pmid: skip papers outside the eligible animal and human observational frameworks."])

    sources = {ref: source for ref, receipt in (ctx.evidence or {}).items()
               if (source := _paper_source(receipt, pmid)) is not None}
    if not sources:
        raise validation.ReportProblems(["Read this included paper by PMID before appraising it."])
    if not any(text.strip() for source in sources.values() for _, text in _passages(source)):
        return {"pmid": pmid, "status": "unassessed", "reason": NO_EVIDENCE}

    classification = None
    if framework == UNCLASSIFIED:
        for ref, source in sources.items():
            framework, citation = _design_evidence(paper, source)
            if citation:
                classification = {**citation, "receipt": ref}
                break
        if classification is None:
            return {"pmid": pmid, "status": "unassessed", "reason": NO_DESIGN}
    domains = SYRCLE if framework == "SYRCLE" else NOS
    judgements = args["judgements"]
    problems = []
    if len(judgements) != len(domains) or {j["domain"] for j in judgements} != set(domains):
        problems.append("judgements: address every domain for this paper's study design.")
    for index, item in enumerate(judgements, 1):
        location = f"judgements {index}"
        try:
            source = _source_receipt(ctx, item["receipt"], pmid)
            _rating(item, source)
        except ValueError as exc:
            problems.append(f"{location}.quote: {exc}")
            continue
        try:
            # These are counts reported by this paper, not counts of records in the review catalogue.
            validation.check_numbers(item["reason"], [{"id": item["receipt"], "value": source}],
                                     require_computed_counts=False)
        except validation.ReportProblems as exc:
            problems.extend(f"{location}.reason: {reason} Use a value from this paper's cited receipt."
                            for reason in exc.problems)
    if problems:
        raise validation.ReportProblems(problems)
    risks = {j["risk"] for j in judgements}
    if risks == {NOT_ASSESSABLE}:
        return {"pmid": pmid, "status": "unassessed",
                "reason": "No domain has source evidence. Leave this paper unassessed."}
    level = "high" if "high" in risks else "low" if risks == {"low"} else "unclear"
    return {"pmid": pmid, "framework": framework, "risk": level, "judgements": judgements,
            "classification": classification}


def tool_definitions():
    source = {"receipt": t.text(8, 2), "location": t.text(200, 1), "quote": t.text(QUOTE_LIMIT, 1)}
    risks = dict.fromkeys(risk for row in RATING_TABLE.values() for risk in row)
    judgement = t.obj({"domain": t.choice(*SYRCLE, *NOS), "risk": t.choice(*risks), "reason": t.text(250, 1),
                       **source, "quote": t.text(QUOTE_LIMIT)})
    entries = t.array(judgement, len(SYRCLE))
    classification = {"anyOf":[t.obj(source), {"type":"null"}]}
    section = t.obj({"location": t.text(200), "text": t.text(16000),
                     "cells": t.array(t.obj({"location": t.text(), "text": t.text(1200)}))})
    return (
        t._tool("appraisal_sources", "List included PubMed papers and the applicability of bias frameworks per paper.",
                {"offset": {"type": "integer", "minimum": 0, "maximum": 10000}},
                t.obj({"papers": t.array(t.obj({"pmid": t.PMID, "title": t.text(2000), "framework": t.text()})),
                       "more": {"type":"boolean"}}), included, t.PUBLIC, .1),
        t._tool(SOURCE_TOOL, "Read verified Methods or fall back to the included paper's saved abstract and source "
                "quotes from the current extraction. It identifies the framework from source text when screening "
                "lacks a design. Follow any guidance to leave the paper unassessed.",
                {"pmid": t.PMID}, t.obj({"pmid": t.PMID, "framework": t.text(), "basis": t.choice(FULL_TEXT, SAVED_SCOPE),
                                         "sections": t.array(section, 4), "guidance": t.text()},
                                        required=["pmid", "framework", "basis", "sections"]), read_source, t.PUBLIC, 2),
        t._tool("assess_bias", "Check every domain judgement against its source. Hippo finds and records the "
                "design quote. An unassessed result needs no further assessment.",
                {"pmid": t.PMID, "judgements": entries},
                {"anyOf": [t.obj({"pmid": t.PMID, "framework": t.text(), "risk": t.choice("high", "low", "unclear"),
                                  "judgements": entries, "classification": classification}),
                           t.obj({"pmid": t.PMID, "status": t.choice("unassessed"), "reason": t.text()})]},
                assess, t.PUBLIC, .1,
                normalize_arguments=lambda args: {key: value for key, value in args.items() if key != "classification"}),
    )


def _checked(entry):
    return entry["tool"] == "assess_bias" and entry["value"].get("status") != "unassessed"


def validate_final(output, receipts):
    if not isinstance(output, dict):
        return
    problems = []
    checked = {key for key, entry in receipts.items() if _checked(entry)}
    expected_tool = "assess_bias" if checked else "appraisal_sources"
    allowed = checked or {ref for ref, receipt in receipts.items() if receipt["tool"] == "appraisal_sources"}
    unassessed = output.get("headline") == UNASSESSED
    if unassessed == bool(checked):
        action = "report the checked bias judgements" if checked else "mark the catalogue unassessed"
        problems.append(f"headline: {action}.")
    refs = output.get("receipts")
    citations = set()
    for index, ref in enumerate(refs if isinstance(refs, list) else [], 1):
        if not isinstance(ref, str) or ref not in receipts:
            problems.append(f"receipts {index}: cite a checked {expected_tool} receipt.")
        else:
            citations.add(ref)
            if ref not in allowed:
                problems.append(f"receipts {index}: cite {expected_tool} evidence here.")
    for missing in sorted(checked - citations):
        problems.append(f"receipts: include checked appraisal {missing}.")
    if not checked and not citations:
        problems.append("receipts: cite the inspected appraisal_sources catalogue.")
    if problems:
        raise validation.ReportProblems(problems)


def receipt_report(draft, receipts):
    checked = [ref for ref, item in receipts.items() if _checked(item)]
    if checked:
        return {"headline": REVIEWED, "receipts": checked}
    catalogue = [ref for ref, item in receipts.items() if item["tool"] == "appraisal_sources"]
    if not catalogue:
        return None
    unassessed = {item["value"]["pmid"] for item in receipts.values()
                  if item["tool"] == "assess_bias" and item["value"].get("status") == "unassessed"}
    opened_sources = any(item["tool"] in (SOURCE_TOOL, "read_full_text")
                         and item["arguments"].get("pmid", item["arguments"].get("pmid_or_pmcid")) not in unassessed
                         and any(text.strip() for _, text in _passages(item["value"]))
                         for item in receipts.values())
    if opened_sources:
        # Available evidence warrants an explicit, validated abstention. A stalled
        # planner must not silently turn its unfinished appraisal into one.
        return draft
    return {"headline": UNASSESSED, "receipts": catalogue[:20]}


def make_spec():
    table = ". ".join(f"{basis}: " + ", ".join(f"{risk} (quote {rule})" for risk, rule in row.items())
                      for basis, row in RATING_TABLE.items())
    return runtime.AgentSpec("quality_appraiser", "4",
        "Appraise included animal experiments and human observational studies. Page through appraisal_sources. "
        "Use read_appraisal_source by PMID for every included paper, including papers that need classification. "
        "Skip only papers marked Outside these frameworks. This tool reads Methods with automatic fallback to the "
        "saved abstract and saved extraction. If a separate read_full_text call fails, switch to read_appraisal_source. "
        "In each step_note use the title or prefix public identifiers with PMID. "
        "If a source returns empty sections or says to leave the paper unassessed, move on. "
        "Hippo determines eligibility from the paper and records its design quote. "
        "Use SYRCLE domains for animal experiments and Newcastle–Ottawa domains for human observational studies. "
        f"Rating table. {table}. "
        "Judge each domain on the evidence specific to it. Low means the reported method protects against bias. "
        "High needs evidence of a source of bias. For example, consecutive recruitment supports low selection "
        "risk, while missing adjustment for confounders concerns comparability. "
        "For an unreported full-text domain use unclear. If Methods say the information is missing, quote that "
        "passage, otherwise leave the quote empty. For an undescribed fallback domain use not assessable, location "
        "Abstract and saved extraction, an empty quote, and explain the gap. Do not invent a NOS star score. "
        "Cite the exact passage and location for each supported judgement. Reasons may use information anywhere in "
        "that same receipt. Finish with every assess_bias receipt containing checked judgements. "
        "If there are none, cite the appraisal_sources catalogue and report no source-linked judgements.",
        ("appraisal_sources", SOURCE_TOOL, "read_full_text", "assess_bias"),
        t.obj({"headline": t.choice(REVIEWED, UNASSESSED), "receipts": t.RECEIPTS}),
        validate_output=validate_final, receipt_report=receipt_report)


def summary(store, project, accepted):
    """Current included studies only. Changing a screened citation or review invalidates the associated appraisal."""
    current = {r["pmid"]: r for r in accepted}
    studies = {}
    attempted = False
    folder = lifecycle.project_dir(store, project["id"]) / "agents"
    for path in folder.glob("*.json"):
        if not runtime.RUN_ID.fullmatch(path.stem):
            continue
        run = runtime.load_run(store, project["id"], path.stem)
        if run["name"] != "quality_appraiser" or run["status"] != "done" or run.get("review_id") != project.get("review_id"):
            continue
        fresh = {pmid for pmid, digest in run.get("included_digests", {}).items()
                 if pmid in current and digest == current[pmid]["digest"]}
        attempted |= bool(fresh)
        cited = set(run["output"]["receipts"])
        version = (run["finished"], run["id"])
        for r in run["receipts"]:
            if not _checked(r) or r["id"] not in cited:
                continue
            paper = r["value"]
            pmid = paper["pmid"]
            if pmid in fresh and (pmid not in studies or version > studies[pmid][0]):
                studies[pmid] = (version, {**paper, "title": current[pmid]["title"]})
    ordered = [pair[1] for _, pair in sorted(studies.items())]
    return {"studies": ordered, "high": sum(row["risk"] == "high" for row in ordered),
            "assessed": len(ordered), "included": len(current), "attempted": attempted}
