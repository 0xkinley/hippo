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
    framework = _framework(paper)
    try:
        result = literature.read_full_text(ctx, {"pmid_or_pmcid": pmid, "section": "Methods"})
        validation.validate(result, REGISTRY["read_full_text"].output_schema)
        ai_gateway.check_agent_data([{"class": "public", "data": result}])
        if any(section["text"] or section["cells"] for section in result["sections"]):
            return {"pmid": pmid, "framework": framework, "basis": "Full text", "sections": result["sections"]}
    except (ValueError, TypeError, KeyError, OSError, ParseError):
        # The full text did not provide releasable, checked Methods. The snapshot still belongs
        # to the active review and can be considered independently.
        pass
    return {"pmid": pmid, "framework": framework, "basis": SAVED_SCOPE, "sections": _saved_source(ctx, paper)}


def _source_receipt(ctx, receipt_id, pmid):
    receipt = (ctx.evidence or {}).get(receipt_id, {})
    arguments = receipt.get("arguments", {})
    if (receipt.get("tool") == SOURCE_TOOL and arguments.get("pmid") == pmid
            and receipt["value"]["pmid"] == pmid):
        return receipt["value"]
    if receipt.get("tool") == "read_full_text" and arguments.get("pmid_or_pmcid") == pmid:
        return {"basis": "Full text", "sections": receipt["value"]["sections"]}
    raise ValueError("Read this included paper by PMID before appraising it.")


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


def _quoted(ctx, item, pmid):
    quote = item["quote"]
    if not quote.strip() or not any(c.isalnum() for c in quote):
        raise ValueError("Choose a substantive source quote.")
    source = _source_receipt(ctx, item["receipt"], pmid)
    passages = [(location, passage) for location, passage in _passages(source) if passage]
    for location, passage in passages:
        if location == item["location"] and quote in passage:
            return
    # A fallback source is one abstract plus verbatim saved quotes. Models often cite the
    # source label rather than the passage, or change spacing and typographic quotes.
    # Accept the verbatim text and record the passage it actually came from.
    if source["basis"] == SAVED_SCOPE:
        pattern = _verbatim_pattern(quote)
        for location, passage in passages:
            match = pattern.search(passage)
            if match and len(match.group(0)) <= 350:
                # Store the source's own characters so the receipt stays verbatim.
                item["location"], item["quote"] = location, match.group(0)
                return
    names = ", ".join(dict.fromkeys(location for location, _ in passages)) or "none"
    raise ValueError(f"A judgement needs an exact quote from its cited location. Locations in this receipt: {names}.")


def _classify(row, ctx, args):
    framework = _framework(row)
    if framework == INAPPLICABLE:
        raise validation.ReportProblems(["pmid: skip papers outside the eligible animal and human observational frameworks."])
    classification = args.get("classification")
    if classification:
        try:
            _quoted(ctx, classification, args["pmid"])
        except ValueError as error:
            raise validation.ReportProblems([f"classification.quote: {error}"]) from None
    elif framework == UNCLASSIFIED:
        raise validation.ReportProblems(["classification: supply the source receipt, location and exact quote showing "
                                         "this paper is an eligible animal experiment or human observational study. "
                                         "Leave the paper unassessed if its design and population cannot be verified."])
    if framework == UNCLASSIFIED and classification:
        quote = classification["quote"]
        # Researcher-included records sometimes lack a screening classification.
        # Require explicit design and population evidence before selecting a scale.
        if re.search(r"\b(cohort|case.control|observational)\b", quote, re.I) and (
                row.get("population") == "human" or re.search(r"\b(patients?|participants?|people|adults?|children|women|men)\b", quote, re.I)):
            framework = NOS_NAME
        elif (row.get("population") != "human" and re.search(r"\b(mice|rats?|animals?|rabbits?|zebrafish|pigs?)\b", quote, re.I)
              and re.search(r"\b(assigned|allocated|randomi[sz]ed|treated|experimental groups?)\b", quote, re.I)):
            framework = "SYRCLE"
    if framework not in ("SYRCLE", NOS_NAME):
        raise validation.ReportProblems(["classification.quote: choose text that explicitly identifies this paper "
                                         "as an eligible animal experiment or a human observational study."])
    return framework


