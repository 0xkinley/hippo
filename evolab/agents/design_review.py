"""Source-bound statistical and pre-mortem reviews of the saved study plan."""
import re

from .. import brief_design, clinical_design, experiment_design, study_types
from . import runtime, validation, verified_power
from .contracts import FREE_OBJECT, RECEIPTS, USER, _tool, array, choice, obj, text


STAT_NAME = "statistician"
DEVIL_NAME = "devils_advocate"
SEVERITIES = ("high", "moderate", "low")
# These are candidate concerns. The critical ones require the explicit corroborating
# field checks below before an agent can promote them to a pre-lock decision.
CODES = ("blinding", "allocation", "repeated_measures", "cage_confounding", "factorial_contrast",
         "primary_endpoint", "multiplicity", "animal_numbers", "immortal_time", "selection_on_outcome",
         "confounding", "measurement_timing", "survivorship", "alternative_explanation",
         "null_interpretation", "missing_data", "operational_definition")
LARGE_ANIMAL_TOTAL = 100  # Display threshold for planning review, not an ethics limit.
ISSUE = obj({"code": choice(*CODES), "severity": choice(*SEVERITIES), "field": text(64, 1),
             "quote": text(1000), "observation": text(400, 1), "fix": text(400, 1), "receipts": RECEIPTS})
BASE = {"headline": text(350, 1), "issues": array(ISSUE, 16), "receipts": RECEIPTS}
LAB_FIELDS = ("primary_outcome", "question", "layout", "experimental_unit", "randomisation", "blinding",
              "exclusions", "reference_control", "strategy", "factorial_contrast")
CLINICAL_FIELDS = ("inclusion", "exclusion", "exposure", "comparison", "outcome", "outcome_window",
                   "confounders", "primary_analysis", "secondary_analyses", "missing_data")


def selected(project):
    clinical = project["study_type"] == study_types.CLINICAL
    state = clinical_design._verified(project) if clinical else experiment_design._verified(project)
    current = state.get("draft") or (state["versions"][-1] if state["versions"] else {})
    key = "protocol" if clinical else "design"
    document = current.get(key, {} if clinical else current)
    return clinical, current, document


def _plain(value):
    return " ".join(str(value or "").split())[:1000]


def _primary(design):
    return next((row for row in design.get("analysis_plan", []) if row.get("role") == "primary"), {})


def _lab_fields(design):
    fields = {k: _plain(design.get(k)) for k in LAB_FIELDS}
    plan = _primary(design)
    fields["primary_method"] = _plain(plan.get("method_id") or plan.get("test"))
    fields["primary_comparison"] = _plain(plan.get("comparison"))
    fields["assessment_time"] = _plain(plan.get("assessment_time"))
    fields["secondary_outcomes"] = _plain(", ".join(design.get("secondary_outcomes", [])))
    fields["secondary_corrections"] = _plain(" / ".join(dict.fromkeys(
        row.get("multiplicity", "") for row in design.get("analysis_plan", []) if row.get("role") == "secondary")))
    fields["time_points"] = _plain(" / ".join(design.get("time_points", [])))
    fields["arms"] = _plain(" / ".join(arm.get("name", "") for arm in design.get("arms", [])))
    return fields


def _clinical_fields(current, protocol, project):
    fields = {k: _plain(protocol.get(k)) for k in CLINICAL_FIELDS}
    plan = current.get("analysis_plan") or {}
    fields.update(question=_plain(project.get("question")), primary_test=_plain(plan.get("comparison_test") or "auto"),
                  paired_test=_plain(plan.get("paired_test") or "paired_t"),
                  confounder_adjustment="selected" if plan.get("adjust") else "not selected", sampling=_plain(plan.get("sampling") or "cohort"),
                  time_to_event="planned" if current.get("time_to_event") else "not selected")
    return fields


def _absent(value):
    return value.casefold().strip(" .") in {"", "none", "no", "unknown", "unspecified", "tbd", "not planned"}


