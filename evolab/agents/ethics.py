"""Source-backed reporting and ethics review. Institutional decisions stay with the researcher."""
import re

from .. import clinical_design, clinical_protocol, experiment_design, study_types
from . import runtime, validation
from .contracts import RECEIPTS, USER, _tool, array, choice, obj, text


# Placeholders keep the drafting tool useful before a local decision or method exists.
# The agent selects appropriate wording. None of the templates attests to a completed action.
REPORTING = {
    "Study design": ("study_design", "the comparison groups and [independent experimental unit]"),
    "Sample size": ("sample_size", "[effect, variation and assumptions] underlying the planned sample size"),
    "Inclusion and exclusion criteria": ("eligibility", "[prespecified eligibility criteria] and [exclusions]"),
    "Randomisation": ("randomisation", "[allocation procedure] and who will generate and conceal the assignment"),
    "Blinding": ("blinding", "who will know group assignments at [allocation, conduct, outcome assessment and analysis]"),
    "Outcome measures": ("outcomes", "[primary outcome], [assessment times] and any assay reference"),
    "Statistical methods": ("statistical_methods", "[planned analysis], its assumptions and the handling of [missing observations]"),
    "Experimental animals": ("animals", "[species, strain, sex and age] of the proposed animals"),
    "Experimental procedures": ("procedures", "[procedures and schedules for each group] and the local welfare plan"),
    "Study period": ("study_period", "[eligibility dates] and the planned follow-up window"),
    "Participants": ("participants", "[source population], [eligibility criteria] and exclusions"),
    "Variables and measurement": ("variables", "[exposure, comparison and outcome definitions] and [measurement window]"),
    "Confounding": ("confounding", "[anticipated confounders] and the rationale for the planned adjustment"),
    "Study size": ("study_size", "[sample-size assumptions], their sources and the rationale for the available records"),
}
DRAFTS = {
    **{field: ("The protocol will describe " + content + ".", "Before collection, the team will document " + content + ".")
       for field, content in REPORTING.values()},
    "humane_endpoints": (
        "If [locally reviewed welfare criterion] is reached, [responsible team member] will follow [approved action and escalation plan].",
        "Welfare observations will be assessed by [responsible role] at [locally reviewed intervals], with escalation under [approved endpoint plan]."),
    "replacement": (
        "Replacement planning will consider [non-animal or existing-data alternative] and explain [remaining need for animals].",
        "The team will evaluate [replacement approach] against [criterion for answering the research question]."),
    "reduction": (
        "The proposed number of animals will be justified using [verified effect and variation], [design assumptions] and [power calculation].",
        "We will evaluate [shared controls, blocking or repeated measures] and document [consequences for independent units and power]."),
    "refinement": (
        "The team will review [potential welfare burden] with [responsible welfare professional] and record [approved refinement].",
        "Refinement planning will address [anticipated burden], [monitoring responsibility] and [locally reviewed action]."),
    "consent_plan": (
        "Before chart abstraction, the researcher will document [institutional consent determination] and [where the supporting record is held].",
        "The protocol will describe [whether consent is required or waived] after [review by the responsible institution]."),
    "ethics_followup": (
        "Before using observed records, the researcher will verify [institutional decision] and enter [required supporting documentation] in the protocol.",
        "The researcher will seek [institutional review] and record [decision and local documentation] before requesting observed-record access."),
}

ITEM = obj({"field": text(80, 1), "status": choice("recorded", "missing", "pending", "review"),
            "detail": text(1000, 1), "source_text": text(1000), "clarification": choice("required", "optional", "none")})
