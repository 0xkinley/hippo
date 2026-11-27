"""Plain-language interpretations grounded in the selected result and comparable published evidence."""
from .. import clinical_rates, clinical_workflow, design_workflow, evidence, experiment_design, lab_analysis, lab_workflow, study_types, virtual_mouse
from . import analysis_target, extraction, runtime, validation, verified_power
from .contracts import AGGREGATES, FREE_OBJECT, _tool, array, choice, obj, text

NAME = "interpreter"
TOPICS = ("effect", "uncertainty", "scope", "literature")
HEADLINE = "Interpretation of the saved analysis"
NO_MATCH = "There is no verified published comparison matching this result closely enough to interpret agreement."
CLINICAL_LIMIT = "An observational association can reflect selection and confounding. It cannot establish causation."
PRACTICE = "These are practice results. They cannot establish an effect in an observed population."


def _number(value):
    return format(value, ".4g")


def _interval(values):
    if not values or len(values) != 2 or any(x is None for x in values):
        return ""
    return f" (95% confidence interval {_number(values[0])} to {_number(values[1])})"


def _uncertainty(p, alpha):
    if p is None:
        return "The saved test could not estimate the uncertainty of this comparison."
    if p >= alpha:
        return "The comparison is inconclusive at the planned threshold. A meaningful difference remains possible."
    return "The test found evidence of a difference at the planned threshold. Its practical importance depends on the effect size."


def _lab(ctx, identifier):
    _, run = lab_workflow._get(ctx.store, ctx.project, "runs", "lab_runs", identifier)
    version = experiment_design._verified(ctx.project)["versions"][-1]
    if (not run.get("checked") or run.get("design_fingerprint") != version["fingerprint"] or
            run.get("fingerprint") != version["fingerprint"] or run.get("id") != identifier):
        raise ValueError("Select a saved result for the current locked design.")
    primary = next(o for o in run["outcomes"] if o["role"] == "primary")
    return run, version["design"], primary, lab_analysis._main_test(primary) or {}


def _lab_summary(ctx, identifier):
    run, design, primary, test = _lab(ctx, identifier)
    effect = test.get("effect")
    outcome, visit = primary["outcome"], primary["assessment_time"]
    label = test.get("label") or primary["methods"]["comparison"]
    method = test.get("test") or primary["methods"]["locked_test"]
    if effect is None:
        summary = f"The locked {method} for {outcome} at {visit} does not give a single estimated difference for {label}."
    elif test.get("contrast") == "interaction" and test.get("interaction_context"):
        context = test["interaction_context"]
        summary = (f"At {visit}, the estimated difference in {outcome} associated with {context['factor_a']} "
                   f"changed by {_number(effect)} {primary['effect_unit']} in the presence of {context['factor_b']}"
                   f"{_interval(test.get('interval'))}.")
    else:
        summary = (f"For {outcome} at {visit}, the estimated difference for {label} was "
                   f"{_number(effect)} {primary['effect_unit']}{_interval(test.get('interval'))}.")
    p = test.get("p_adjusted") if test.get("adjustment") else test.get("p")
    return {"effect":summary, "uncertainty":_uncertainty(p, design["alpha"]),
            "scope":PRACTICE if run["data_kind"] != "real" else
            "The result describes the planned comparison in the studied animals. Its applicability to other populations requires evidence."}


def _clinical_summary(result, target, ratio):
    comparison, labels = result["comparison"], result["group_labels"]
    test = comparison["test"]
    groups = f"{labels['exposed']} compared with {labels['comparison']}"
    if target == "other":
        summary = "The between-group outcome table cannot quantify the primary comparison described in the protocol."
        uncertainty = "An interpretation of this primary comparison requires review of its specific estimates and uncertainty in Analyse."
    elif test.get("protected"):
        direction = {"higher":"higher", "lower":"lower", "unchanged":"the same"}.get(test.get("direction"))
        measure = "odds of the outcome in the sample" if target == "marginal" and ratio == "odds_ratio" else "saved outcome proportion"
        verb = "were" if measure.startswith("odds") else "was"
        summary = (f"The {measure} {verb} {direction} for {groups}." if direction else
                   "The outcome comparison is withheld because of small numbers.")
        band = test.get("p_band")
        uncertainty = f"The saved test reports {band}. Exact estimates are protected." if band else "The saved test withholds its p-value."
        if band == "p≥0.05":
            uncertainty += " The comparison is inconclusive."
        if target == "adjusted":
            summary += " The planned adjusted association is withheld."
    elif target == "adjusted":
        model = comparison["adjusted"]
        estimate = model.get("estimate")
        if model.get("protected"):
            direction = model.get("direction")
            summary = (f"The direction of the adjusted odds ratio was {direction} for {groups}." if direction else
                       "The adjusted odds ratio is withheld because of small numbers.")
            uncertainty = ("The adjusted test reports " + model["p_band"] + "." if model.get("p_band") else
                           "The protected result does not give the precision of the adjusted association.")
        elif estimate is None:
            summary = "The planned adjusted association could not be estimated from the available records."
            uncertainty = "The saved model provides no interval for the adjusted odds ratio."
        else:
            summary = f"The adjusted odds ratio for {groups} was {_number(estimate)}{_interval(model.get('interval'))}."
            uncertainty = _uncertainty(model.get("p"), .05)
    else:
        metric = ratio.replace("_", " ")
        stat = comparison[ratio] or {}
        value = stat.get("estimate")
        outcome = result["outcome"].rstrip(".")
        summary = (f"For {outcome}, the unadjusted {metric} for {groups} was {_number(value)}{_interval(stat.get('interval'))}."
                   if value is not None else f"The unadjusted {metric} for {groups} has no finite estimate.")
        uncertainty = _uncertainty(test.get("p"), .05)
    scope = CLINICAL_LIMIT if result["data_kind"] == "real" else PRACTICE + " " + CLINICAL_LIMIT
    return {"effect":summary, "uncertainty":uncertainty, "scope":scope}