def _lab_checks(design, fields, note):
    blind = fields["blinding"].casefold()
    if _absent(blind) or re.search(r"\b(?:unblinded|not blinded|no blinding|without blinding|knew (?:group|treatment) assignment)\b", blind):
        if not re.search(r"(?:assessors?|scorers?|readers?).{0,18}(?<!not )\b(?:masked|blinded)\b", blind):
            note("blinding", "high", "blinding", "Specify who codes treatment and how outcome assessors remain blinded.")
    allocation = fields["randomisation"].casefold()
    if (_absent(allocation) or re.search(r"\b(?:no randomi[sz]ation|not randomi[sz]ed|assigned by convenience)\b", allocation)):
        note("allocation", "high", "randomisation", "Prespecify the allocation sequence and who conceals it.")
    unit = fields["experimental_unit"].casefold()
    if verified_power.cluster_allocated(allocation) and re.search(r"\b(?:individual|mouse|mice|animal)\b", unit):
        note("cage_confounding", "high", "randomisation",
             "Use independently allocated cages or litters as replicates and account for animals nested within them.")
    timing = fields["question"].casefold()
    change_question = bool(re.search(r"change from baseline|group.by.(?:time|visit)|over time|trajector|within.animal change", timing))
    method = fields["primary_method"].casefold()
    handles_pairs = re.search(r"\b(?:mixed|paired|within|change[ -]scores?)\b", method.replace("_", " "))
    if len(design.get("time_points", [])) > 1 and (design.get("layout") == "repeated" or change_question) and not handles_pairs:
        note("repeated_measures", "high", "primary_method",
             "Prespecify a within-animal change contrast or a mixed model with animal-level correlation for the primary question.")
    if design.get("layout") == "factorial_2x2" and (not method or not any(k in method for k in ("factorial", "two-way", "two way"))):
        note("factorial_contrast", "high", "primary_method", "Fit the factorial model and prespecify the main effect or interaction contrast.")
    if not fields["primary_outcome"]:
        note("primary_endpoint", "high", "primary_outcome", "Choose the primary endpoint and its measurement scale before analysis.")
    if fields["secondary_outcomes"] and (_absent(fields["secondary_corrections"]) or
            re.search(r"unadjusted|no correction", fields["secondary_corrections"], re.I)):
        note("multiplicity", "moderate", "secondary_corrections",
             "Define the family of secondary comparisons and a multiplicity correction, or label them exploratory.")
    if not fields["time_points"]:
        note("measurement_timing", "moderate", "time_points", "Prespecify when the primary outcome will be measured.")
    if _absent(unit):
        note("cage_confounding", "moderate", "experimental_unit", "Identify the independently allocated unit before counting replicates.")


def _clinical_checks(fields, note):
    exposure, window, analysis, inclusion = (fields[k].casefold() for k in ("exposure", "outcome_window", "primary_analysis", "inclusion"))
    post_index = re.search(r"\b(?:after|following|during) (?:the |index |hospital )*(?:admission|hospitali[sz]ation|follow.up)"
                           r"|\b(?:after|during) (?:the )?(?:start of )?follow.up", exposure)
    index_start = re.search(r"(?:from|at|since|after|following|starting (?:at|on)) (?:(?:the |hospital |index )*)(?:admission|baseline|entry|enrolment)|within .{0,25} of (?:the )?(?:index )?admission", window)
    protected = re.search(r"landmark|time.(?:dependent|varying)|delayed entry|start.stop", analysis + " " + window)
    if post_index and index_start and not protected:
        note("immortal_time", "high", "exposure",
             "Align eligibility, exposure assignment and time zero, or prespecify a landmark or time-varying exposure analysis.",
             observation="Follow-up begins before exposure status is established. An early outcome can prevent a participant from qualifying as exposed.")
    risk_estimate = re.search(r"\b(?:risk ratio|incidence|absolute risk|relative risk)\b", analysis)
    selected = re.search(r"\bonly\b.{0,65}(?:who|with|experienc|develop|transfer|event|died)|"
                         r"select(?:ed|ion)? (?:on|by) (?:the )?outcome|condition(?:ed)? on (?:the )?outcome", inclusion)
    words = set(re.findall(r"[a-z]{4,}", fields["outcome"].casefold())) - {"after", "within", "during", "patient", "patients", "measured", "medical", "study",
             "index", "admission", "baseline", "recorded", "documented", "follow", "period", "adult", "adults", "hospital", "days", "weeks"}
    overlaps = any(w[:6] in inclusion for w in words)
    pre_outcome = re.search(r"at risk (?:of|for)|followed for|monitored for|eligible for|may (?:need|require)|evaluated for", inclusion)
    if ((selected and not pre_outcome and (overlaps or "outcome" in inclusion) and fields["sampling"] == "cohort")
            or (fields["sampling"] == "outcome_selected" and risk_estimate)):
        note("selection_on_outcome", "high", "inclusion" if selected else "primary_analysis",
             "Define eligibility independently of subsequent outcomes, or specify outcome-based sampling and an appropriate odds comparison.")
    survivor_only = re.search(r"\b(?:only|must|restricted to).{0,35}surviv(?:ed|ors?|ing)\b", inclusion)
    if survivor_only and re.search(r"discharge|after (?:admission|enrolment)|follow.up|at least|days|weeks", inclusion):
        note("survivorship", "high", "inclusion", "Include the eligible index cohort and account for early deaths and competing events.")
    if not fields["outcome"]:
        note("primary_endpoint", "high", "outcome", "Define the primary endpoint and how it is ascertained.")
    if not window:
        note("measurement_timing", "moderate", "outcome_window", "Define time zero, the assessment window and censoring.")
    if _absent(fields["confounders"]):
        note("confounding", "moderate", "confounders", "Identify baseline confounders and specify how they will be measured and adjusted.")
    if _absent(fields["missing_data"]):
        note("missing_data", "moderate", "missing_data", "Specify how missing outcomes and covariates will be handled.")