WELFARE_QUESTIONS = {
    "humane_endpoints": "Which observable criteria, responsible role and locally reviewed action does this plan specify?",
    "replacement": "Which alternative was assessed, and which part of the question still requires animals?",
    "reduction": "How does the planned design justify the number of independent experimental units?",
    "refinement": "Which welfare burden does the refinement address, and who will monitor it?",
}
# Positive evidence that the recorded plan already answers the field's standard question.
# Unrecognised wording stays available for the reviewer to assess.
WELFARE_ANSWERS = {
    "humane_endpoints": (r"\b(?:weight|mobility|activity|gait|body condition|distress score)\b",
                        r"\b(?:vet\w*|technician|investigator|staff|welfare lead)\b",
                        r"\b(?:stop\w*|withdraw\w*|escalat\w*|initiate\w*|interven\w*|remove\w*)\b"),
    "replacement": (r"\b(?:(?:existing|archived) (?:data|recordings?|samples?|material|images?)|in vitro|simulations?|organoids?|cell cultures?)\b",
                    r"\b(?:require\w*|need\w*|request\w*|necessary)\b.{0,40}\b(?:animals?|in vivo)\b"),
    "reduction": (r"\b(?:shared controls?|common controls?|paired design|repeated measures|power calculation)\b",
                  r"\b(?:experimental units?|independent units?|effect size|variation|variance)\b"),
    "refinement": (r"\b(?:pain|distress|stress|discomfort|burden)\b",
                   r"\b(?:analges\w*|habituat\w*|acclimati\w*|noninvasive|non-invasive|enrichment)\b",
                   r"\b(?:vet\w*|technician|investigator|staff|welfare lead)\b"),
}
GENERIC_WELFARE_WORDS = frozenset(
    "a an the our we researchers team study plan plans planning will would should shall aim aims to be is are "
    "consider considered address addressed review reviewed ensure ensured take into account appropriate as needed "
    "welfare animal animals wellbeing well being reduction replacement refinement humane endpoints alternatives "
    "and of for measures practices procedures".split())
CLARIFICATION = obj({"field": choice(*WELFARE_QUESTIONS), "quote": text(400, 3),
                     "question": choice(*WELFARE_QUESTIONS.values())})
DRAFT = obj({"field": choice(*DRAFTS), "options": array(text(500, 1), 2, 2)})
CHECKLIST = obj({"framework": choice("ARRIVE", "STROBE"), "state": choice("draft", "locked", "unavailable"),
                 "revision": {"type": "integer"}, "items": array(ITEM, 20), "drafts": array(DRAFT, len(DRAFTS))})
RESULT = obj({"headline": choice("Review the reporting and ethics checklist.", "Save a design or protocol to begin the ethics review."),
              "priorities": array(text(80, 1), 5), "clarifications": array(CLARIFICATION, 4),
              "receipts": RECEIPTS, "proposals": array(text(16, 16), len(DRAFTS))})


def _item(field, status, detail, source_text="", clarification="none"):
    return {"field": field, "status": status, "detail": detail, "source_text": source_text, "clarification": clarification}


def _welfare_clarification(field, value):
    words = set(re.findall(r"\w+", value.casefold()))
    if words <= GENERIC_WELFARE_WORDS:
        return "required"
    uncertain = re.search(r"\?|\b(?:no|not|never|lack\w*|without|unsure|unknown|unclear|whether|cannot|insufficient|undecided|"
                          r"may|might|could|consider(?:ing)?)\b",
                          value, re.I)
    if not uncertain and all(re.search(pattern, value, re.I) for pattern in WELFARE_ANSWERS[field]):
        return "none"
    return "optional"


def _reporting(items):
    return [_item(row["item"], {"planned": "recorded", "missing": "missing", "pending": "pending"}[row["status"]],
                  row["detail"]) for row in items]


def _missing_reporting(items):
    return [REPORTING[item["field"]][0] for item in items if item["status"] == "missing"]


def _lab(design):
    items = _reporting(experiment_design._arrive(design))
    missing = _missing_reporting(items)
    welfare = _animal_welfare(design)
    return items + welfare, missing + [item["field"] for item in welfare if item["status"] == "missing"]


def _animal_welfare(design):
    items = []
    for field in ("humane_endpoints", "replacement", "reduction", "refinement"):
        value = (design.get(field) or "").strip()
        placeholder = re.search(r"\[[^]]*\]|\b(?:todo|tbd|synthetic demonstration only|to be (?:confirmed|determined))\b", value, re.I)
        placeholder = placeholder or re.fullmatch(r"(?:n/?a|none|pending|not (?:applicable|needed|required|known))[.!]?", value, re.I)
        if not value or placeholder:
            items.append(_item(field, "missing", "Supply the researcher's study-specific justification or welfare plan.", value))
        else:
            items.append(_item(field, "recorded", "Check the researcher's wording against local welfare review.",
                               value, _welfare_clarification(field, value)))
    return items


