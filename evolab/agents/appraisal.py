"""Source-linked assessments of included animal and observational studies."""
import re

from .. import know_job, lifecycle
from . import contracts as t, runtime, validation

SYRCLE = ("Sequence generation", "Baseline balance", "Allocation concealment", "Random housing",
          "Caregiver blinding", "Random outcome assessment", "Outcome assessor blinding",
          "Incomplete outcome data", "Selective reporting", "Other bias")
NOS = ("Selection", "Comparability", "Outcome or exposure ascertainment")
NOS_NAME = "Newcastle–Ottawa"
UNCLASSIFIED = "Read Methods to classify"
INAPPLICABLE = "Outside these frameworks"
UNASSESSED = "No source-linked bias judgements were recorded."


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


def _passages(ctx, receipt_id, pmid):
    receipt = (ctx.evidence or {}).get(receipt_id, {})
    if receipt.get("tool") != "read_full_text" or receipt.get("arguments", {}).get("pmid_or_pmcid") != pmid:
        raise ValueError("Read this included paper by PMID before appraising it.")
    for section in receipt["value"]["sections"]:
        yield section["location"], section["text"]
        for cell in section["cells"]:
            yield cell["location"], cell["text"]


def _quoted(ctx, item, pmid):
    quote = item["quote"]
    if not quote.strip() or not any(c.isalnum() for c in quote):
        raise ValueError("Choose a substantive source quote.")
    for location, passage in _passages(ctx, item["receipt"], pmid):
        if location == item["location"] and quote in passage:
            return
    raise ValueError("A judgement needs an exact quote from its cited location.")


def _classify(row, ctx, args):
    framework = _framework(row)
    classification = args.get("classification")
    if classification:
        _quoted(ctx, classification, args["pmid"])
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
        raise ValueError("This source needs an eligible animal experiment or human observational design.")
    return framework


def assess(ctx, args):
    pmid = args["pmid"]
    paper = next((row for row in know_job.included_sources(ctx.store, ctx.project) if row["pmid"] == pmid), None)
    if paper is None:
        raise ValueError("Appraise a currently included publication.")
    framework = _classify(paper, ctx, args)
    domains = SYRCLE if framework == "SYRCLE" else NOS
    judgements = args["judgements"]
    problems = []
    if len(judgements) != len(domains) or {j["domain"] for j in judgements} != set(domains):
        problems.append("judgements: address every domain for this paper's study design.")
    for index, item in enumerate(judgements, 1):
        location = f"judgements {index}"
        try:
            _quoted(ctx, item, pmid)
        except ValueError as exc:
            problems.append(f"{location}.quote: {exc}")
        if item["risk"] != "unclear" and re.search(r"\b(?:unreported|not (?:reported|described|stated|specified))\b",
                                                  item["reason"], re.I):
            problems.append(f"{location}.risk: unreported methods require an unclear judgement.")
        try:
            validation.check_numbers(item["reason"], [{"value": item["quote"]}])
        except validation.ReportProblems as exc:
            problems.extend(f"{location}.reason: {reason}" for reason in exc.problems)
    if problems:
        raise validation.ReportProblems(problems)
    risks = {j["risk"] for j in judgements}
    level = "high" if "high" in risks else "unclear" if "unclear" in risks else "low"
    return {"pmid": pmid, "framework": framework, "risk": level, "judgements": judgements,
            "classification": args.get("classification")}


def tool_definitions():
    source = {"receipt": t.text(8, 2), "location": t.text(200, 1), "quote": t.text(350, 1)}
    judgement = t.obj({"domain": t.choice(*SYRCLE, *NOS), "risk": t.choice("low", "high", "unclear"),
                       "reason": t.text(250, 1), **source})
    entries = t.array(judgement, len(SYRCLE), 1)
    classification = {"anyOf":[t.obj(source), {"type":"null"}]}
    return (
        t._tool("appraisal_sources", "List included PubMed papers and the applicability of bias frameworks per paper.",
                {"offset": {"type": "integer", "minimum": 0, "maximum": 10000}},
                t.obj({"papers": t.array(t.obj({"pmid": t.PMID, "title": t.text(2000), "framework": t.text()})),
                       "more": {"type":"boolean"}}), included, t.PUBLIC, .1),
        t._tool("assess_bias", "Check each domain judgement against the included paper. When no study design was "
                "recorded, supply a classification quote explicitly identifying the design and population.",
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


def make_spec():
    return runtime.AgentSpec("quality_appraiser", "1",
        "Appraise included animal experiments and human observational studies. Page through appraisal_sources, "
        "read Methods and other relevant full-text sections by PMID, then call assess_bias for each eligible paper "
        "with an exact quote at each location. Use SYRCLE domains for animal experiments and Newcastle–Ottawa domains "
        "for human observational studies. Explicitly distinguish an unreported method (unclear) from a reported "
        "source of bias (high). Never infer the paper design from the project. Do not invent a NOS star score. "
        "Missing or insufficient evidence leaves a paper unassessed. Cite every checked assess_bias receipt. When "
        "there are no checked assessments, cite appraisal_sources and report no source-linked judgements.",
        ("appraisal_sources", "read_full_text", "assess_bias"),
        t.obj({"headline": t.choice("Review the source-linked bias judgements.", UNASSESSED), "receipts": t.RECEIPTS}),
        validate_output=validate_final)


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