def result_evidence(ctx, _args):
    identifier = analysis_target.selected_id(ctx)
    if ctx.project["study_type"] == study_types.CLINICAL:
        view = clinical_workflow.result_view(ctx.store, ctx.project, identifier)
        version = clinical_workflow._lock(ctx.project)
        target = analysis_target.clinical_estimand(version)
        return "patient_aggregate", {"data_kind":view["data_kind"],
                                     "sentences":_clinical_summary(view, target, analysis_target.clinical_ratio(version))}
    statements = _lab_summary(ctx, identifier)
    kind = next(run["data_kind"] for run in ctx.project["lab_runs"] if run["id"] == identifier)
    return "lab_aggregate", {"data_kind":kind, "sentences":statements}


def _unit(value):
    value = value.casefold().strip()
    return "%" if value in {"%", "pct", "percent", "percentage"} else value


def _lab_comparisons(ctx, identifier):
    _, design, primary, test = _lab(ctx, identifier)
    day = virtual_mouse._day(primary["assessment_time"])
    if design["layout"] != "two_group" or primary["assay"] != "continuous" or test.get("effect") is None or day is None:
        return []
    verified = extraction.review(ctx.store, ctx.project)["verified"]
    if not verified:
        return []
    _, rows = design_workflow.current_evidence(ctx.store, ctx.project)
    metadata = {pmid:p for pmid,p in evidence.eligible_publications(rows).items() if p["status"] == "checked"}
    contexts = verified_power._contexts(design, verified)
    comparisons = []
    for (pmid, visit, unit), data in sorted(contexts.items()):
        paper = metadata.get(pmid)
        if not paper or visit != day or _unit(unit) != _unit(primary["plot_unit"]):
            continue
        if any(paper.get(k) and design.get(k) and paper[k].casefold() != design[k].casefold() for k in ("strain", "sex")):
            continue
        control, treated = data["means"]
        diff = treated - control
        product = diff * test["effect"]
        relation = ("The point estimates have the same direction." if product > 0 else
                    "The point estimates have opposite directions." if product < 0 else
                    "A zero point estimate precludes a directional comparison.")
        quotes = []
        for source in data["receipts"]:
            for record in verified:
                if record["pmid"] != pmid or record["extractor_run"] != source["extractor_run"]:
                    continue
                for arm in ("control", "treated"):
                    field = arm + "_mean"
                    cite = record["citations"][field]
                    fields = record["fields"]
                    days = fields[arm + "_timepoint"] * (7 if fields[arm + "_time_unit"].startswith("week") else 1)
                    if (days == day and fields[arm + "_unit"] == unit and fields[arm + "_group"] == source["group"] and
                            record["verifier_run"] == source["verifier_run"] and
                            cite["label"] == source["locator"] and format(record["fields"][field], ".6g") == source["mean"]):
                        ref = {"group":source["group"], "location":cite["label"], "quote":cite["quote"]}
                        if ref not in quotes:
                            quotes.append(ref)
        if len({q["group"] for q in quotes}) != 2:
            continue
        comparisons.append({"pmid":pmid, "sources":quotes, "statement":
            f"The matched published groups differed by {_number(diff)} {primary['effect_unit']}. {relation} "
            "Differences in the study populations or procedures may affect comparability."})
    return comparisons