def opportunity(study_type, *, public_health=False):
    """Check what would still need local ethics review before a protocol exists."""
    if public_health:
        return [_item("data_access", "review", "Confirm whether the data agreement allows this use and which local approvals apply."),
                _item("privacy", "review", "Check how privacy will be protected when reporting small or underrepresented groups.")]
    if study_type == study_types.CLINICAL:
        items, _ = _clinical({"protocol": {}})
        fields = {"ethics_followup", "consent_plan"}
        return [item for item in items if item["field"] in fields]
    return _animal_welfare({})


def _clinical(entry):
    protocol = {**dict.fromkeys(clinical_protocol.FIELDS, ""), **entry["protocol"]}
    items = _reporting(clinical_design._checklist(protocol, entry.get("power")))
    missing = _missing_reporting(items)
    # Decisions, documentation contents, institutions, identifiers and dates are never projected together.
    # Only the category and result of the existing local check enter the provider's transcript.
    status, consent = protocol["ethics_status"], protocol["consent_status"]
    documented = clinical_protocol.observed_allowed({"protocol": protocol})
    if documented:
        items.append(_item("ethics_followup", "recorded", "The recorded decision passes the protocol documentation check.", status))
    else:
        missing.append("ethics_followup")
        items.append(_item("ethics_followup", "review", "The protocol lacks a documented, dated approval or waiver for observed records.", status))
    supported = consent == "required" or (consent == "waived" and bool(protocol["consent_waiver"].strip()) and documented)
    if supported:
        detail = ("The consent plan requires consent. Verify it locally before use." if consent == "required" else
                  "A consent waiver and its supporting documentation were recorded. Verify scope locally.")
        items.append(_item("consent_plan", "recorded", detail, consent))
    else:
        missing.append("consent_plan")
        items.append(_item("consent_plan", "review", "Review the institutional consent determination and its supporting record.", consent))
    return items, missing


def checklist(project, *, locked=False):
    clinical = project["study_type"] == study_types.CLINICAL
    saved = clinical_design._verified(project) if clinical else experiment_design._verified(project)
    draft = None if locked else saved.get("draft")
    version = saved["versions"][-1] if saved["versions"] else None
    state = "draft" if draft else "locked" if version else "unavailable"
    if state == "unavailable":
        items, missing = [], []
    elif clinical:
        items, missing = _clinical(draft or version)
    else:
        items, missing = _lab(draft or version["design"])
    return {"framework": "STROBE" if clinical else "ARRIVE", "state": state, "revision": saved["revision"],
            "items": items, "drafts": [{"field": field, "options": list(DRAFTS[field])} for field in missing]}


def _check(ctx, _args):
    locked = False
    if ctx.run_id:
        run = runtime.load_run(ctx.store, ctx.project["id"], ctx.run_id)
        if run.get("parent_run"):
            parent = runtime.load_run(ctx.store, ctx.project["id"], run["parent_run"])
            locked = parent.get("launch", {}).get("trigger") == "ethics_review"
    return checklist(ctx.project, locked=locked)


def tool_definitions():
    return (_tool("ethics_checklist", "Inspect the saved ARRIVE or STROBE planning checklist and local ethics documentation status. "
                  "Inspect field-specific wording options for missing items.", {}, CHECKLIST, _check, USER, .01),)


