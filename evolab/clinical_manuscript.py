"""Language for chart-review manuscripts, built from verified aggregate analysis."""

from . import clinical_design, manuscript_text as text


OUTLINES = {
    "introduction": ("Summarize the published evidence for the chart-review question.",
                     "Identify the uncertainty and connect it to the locked study objective."),
    "discussion": ("Describe the main association and its uncertainty.",
                   "Compare only with studies that assessed comparable patients, outcomes and follow-up.",
                   "Discuss retrospective ascertainment, generalisability, residual confounding and missing records."),
}


def _fields(protocol, details):
    return " ".join(f"{label} — {protocol[field].rstrip('. ')}." for field, label in details if protocol.get(field))


def attestation_paragraph(analysis):
    receipt = analysis.get("attestation")
    if not receipt:
        return ""
    return f'Researcher attestation recorded {receipt["time"]} for the locked protocol. “{receipt["text"]}”'


def methods(version, previous_versions, software, analysis, *, post_data_changes=()):
    protocol = version["protocol"]
    outcome_selected = version.get("analysis_plan", {}).get("sampling") == "outcome_selected"
    sampling = "The protocol specifies selecting records by outcome." if outcome_selected else "The protocol defines a retrospective cohort."
    quantitative = [f"{field['label']} ({field['unit'] or field['type']})" for field in version.get("collection_fields", ())]
    exposure = f"Exposure ({protocol['exposed_label']})" if protocol.get("exposed_label") else "Exposure"
    comparison_group = (f"Comparison group ({protocol['comparison_label']})"
                        if protocol.get("comparison_label") else "Comparison group")
    methods_report = [
        "Study design. This is a retrospective review of patient records. " + sampling,
        f"Setting and dates. The locked study period was {protocol['study_start']} to {protocol['study_end']}. "
        "Add the study site or sites and the source of eligible records before submission.",
        "Participants. " + _fields(protocol, (("inclusion", "Eligibility"), ("exclusion", "Reasons for exclusion"))),
        "Variables. " + _fields(protocol, (("exposure", exposure), ("comparison", comparison_group),
                                          ("outcome", "Primary outcome"), ("confounders", "Potential confounders"))),
        "Data sources and measurement. " + _fields(protocol, (("outcome_window", "Outcome assessment window"),)) +
        " Document how chart abstraction and outcome definitions were checked.",
        "Potential sources of bias. Retrospective ascertainment may vary across records. Describe measures used to reduce selection and measurement bias.",
        "Study size. " + ("The protocol includes a sample-size calculation. Report its assumptions when interpreting the estimates."
                          if version.get("power") else "The protocol did not record a sample-size calculation."),
        "Quantitative variables. " + ("The locked case form specified " + ", ".join(quantitative) + "." if quantitative else
                                     "Report the scale used for numeric fields and any categories defined in the case form."),
        "Statistical methods. " + _fields(protocol, (("primary_analysis", "Primary analysis"),
                                                   ("secondary_analyses", "Secondary analyses"),
                                                   ("missing_data", "Missing-data plan"))),
        "Ethics. " + _fields(protocol, (("ethics_status", "Review status"), ("ethics_committee", "Committee"),
                                       ("ethics_approval", "Approval or waiver reference"), ("ethics_date", "Approval date"),
                                       ("consent_status", "Consent status"), ("consent_waiver", "Waiver details"))),
    ]
    if analysis and analysis["data_kind"] == "real":
        comparison = analysis.get("comparison", {})
        adjusted = comparison.get("adjusted") or {}
        terms = [comparison.get("test", {}).get("method"),
                 adjusted.get("method") if text._number(adjusted.get("estimate")) else None,
                 *(item.get("method") for item in analysis.get("paired", ()) if text._number(item.get("estimate")))]
        if any(item.get("method") == "Wilson score interval" for item in analysis.get("incidence", {}).values()):
            terms.insert(0, "Wilson score intervals for observed group event proportions")
        terms = list(dict.fromkeys(term for term in terms if term))
        if terms:
            methods_report.insert(-1, "The saved analysis used " + ", ".join(terms) + ".")
        if text._number(adjusted.get("estimate")) and adjusted.get("confounders"):
            labels = ", ".join(item["label"] for item in adjusted["confounders"])
            methods_report.insert(-1, f"The logistic model adjusted for {labels} in {adjusted['n']} complete records.")
        if receipt := attestation_paragraph(analysis):
            methods_report.append(receipt)
    amendments = [item for item in previous_versions if item.get("reason")]
    if amendments:
        methods_report.extend(f"Protocol amendment {item['version']}. {text._deviation_reason(item['reason'])}."
                              for item in amendments)
    methods_report.extend(text.post_data_disclosures(post_data_changes))
    if software:
        methods_report.append("Analysis software. " + ", ".join(f"{name} {value}" for name, value in software.items()) + ".")
    return methods_report