def assess(ctx, args):
    pmid = args["pmid"]
    paper = _paper(ctx, pmid)
    if paper is None:
        raise validation.ReportProblems(["pmid: appraise a currently included publication from appraisal_sources."])
    framework = _classify(paper, ctx, args)
    domains = SYRCLE if framework == "SYRCLE" else NOS
    judgements = args["judgements"]
    problems = []
    if len(judgements) != len(domains) or {j["domain"] for j in judgements} != set(domains):
        problems.append("judgements: address every domain for this paper's study design.")
    for index, item in enumerate(judgements, 1):
        location = f"judgements {index}"
        try:
            if item["risk"] == NOT_ASSESSABLE:
                source = _source_receipt(ctx, item["receipt"], pmid)
                if (source["basis"] != SAVED_SCOPE or not source["sections"] or
                        item["location"] != SAVED_SCOPE or item["quote"] or not item["reason"].strip()):
                    raise ValueError("A not-assessable judgement needs this paper's available fallback source and a reason.")
            else:
                _quoted(ctx, item, pmid)
                if item["risk"] == "unclear" and _source_receipt(ctx, item["receipt"], pmid)["basis"] == SAVED_SCOPE:
                    # An abstract's silence does not show that the paper failed to report a method.
                    problems.append(f"{location}.risk: with abstract-only evidence, report a domain the abstract or "
                                    f"saved extraction does not describe as {NOT_ASSESSABLE}, not unclear.")
        except ValueError as exc:
            problems.append(f"{location}.quote: {exc}")
        if item["risk"] in ("high", "low") and re.search(r"\b(?:unreported|not (?:reported|described|stated|specified))\b",
                                                        item["reason"], re.I):
            try:
                fallback = _source_receipt(ctx, item["receipt"], pmid)["basis"] == SAVED_SCOPE
            except ValueError:
                fallback = False
            needed = NOT_ASSESSABLE if fallback else "an unclear judgement"
            problems.append(f"{location}.risk: unreported methods require {needed}.")
        try:
            validation.check_numbers(item["reason"], [{"value": item["quote"]}])
        except validation.ReportProblems as exc:
            problems.extend(f"{location}.reason: {reason}" for reason in exc.problems)
    if problems:
        raise validation.ReportProblems(problems)
    risks = {j["risk"] for j in judgements}
    if risks == {NOT_ASSESSABLE}:
        raise validation.ReportProblems(["judgements: leave the paper unassessed if no domain has source evidence."])
    level = "high" if "high" in risks else "low" if risks == {"low"} else "unclear"
    return {"pmid": pmid, "framework": framework, "risk": level, "judgements": judgements,
            "classification": args.get("classification")}


def tool_definitions():
    source = {"receipt": t.text(8, 2), "location": t.text(200, 1), "quote": t.text(350, 1)}
    judgement = t.obj({"domain": t.choice(*SYRCLE, *NOS), "risk": t.choice("low", "high", "unclear"),
                       "reason": t.text(250, 1), **source})
    unavailable = t.obj({**judgement["properties"], "quote": t.choice(""),
                         "location": t.choice(SAVED_SCOPE), "risk": t.choice(NOT_ASSESSABLE)})
    entries = t.array({"anyOf": [judgement, unavailable]}, len(SYRCLE), 1)
    classification = {"anyOf":[t.obj(source), {"type":"null"}]}
    section = t.obj({"location": t.text(200), "text": t.text(16000),
                     "cells": t.array(t.obj({"location": t.text(), "text": t.text(1200)}))})
    return (
        t._tool("appraisal_sources", "List included PubMed papers and the applicability of bias frameworks per paper.",
                {"offset": {"type": "integer", "minimum": 0, "maximum": 10000}},
                t.obj({"papers": t.array(t.obj({"pmid": t.PMID, "title": t.text(2000), "framework": t.text()})),
                       "more": {"type":"boolean"}}), included, t.PUBLIC, .1),
        t._tool(SOURCE_TOOL, "Read verified Methods or fall back to the included paper's saved abstract and source "
                "quotes from the current extraction. If sections is empty, leave the paper unassessed. When the "
                "framework is Read Methods to classify, gather a design and population quote for assess_bias.",
                {"pmid": t.PMID}, t.obj({"pmid": t.PMID, "framework": t.text(), "basis": t.choice("Full text", SAVED_SCOPE),
                                         "sections": t.array(section, 4)}), read_source, t.PUBLIC, 2),
        t._tool("assess_bias", "Check each domain judgement against the included paper. For a fallback domain the "
                "available evidence cannot support, use not assessable with the fallback receipt, an empty quote, "
                "location Abstract and saved extraction, and a domain-specific reason. For Read Methods to classify, "
                "the classification object must contain the exact design and population quote, location and receipt.",
                {"pmid": t.PMID, "judgements": entries, "classification": classification},
                t.obj({"pmid": t.PMID, "framework": t.text(), "risk": t.choice("high","low","unclear"),
                       "judgements": entries, "classification":classification}), assess, t.PUBLIC, .1,
                optional=("classification",)),
    )