def inspect_design(ctx, _):
    clinical, current, document = selected(ctx.project)
    fields = _clinical_fields(current, document, ctx.project) if clinical else _lab_fields(document)
    if not document:
        raise ValueError("Save a design or protocol before requesting a pre-lock review.")
    version = brief_design.recorded_version(ctx.project, current.get("brief_fingerprint") or document.get("brief_fingerprint"))
    brief_fields = {}
    if version:
        inputs = brief_design.prefill(version, ctx.project["study_type"])
        notes = inputs["notes"]
        brief_fields["brief_meaningful_difference"] = inputs["power_target"]
        for field, key in (("brief_pitfalls", "known_pitfalls"), ("brief_power_target", "power"),
                           ("brief_approval_requirements", "approvals")):
            if notes.get(key):
                fields[field] = _plain(notes[key])
    checks = []
    def note(code, severity, field, fix, observation=None):
        check = {"code": code, "severity": severity, "field": field, "quote": fields[field], "fix": fix}
        if observation:
            check["observation"] = observation
        checks.append(check)
    if clinical:
        _clinical_checks(fields, note)
    else:
        _lab_checks(document, fields, note)
        n = document.get("n_per_group")
        if type(n) is int and n > 0:
            units = n * len(document.get("arms", []))
            if verified_power.individual_animals(document):
                fields["animal_total"] = str(units)
            else:
                fields["planned_experimental_units"] = str(units)
                fields["headcount_note"] = "Confirm the number of animals separately from the experimental units."
            if "animal_total" in fields and units >= LARGE_ANIMAL_TOTAL:
                note("animal_numbers", "moderate", "animal_total",
                     "Review the total with the investigator and compare powered reduction options before enrolment.")
    return {"kind": "clinical" if clinical else "lab", "fields": fields, "checks": checks, **brief_fields,
            "review_topics": (["confounding", "survivorship", "selection", "timing", "alternative explanation", "null interpretation"]
                              if clinical else ["allocation", "blinding", "clustering", "timing", "alternative explanation", "null interpretation"])}


def _check(output, receipts, statistician):
    if not isinstance(output, dict):
        return  # The shared validator reports malformed containers.
    problems = []
    refs = output.get("receipts")
    selected = [receipts[key] for key in refs if isinstance(key, str) and key in receipts] if isinstance(refs, list) else []
    designs = [r for r in selected if r["tool"] == "inspect_study_design"]
    design = designs[0] if len(designs) == 1 else None
    if design is None:
        problems.append("receipts: cite exactly one saved design inspection.")
    fields = design["value"]["fields"] if design else {}
    required = {row["code"]: row for row in design["value"]["checks"]} if design else {}
    issues = output.get("issues")
    seen, last = set(), -1
    for index, issue in enumerate(issues if isinstance(issues, list) else [], 1):
        if not isinstance(issue, dict):
            continue
        loc = f"issues {index}"
        code, severity, field, quote = (issue.get(k) for k in ("code", "severity", "field", "quote"))
        if severity in SEVERITIES:
            rank = SEVERITIES.index(severity)
            if rank < last:
                problems.append(f"{loc}.severity: Rank issues highest severity first.")
            last = rank
        code = code if isinstance(code, str) else None
        if code and code in seen:
            problems.append(f"{loc}.code: use a distinct issue code.")
        if code:
            seen.add(code)
        if design:
            if issue.get("receipts") != [design["id"]]:
                problems.append(f"{loc}.receipts: cite the design inspection {design['id']}.")
            if not isinstance(field, str) or field not in fields:
                problems.append(f"{loc}.field: select a real design field.")
            elif isinstance(quote, str):
                value = fields[field]
                if (value and (not quote.strip() or quote not in value)) or (not value and quote):
                    problems.append(f"{loc}.quote: copy the exact field text or cite its recorded absence.")
            check = required.get(code)
            if check:
                for key in ("field", "severity"):
                    if issue.get(key) != check[key]:
                        problems.append(f"{loc}.{key}: the design check requires {check[key]}.")
            elif severity == "high":
                problems.append(f"{loc}.severity: high severity requires a corroborated design check.")
        # Direct callers get the same report-wide number guard as the runtime. The
        # exact quote, field and recommendation still have their own source checks.
        for key in ("quote", "observation", "fix"):
            try:
                validation.check_numbers(issue.get(key, ""), selected)
            except validation.ReportProblems as exc:
                problems.extend(f"{loc}.{key}: {reason}" for reason in exc.problems)
    for code in sorted(required.keys() - seen):
        problems.append(f"issues: Include the documented {code} design issue.")
    if statistician:
        if "animal_numbers" in required and isinstance(output.get("headline"), str) and not re.search(
                r"(?<!\d)" + re.escape(fields["animal_total"]) + r"(?!\d)", output["headline"]):
            problems.append("headline: flag the planned animal total from the design.")
        powers = [r for r in selected if r["tool"] == "verified_design_power"]
        if len(powers) != 1:
            problems.append("receipts: cite exactly one verified power calculation.")
        else:
            power = powers[0]["value"]
            for key, source_key in (("power_status", "status"), ("reductions", "reductions"), ("sensitivity", "sensitivity")):
                if output.get(key) != power[source_key]:
                    problems.append(f"{key}: copy the verified {source_key} from {powers[0]['id']}.")
    if problems:
        raise validation.ReportProblems(problems)