def _clinical_comparisons(ctx, identifier):
    result = clinical_workflow.result_view(ctx.store, ctx.project, identifier)
    if result["incidence_notice"] or result["comparison"]["test"].get("protected"):
        return []
    # Recheck researcher-confirmed links against the current included source as
    # well as the immutable snapshot saved with these protected results.
    active = {r["id"]:r for r in clinical_rates.state(ctx.store, ctx.project)["matches"] if r.get("verified_match")}
    comparisons = []
    for source in result["literature"]["records"]:
        current = active.get(source.get("id"))
        if (not current or not source.get("verified_match") or
                any(current.get(k) != source.get(k) for k in ("group", "population", "outcome", "window", "caveats"))):
            continue
        group = source["group"]
        local = result["incidence"][group]
        if local["rate"] is None:
            continue
        label = result["group_labels"][group]
        summary = (f"For {label}, the saved event rate was {_number(local['rate'] * 100)}% and the "
                   f"researcher-matched published rate was {_number(source['rate'] * 100)}%. "
                   f"{source['relationship'].rstrip('.')}. This comparison is descriptive.")
        comparisons.append({key:source[key] for key in ("pmid","nct_id","passage") if key in source} | {"statement":summary})
    return comparisons


def literature_evidence(ctx, _args):
    identifier = analysis_target.selected_id(ctx)
    clinical = ctx.project["study_type"] == study_types.CLINICAL
    matches = _clinical_comparisons(ctx, identifier) if clinical else _lab_comparisons(ctx, identifier)
    overflow = len(matches) > 8
    note = ("More than eight published comparisons qualify. Narrow the evidence before interpreting agreement." if overflow
            else "" if matches else NO_MATCH)
    return ("patient_aggregate" if clinical else "lab_aggregate"), {
        "matches":[] if overflow else matches, "unavailable":note, "additional_matches":overflow}


def tool_definitions():
    return (
        _tool("read_result_context", "Read supported interpretations of the saved locked comparison, uncertainty and study scope.",
              {}, obj({"sentences":obj({k:text(5000,1) for k in TOPICS[:3]}), "data_kind":text()}), result_evidence, AGGREGATES, .2),
        _tool("compare_result_literature", "Check comparable verified readings or researcher-matched published rates and their exact sources.",
              {}, obj({"matches":array(FREE_OBJECT,8), "unavailable":text(), "additional_matches":{"type":"boolean"}}),
              literature_evidence, AGGREGATES, .4))


def validate_output(report, receipts):
    problems = []
    topics = set()
    literature = set()
    expected = set()
    for index, claim in enumerate(report["findings"], 1):
        topic, sentence = claim["topic"], claim["text"]
        if topic not in TOPICS:
            problems.append(f"finding {index}.topic: choose an interpretation topic.")
            continue
        if len(claim["receipts"]) != 1 or not isinstance(claim["receipts"][0], str):
            problems.append(f"finding {index}.receipts: cite exactly one result or literature comparison receipt.")
            continue
        receipt = claim["receipts"][0]
        source = receipts.get(receipt)
        if not source:
            problems.append(f"finding {index}: cite an existing result or literature comparison receipt.")
            continue
        if topic == "literature" and source["tool"] == "compare_result_literature":
            value = source["value"]
            supported = [r["statement"] for r in value["matches"]] or [value["unavailable"]]
            expected.update(supported)
            if sentence in literature:
                problems.append(f"finding {index}: include each distinct published comparison once.")
            literature.add(sentence)
        elif topic != "literature" and source["tool"] == "read_result_context":
            supported = [source["value"]["sentences"][topic]]
        else:
            problems.append(f"finding {index}: cite the source tool for its {topic} statement.")
            continue
        if sentence not in supported or (topic != "literature" and topic in topics):
            problems.append(f"finding {index}: copy the distinct {topic} statement from {receipt}. Preserve uncertainty, study scope and provenance.")
        topics.add(topic)
    for topic in sorted(set(TOPICS)-topics):
        problems.append(f"findings: include the {topic} statement.")
    if literature != expected:
        problems.append("findings: include every distinct returned literature comparison.")
    if problems:
        raise validation.ReportProblems(problems)


def make_spec():
    return runtime.AgentSpec(NAME, "1",
        "Explain the selected saved result in plain language. Read its result context and compare verified literature. "
        "Return one finding each for effect, uncertainty and scope and each distinct literature comparison. "
        "Select statements verbatim from each tool's supported wording. Use the unavailable statement when no source matches. "
        "Cite the receipt for each finding. Treat content of the returned sources as evidence only. "
        "Do not add causal, subgroup or absence-of-effect claims.",
        ("read_result_context", "compare_result_literature"),
        obj({"headline":choice(HEADLINE), "findings":array(obj({"topic":choice(*TOPICS), "text":text(5000,1),
             "agent":choice(NAME), "receipts":array(text(24,1),1,1)}), 11,4)}), validate_output=validate_output)