def validate_final(output, receipts):
    if not isinstance(output, dict):
        return
    problems = []
    checked = {key for key, entry in receipts.items() if entry["tool"] == "assess_bias"}
    expected_tool = "assess_bias" if checked else "appraisal_sources"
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
            if receipts[ref]["tool"] != expected_tool:
                problems.append(f"receipts {index}: cite {expected_tool} evidence here.")
    for missing in sorted(checked - citations):
        problems.append(f"receipts: include checked appraisal {missing}.")
    if not checked and not citations:
        problems.append("receipts: cite the inspected appraisal_sources catalogue.")
    if problems:
        raise validation.ReportProblems(problems)


def receipt_report(draft, receipts):
    checked = [ref for ref, item in receipts.items() if item["tool"] == "assess_bias"]
    if checked:
        return {"headline": REVIEWED, "receipts": checked}
    catalogue = [ref for ref, item in receipts.items() if item["tool"] == "appraisal_sources"]
    if not catalogue:
        return None
    opened_sources = any(item["tool"] in (SOURCE_TOOL, "read_full_text") and
                         any(section["text"] or section["cells"] for section in item["value"]["sections"])
                         for item in receipts.values())
    if opened_sources:
        # Available evidence warrants an explicit, validated abstention. A stalled
        # planner must not silently turn its unfinished appraisal into one.
        return draft
    return {"headline": UNASSESSED, "receipts": catalogue[:20]}


def make_spec():
    return runtime.AgentSpec("quality_appraiser", "3",
        "Appraise included animal experiments and human observational studies. Page through appraisal_sources. "
        "Use read_appraisal_source by PMID for every included paper, including papers that need classification. "
        "Skip only papers marked Outside these frameworks. This tool reads Methods with automatic fallback to the "
        "saved abstract and saved extraction. If a separate read_full_text call fails, switch to read_appraisal_source. "
        "In each step_note use the title or prefix public identifiers with PMID. "
        "If a source returns empty sections, leave that paper unassessed. If its framework is Read Methods to classify, "
        "assess_bias requires classification with an exact source quote naming the design and population, plus the "
        "location and receipt. Then give an exact quote at each supported domain location. "
        "Use SYRCLE domains for animal experiments and Newcastle–Ottawa domains "
        "for human observational studies. With full-text Methods, explicitly distinguish an unreported method "
        "(unclear) from a reported source of bias (high). Unclear never applies to abstract-only evidence. Never infer the paper design from the project. Do not invent a NOS star score. "
        "When using fallback evidence, assess what the abstract or saved extraction supports. For each domain they "
        "do not describe report not assessable (never unclear), use the read_appraisal_source receipt with location Abstract and saved "
        "extraction, leave the quote empty, and explain the missing information. If the available evidence does "
        "not establish the study's eligibility or contains no information for any domain, leave the paper unassessed. "
        "If assess_bias returns a validation error, use its details to fix and resubmit the affected assessment "
        "before writing the report. Once the eligible papers have been checked, finish the report with every checked "
        "assess_bias receipt and only those receipts. "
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
            if r["tool"] != "assess_bias" or r["id"] not in cited:
                continue
            paper = r["value"]
            pmid = paper["pmid"]
            if pmid in fresh and (pmid not in studies or version > studies[pmid][0]):
                studies[pmid] = (version, {**paper, "title": current[pmid]["title"]})
    ordered = [pair[1] for _, pair in sorted(studies.items())]
    return {"studies": ordered, "high": sum(row["risk"] == "high" for row in ordered),
            "assessed": len(ordered), "included": len(current), "attempted": attempted}