def _check_stat(output, receipts):
    _check(output, receipts, True)


def _check_advocate(output, receipts):
    _check(output, receipts, False)


def _ground_stat_observations(output, receipts):
    """Use the inspection's explanation when a matched finding introduces an unsupported quantity."""
    for issue in output["issues"]:
        if len(issue["receipts"]) != 1 or issue["receipts"][0] not in output["receipts"]:
            continue
        inspection = receipts.get(issue["receipts"][0])
        if not inspection or inspection["tool"] != "inspect_study_design":
            continue
        for check in inspection["value"]["checks"]:
            if check.get("observation") and all(issue[k] == check[k] for k in ("code", "severity", "field", "quote")):
                try:
                    validation.check_numbers(issue["observation"], [inspection])
                except validation.ReportProblems:
                    issue["observation"] = check["observation"]
                break
    return output


STATISTICIAN = runtime.AgentSpec(STAT_NAME, "1",
    "Review the saved question, primary analysis, allocation unit, repeated outcomes, factorial contrasts, multiplicity and animal count. "
    "Inspect the study design and call verified_design_power. Rank all observed checks by severity, including the exact field, quote and a concrete fix. "
    "Report major animal totals prominently. Suggest valid reductions using only the tool's exact scenarios and new sample sizes. "
    "Copy its status, sensitivity and reductions. Use the inspection's observation when provided. Keep thresholds and their "
    "qualifiers together as written in the plan. Consider the study brief's recorded pitfalls and meaningful difference when present. "
    "The brief's difference is a planning target. If evidence is unavailable explain what is missing. Never compute statistics.",
    ("inspect_study_design", "verified_design_power"),
    obj({**BASE, "power_status": verified_power.STATUS, "sensitivity": verified_power.SENSITIVITY, "reductions": verified_power.REDUCTIONS}),
    canonical_output=_ground_stat_observations, validate_output=_check_stat)
ADVOCATE = runtime.AgentSpec(DEVIL_NAME, "1",
    "Assume this study failed or its findings are uninterpretable. Inspect its saved design. Rank specific risks, considering confounding, "
    "allocation and blinding, timing, survivorship, selection on outcome, alternative explanations and interpretation of a null result. "
    "Give each issue a distinct code, severity, exact field name and supporting quote (empty only for missing fields), concrete observation and fix. "
    "Include every documented check. For additional source-supported interpretations use moderate or low severity. "
    "Consider the study brief's recorded pitfalls when present. Do not infer that an unspecified practice definitely occurred. "
    "Cite the design receipt for each issue.",
    ("inspect_study_design",), obj(BASE), model_tier="strong", validate_output=_check_advocate)


def tool_definitions():
    target = obj({"value": {"type": ["number", "null"]}, "unit": text(80), "unknown": {"type": "boolean"}})
    return (_tool("inspect_study_design", "Inspect saved analysis, sampling, allocation, bias safeguards and calculated planned enrolment.",
                  {}, obj({"kind": text(), "fields": FREE_OBJECT, "checks": array(FREE_OBJECT, 18),
                           "review_topics": array(text(), 12), "brief_meaningful_difference": target},
                          required=["kind", "fields", "checks", "review_topics"]), inspect_design, USER, .1),
            verified_power.tool())