def checklist(version, analysis):
    items = clinical_design._checklist(version["protocol"], version.get("power"))
    if analysis["data_kind"] == "real" and analysis.get("flow"):
        items[-1] = {"item": "Results and participant flow", "status": "available",
                     "detail": "The saved analysis includes aggregate participant flow. Verify exclusions and missing data in the report."}
    return [*items, {"item": "Sources and setting", "status": "pending",
                     "detail": "Confirm which sites and records contributed data and describe how measurements were checked."}]


def publication_review(version, analysis):
    if analysis["data_kind"] != "real":
        return "reject", "Publication files require an analysis of observed chart-review data."
    test = analysis.get("comparison", {}).get("test", {})
    estimable = text._number(test.get("p")) or (test.get("protected") and test.get("p_band"))
    if analysis.get("reviewer", {}).get("verdict") == "reject" or not estimable:
        return "reject", "Publication files require a checked between-group analysis with an estimable comparison."
    if not clinical_design.observed_allowed(version) or not analysis.get("attestation"):
        return "reject", "Record the ethics approval or waiver and attest before preparing publication files."
    return "accept with caveats", "Review the observational limitations, model checks and STROBE checklist before sharing publication files."


def figure_plan(analysis):
    if analysis.get("data_kind") != "real":
        return []
    from . import clinical_figures

    return clinical_figures.available(analysis)


def _display_groups(analysis, group):
    return analysis.get("group_labels", {}).get(group, group.replace("_", " ").capitalize())


def _interval(item, *, percentage=False, unbounded=None):
    bounds = item.get("interval")
    if not bounds:
        return ""
    level = item.get("confidence_level")
    label = f"{text._format(level)}% confidence interval" if text._number(level) else "confidence interval"
    formatted = []
    for position, bound in zip(("lower", "upper"), bounds, strict=True):
        if text._number(bound):
            formatted.append(text._format(bound * 100 if percentage else bound) + ("%" if percentage else ""))
        elif unbounded and unbounded.get(position):
            formatted.append("unbounded")
        else:
            return ""
    return f" ({label} {' to '.join(formatted)})"


def _estimate(label, item):
    if not item:
        return ""
    value = item.get("estimate")
    unbounded = item.get("unbounded") or {}
    if text._number(value):
        value = text._format(value)
    elif unbounded.get("estimate"):
        value = "unbounded"
    else:
        return ""
    paragraph = f"{label} was {value}" + _interval(item, unbounded=unbounded)
    if item.get("method"):
        paragraph += f" using {item['method']}"
    if text._number(item.get("p")):
        paragraph += f" (p = {item['p']!r})"
    return paragraph + "."


def _incidence(analysis):
    paragraphs = []
    for group, item in analysis.get("incidence", {}).items():
        events, total = item.get("events"), item.get("total")
        if not all(type(value) is int for value in (events, total)) or total <= 0:
            continue
        paragraph = f"{_display_groups(analysis, group)} had {events} events among {total} analysed records"
        rate = item.get("rate")
        if text._number(rate):
            paragraph += f", an observed event proportion of {text._format(rate * 100)}%" + _interval(item, percentage=True)
        paragraphs.append(paragraph + ".")
    return paragraphs