def validate_output(output, receipts):
    sources = [receipts[key]["value"] for key in output["receipts"] if receipts.get(key, {}).get("tool") == "ethics_checklist"]
    problems = []
    if not sources:
        raise validation.ReportProblems(["receipts: read and cite ethics_checklist."])
    report = sources[-1]
    priorities = output["priorities"]
    candidates = _clarification_items(report)
    recorded = {row["field"]: row["source_text"] for row in candidates}
    queried = set()
    for index, question in enumerate(output["clarifications"], 1):
        field, quote = question["field"], question["quote"].strip()
        if (field in queried or field not in recorded or len(quote) < 3 or quote not in recorded[field]
                or question["question"] != WELFARE_QUESTIONS.get(field)):
            problems.append(f"clarification {index}: use the researcher's recorded wording for a distinct welfare field and copy its checklist question.")
        queried.add(field)
    for row in candidates:
        if row.get("clarification") == "required" and row["field"] not in queried:
            problems.append(f"clarifications: ask the {row['field']} question with a quote from its recorded plan.")
    missing = {d["field"] for d in report["drafts"]}
    issues = {row["field"] for row in report["items"] if row["status"] in {"missing", "review"}} | queried
    if issues and not priorities:
        problems.append("priorities: choose an outstanding field from the checklist.")
    seen = set()
    for index, field in enumerate(priorities, 1):
        if field in seen:
            problems.append(f"priorities {index}: remove the repeated checklist field.")
        elif field not in issues:
            allowed = ", ".join(sorted(issues)) or "(none)"
            problems.append(f"priorities {index}: copy an outstanding checklist field exactly. Available fields: {allowed}.")
        seen.add(field)
    if (report["state"] == "unavailable") != output["headline"].startswith("Save a design"):
        problems.append("headline: use the checklist state for the current saved study.")
    proposed = {receipts[key]["value"]["id"]: receipts[key]["value"]["text"] for key in receipts
                if receipts[key]["tool"] == "propose" and receipts[key]["value"]["kind"] == "ethics_text"}
    if set(output["proposals"]) != set(proposed):
        problems.append("proposals: include every actual ethics_text proposal ID from the tool results.")
    for field in sorted(missing):
        if not any(wording in DRAFTS[field] for wording in proposed.values()):
            problems.append(f"proposals: call propose for {field}, citing the checklist and copying one of its wording options.")
    if problems:
        raise validation.ReportProblems(problems)


def _clarification_items(checklist):
    return [row for row in checklist["items"] if row["field"] in WELFARE_QUESTIONS and row["status"] == "recorded"
            and row.get("clarification", "optional") != "none"]


def report_schema(schema, receipts):
    checklist = next((r["value"] for r in reversed(list(receipts.values())) if r["tool"] == "ethics_checklist"), None)
    if checklist:
        candidates = _clarification_items(checklist)
        fields = [r["field"] for r in candidates]
        clarifications = schema["properties"]["clarifications"]
        clarifications["minItems"] = sum(r.get("clarification") == "required" for r in candidates)
        clarifications["maxItems"] = len(fields)
        if fields:
            choices = clarifications["items"]["properties"]
            choices["field"] = choice(*fields)
            choices["question"] = choice(*(WELFARE_QUESTIONS[f] for f in fields))
        eligible = [r["field"] for r in checklist["items"] if r["status"] in {"missing", "review"}] + fields
        if eligible:
            schema["properties"]["priorities"]["items"]["enum"] = list(dict.fromkeys(eligible))
    return schema


def make_spec():
    return runtime.AgentSpec("ethics_officer", "1",
        "Review the saved study and its outstanding ethics and reporting items. Call ethics_checklist. Prioritise the "
        "most consequential outstanding items using their exact field names. Read the actual recorded humane-endpoint and "
        "replacement, reduction and refinement plans. If a recorded plan lacks a relevant criterion, rationale or "
        "responsible role, include its field, a verbatim source quote and the corresponding review question in clarifications. "
        "Include required clarifications, assess optional ones, and omit fields marked none. Only the drafts list "
        "contains fields that accept proposals. For every draft field, use "
        "propose with kind ethics_text, its field and one exact wording option from the checklist, citing that receipt. "
        "You can request all proposals together. Keep brackets for the researcher to complete. A documented field "
        "still needs institutional review. Never declare approval, waive consent, change a study, or unlock data. "
        "Return the checklist receipt and every resulting proposal ID.",
        ("ethics_checklist", "propose"), RESULT, validate_output=validate_output, synthesis_schema=report_schema)