def protected_results(analysis):
    """Instructions for completing an author's own copy from the exact Analyse view."""
    if analysis["data_kind"] != "real":
        return []
    slots = []

    def add(label, result, fields, *, paired=False):
        if not result or not result.get("protected"):
            return
        summary = label + "."
        if direction := result.get("direction"):
            summary += f" The observed direction was {direction}."
        if band := result.get("p_band"):
            kind = "Holm-adjusted p-value band" if paired else "p-value band"
            summary += f" The {kind} was {band}."
        marker = f"[AUTHOR TO COMPLETE IN LOCAL COPY — {label}. Enter {fields} from the exact Analyse tab.]"
        slots.append({"label": label, "marker": marker, "summary": summary})

    comparison = analysis["comparison"]
    groups = f"{_display_groups(analysis, 'exposed')} relative to {_display_groups(analysis, 'comparison')}"
    ratios = "the estimable odds ratio and risk ratio" if not analysis.get("incidence_notice") else "the estimable odds ratio"
    add(f"Primary outcome comparison ({groups})", comparison["test"], ratios + ", confidence intervals and p-value")
    add(f"Adjusted outcome comparison ({groups})", comparison["adjusted"], "the estimable adjusted odds ratio, confidence interval and p-value")
    for row in analysis.get("paired", ()):
        label = f"Paired change from {row['baseline_label']} to {row['followup_label']} in {_display_groups(analysis, row['group'])}"
        add(label, row, "the estimable change, confidence interval and Holm-adjusted p-value", paired=True)
    for group, curve in (analysis.get("survival") or {}).get("groups", {}).items():
        add(f"Event-free probability in {_display_groups(analysis, group)}", curve, "the estimable probability at the planned follow-up")
    return slots


def _results(analysis, group_rates):
    paragraphs = []
    flow = analysis.get("flow", {})
    if type(flow.get("included")) is int:
        paragraphs.append(f"The saved dataset included {flow['included']} chart-review records after import validation.")
    paragraphs.extend(group_rates)
    if analysis.get("incidence_notice"):
        paragraphs.append(analysis["incidence_notice"])
    comparison = analysis.get("comparison", {})
    for label, key in (("The unadjusted risk ratio", "risk_ratio"), ("The unadjusted odds ratio", "odds_ratio"),
                       ("The adjusted odds ratio", "adjusted")):
        if paragraph := _estimate(label, comparison.get(key)):
            paragraphs.append(paragraph)
    test = comparison.get("test", {})
    if test.get("method") and text._number(test.get("p")):
        paragraphs.append(f"The between-group comparison used {test['method']} (p = {test['p']!r}).")
    adjusted = comparison.get("adjusted") or {}
    if adjusted.get("reason") and adjusted.get("confounders"):
        paragraphs.append("Adjusted analysis. " + adjusted["reason"])
    for item in analysis.get("paired", ()):
        if not text._number(item.get("estimate")):
            continue
        group = _display_groups(analysis, item["group"])
        unit = f" {item['unit']}" if item.get("unit") else ""
        label = item.get("effect", "Within-patient change")
        paragraph = (f"{label} in {group} from {item['baseline_label']} to {item['followup_label']} was "
                     f"{text._format(item['estimate'])}{unit} (n = {item['n']})" + _interval(item))
        if text._number(item.get("p_adjusted")):
            paragraph += f" (Holm-adjusted p = {item['p_adjusted']!r})"
        paragraphs.append(paragraph + ".")
    return paragraphs


def draft_text(version, analysis, records, rows, previous_versions, software, *, post_data_changes=()):
    findings = list(text._paper_findings(rows, records))
    introduction = text.introduction(findings)
    introduction.append("This chart review examined the exposure, outcome and follow-up defined in the locked protocol.")
    discussion = [
        "Retrospective records may differ in how exposures and outcomes were documented. Interpret estimates as observational associations.",
        "If recruitment was limited to one centre, the patient mix and referral patterns may limit generalisability.",
        "Residual confounding can remain after adjustment, especially for factors that were unrecorded or measured imprecisely.",
        "Missing or incomplete records can affect which charts enter each analysis and can bias the estimates.",
    ]
    for record in analysis.get("literature", {}).get("records", ()):
        pmid = record.get("pmid")
        if pmid not in records or not text._number(record.get("rate")):
            continue
        paragraph = (f"The included publication reported {record['events']} events among {record['total']} records, "
                     f"an estimated rate of {text._format(record['rate'] * 100)}% [PMID {pmid}].")
        if analysis["data_kind"] == "real" and record.get("verified_match") and record.get("relationship"):
            paragraph += " " + record["relationship"].rstrip(".") + ". Interval overlap does not establish equivalence."
        else:
            paragraph += " Check that the group definition, outcome and follow-up match before interpreting any differences."
        discussion.append(paragraph)
        discussion.extend(record.get("caveats") or [])
    discussion.extend(item["message"] for item in analysis.get("reviewer", {}).get("findings", ()) if item.get("message"))
    observed = analysis["data_kind"] == "real"
    group_rates = _incidence(analysis) if observed else []
    results = [text.PRACTICE_RESULTS]
    abstract = [text.PRACTICE_ABSTRACT]
    if observed:
        outcome = analysis["outcome"].rstrip(". ")
        slots = protected_results(analysis)
        findings = _results(analysis, group_rates)
        unavailable = "The saved chart-review analysis did not provide an estimable event proportion."
        results = findings + [slot["summary"] + " " + slot["marker"] for slot in slots] or [unavailable]
        overview = group_rates or ([slots[0]["summary"]] if analysis["comparison"]["test"].get("protected") else findings[:1])
        abstract = [f"A retrospective chart review assessed the primary outcome, {outcome}. " +
                    " ".join(overview or [unavailable]) +
                    " These observational estimates should be interpreted in light of missing data and residual confounding."]
    return {
        "figures": (["The figures summarise participant flow and estimates from the locked analysis."]
                    if figure_plan(analysis) else [text.PRACTICE_FIGURES if analysis["data_kind"] != "real" else
                                                  "The saved analysis has no chart-review figure."]),
        "results": results,
        "methods": methods(version, previous_versions, software, analysis, post_data_changes=post_data_changes),
        "introduction": introduction,
        "discussion": discussion,
        "abstract": abstract,
        "references": [],
    }


def check_result_numbers(paragraph, analysis):
    if analysis["data_kind"] != "real":
        text.check_numbers(paragraph, set(), set(), set())
        return
    incidence = list(analysis.get("incidence", {}).values())
    flow = analysis.get("flow", {})
    comparison = analysis.get("comparison", {})
    paired = analysis.get("paired", ())
    items = [*incidence, *(item for item in (comparison.get("risk_ratio"), comparison.get("odds_ratio"),
                                           comparison.get("adjusted"), comparison.get("test")) if item), *paired]
    numeric = [item.get(key) for item in items for key in ("events", "total", "n", "estimate", "confidence_level", "p", "p_adjusted")]
    numeric.extend(bound for item in items for bound in (item.get("interval") or ()))
    numeric.append(flow.get("included"))
    proportions = [value for item in incidence for value in (item.get("rate"), *(item.get("interval") or ()))
                   if text._number(value)]
    allowed = {text._normal_number(variant) for value in [*numeric, *proportions, *(v * 100 for v in proportions)] if text._number(value)
               for variant in (value, text._format(value))}
    labels = [analysis["outcome"], *analysis.get("group_labels", {}).values(),
              *(item[key] for item in paired for key in ("baseline_label", "followup_label")),
              *(item["unit"] for item in paired if item.get("unit"))]
    allowed.update(text._normal_number(value) for label in labels for value in text._numbers(label))
    probabilities = {text._normal_number(variant) for item in items for key in ("p", "p_adjusted")
                     if text._number(value := item.get(key)) for variant in (value, text._format(value))}
    counts = {item[key] for item in items for key in ("total", "n") if type(item.get(key)) is int}
    # A reported inequality authorizes that band only. Its bound is not an exact p-value or effect.
    bands = {item["p_band"] for item in items if item.get("protected") and item.get("p_band")}
    if bands:
        paragraph = text.P_VALUE.sub(lambda match: " " if match.group().strip() in bands else match.group(), paragraph)
    text.check_numbers(paragraph, allowed, probabilities, counts)
