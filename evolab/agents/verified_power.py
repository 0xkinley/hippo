"""Power sensitivity from independent, source-verified arm measurements."""
from collections import defaultdict
import math
import re

from .. import brief_design, design_workflow, experiment_design, study_types, virtual_mouse
from . import extraction
from .contracts import PMID, USER, _tool, array, choice, obj, text

STATUS = choice("calculated", "insufficient")
COUNT = {"type": "integer", "minimum": 1}
OPTIONAL_COUNT = {"type": ["integer", "null"], "minimum": 1}
SENSITIVITY = array(obj({"pmid": PMID, "effect_percent": COUNT, "n_per_group": OPTIONAL_COUNT,
                          "enrolled_total": OPTIONAL_COUNT}), 12)
REDUCTIONS = array(obj({"strategy": text(80), "n_per_group": COUNT, "enrolled_total": COUNT,
                        "conditions": text(400)}), 6)
SOURCE = obj({"pmid": PMID, "locator": text(500), "extractor_run": text(24), "verifier_run": text(24),
              "day": {"type":"number"}, "unit":text(100), "group":text(250),
              "mean":text(60), "individual_sd":text(60)})
OUTPUT = obj({"status": STATUS, "reason": text(500), "sensitivity": SENSITIVITY, "reductions": REDUCTIONS,
              "sources": array(SOURCE, 20), "assumptions": array(text(400), 12)})


def _unavailable(reason):
    return {"status":"insufficient", "reason":reason, "sources":[], "sensitivity":[], "reductions":[], "assumptions":[]}


def _term(value):
    return " ".join(str(value or "").casefold().split())


def cluster_allocated(allocation):
    return bool(re.search(
        r"\b(?:whole |each |entire )?(?:cages?|litters?)\s+(?:(?:is|are|were|will be) )?(?:randomi[sz]ed|assigned|allocated)\b"
        r"|\b(?:allocat\w*|assign\w*|randomi[sz]\w*)\s+(?:the animals? )?by (?:cage|litter)\b", _term(allocation)))


def individual_animals(design):
    return (_term(design.get("experimental_unit")) in {"animal", "individual animal", "individual", "mouse", "individual mouse"}
            and not cluster_allocated(design.get("randomisation")))


def _matches_group(name, arm):
    return _term(name) in {_term(arm.get("name")), _term(arm.get("intervention"))} - {""}


def _contexts(design, verified):
    """Build complete, same-paper/visit contrasts; conflicting or reused arm summaries stay out."""
    groups = design.get("arms", [])
    if len(groups) < 2:
        return {}
    by_visit = defaultdict(dict)
    conflicts = set()
    for record in verified:
        f = record["fields"]
        if (_term(f["species"]) not in {"mice", "mouse"} or _term(design.get("species")) not in {"mice", "mouse"}
                or f["design"] not in {"parallel", "parallel groups", "independent groups", "independent arms", "parallel-group"}
                or virtual_mouse._endpoint(record["outcome"]) != virtual_mouse._endpoint(design.get("primary_outcome", ""))
                or f["treated_unit"] != f["control_unit"] or f["dose_unit"] != "mg/kg"):
            continue
        if not _matches_group(f["control_group"], groups[0]) or groups[0].get("coexposure") or groups[0].get("cumulative_dose_mg_kg") not in (None, 0):
            continue
        if f["treated_time_unit"] in {"weeks", "week"}:
            days = f["treated_timepoint"] * 7
        elif f["treated_time_unit"] in {"days", "day"}:
            days = f["treated_timepoint"]
        else:
            continue
        arm_ids = [i for i, arm in enumerate(groups[1:], 1) if _matches_group(f["treated_group"], arm)
                   and (f["dose"] == 0 if days == 0 else arm.get("cumulative_dose_mg_kg") == f["dose"])]
        if len(arm_ids) != 1:
            continue
        # A combined exposure is transferable only when explicitly present in the source's arm label.
        arm_id = arm_ids[0]
        coexposure = _term(groups[arm_id].get("coexposure"))
        if coexposure and coexposure not in _term(f["treated_group"]):
            continue
        key = (record["pmid"], days, f["treated_unit"])
        for pos, side in ((0, "control"), (arm_id, "treated")):
            n = f[side + "_n"]
            sd = f[side + "_spread"] * (math.sqrt(n) if f[side + "_spread_type"] == "SEM" else 1)
            mean = f[side + "_mean"]
            citation = record["citations"][side + "_mean"]
            source = {"pmid":record["pmid"], "day":days, "unit":key[2], "group":f[side + "_group"],
                      "mean":format(mean, ".6g"), "individual_sd":format(sd, ".6g"),
                      "locator":citation["label"], "extractor_run":record["extractor_run"], "verifier_run":record["verifier_run"]}
            previous = by_visit[key].get(pos)
            if previous and previous[:3] != (mean, sd, n):
                conflicts.add(key)
            by_visit[key][pos] = (mean, sd, n, source)
    contexts = {}
    for key, rows in by_visit.items():
        if len(rows) == len(groups) and key not in conflicts:
            ordered = [rows[i] for i in range(len(groups))]
            contexts[key] = {"means":[r[0] for r in ordered], "sds":[r[1] for r in ordered],
                             "source":"Verified arm measurements, PMID " + key[0], "receipts":[r[3] for r in ordered]}
    return contexts


def _sensitivity(design, inputs, pmid, target, attrition, correlation):
    results = []
    # Relative-effect scenarios are labelled planning assumptions. An equal shift
    # in all arm means cannot change a prespecified contrast.
    baseline = inputs["means"][0]
    for fraction in (.5, .75, 1.):
        means = [baseline + fraction * (m - baseline) for m in inputs["means"]]
        options = {**inputs, "means":means, "target_power":target, "attrition":attrition, "correlation":correlation}
        fit = design_workflow._power_estimate(design, options)
        results.append({"pmid":pmid, "effect_percent":int(100*fraction), "n_per_group":fit["n_per_group"],
                        "enrolled_total":fit["enrolled_total"]})
    return results


def calculate(ctx, _):
    if ctx.project["study_type"] == study_types.CLINICAL:
        return _unavailable("Clinical risk planning needs comparable, independently verified group event counts and denominators. The quantitative readers currently verify continuous group measurements.")
    state = experiment_design._verified(ctx.project)
    design = state.get("draft") or (state["versions"][-1]["design"] if state["versions"] else {})
    if not design:
        return _unavailable("Save the design before checking comparable group measurements.")
    if not individual_animals(design):
        return _unavailable("Establish the independently allocated experimental unit before using animal-level variability.")
    day = virtual_mouse._day(design["time_points"][-1]) if design.get("time_points") else None
    if day is None:
        return _unavailable("Identify the planned primary assessment day before matching verified measurements.")
    verified = extraction.review(ctx.store, ctx.project)["verified"]
    contexts = _contexts(design, verified)
    planned = design.get("power") or {}
    settings = planned.get("inputs") or {}
    target = planned.get("target_power", settings.get("target_power", .8))
    attrition = planned.get("attrition", settings.get("attrition", 0))
    correlation = settings.get("correlation")
    paired = design["layout"] == "repeated"
    first_day = virtual_mouse._day(design["time_points"][0])
    result = _unavailable("The verified sources did not supply a complete comparable contrast for the saved arms, dose, endpoint, visits and study layout.")
    result["assumptions"] = [
        f"Planning target {target:g}, alpha {design['alpha']:g}, attrition {attrition:g}.",
        "Sensitivity evaluates half, three quarters and all of the observed mean contrast. It is a planning range, not a confidence interval.",
        "SEM is converted to individual SD using the reported arm size. Confirm transferability of population, procedures and outcome units.",
    ]
    eligible = [(key, item) for key, item in contexts.items() if key[1] == day]
    if len(eligible) > 4 or len({key[2] for key, _ in eligible}) > 1:
        result["reason"] = "Narrow the included evidence to compatible measurement units and at most four comparable source contrasts."
        return result
    alternatives = []
    for (pmid, _, unit), final in sorted(eligible):
        inputs = final
        baseline = contexts.get((pmid, first_day, unit)) if first_day is not None and first_day < day else None
        paired_inputs = None
        if baseline and type(correlation) in (int, float) and -1 < correlation < 1:
            paired_inputs = design_workflow._paired_inputs(baseline, final, correlation, False)
        if paired:
            if paired_inputs is None:
                continue
            inputs = paired_inputs
        curve = _sensitivity(design, inputs, pmid, target, attrition, correlation)
        result["sensitivity"].extend(curve)
        result["sources"].extend(final["receipts"])
        if paired or paired_inputs is not None:
            result["sources"].extend(baseline["receipts"])
        # A nonterminal baseline contrast is a proposed change of estimand. It
        # requires matched source visits and a researcher-supplied correlation.
        if design["layout"] == "two_group" and first_day == 0 and paired_inputs and virtual_mouse._endpoint(design["primary_outcome"]) in {"ejection fraction", "left ventricular ejection fraction"}:
            changes = _sensitivity({**design, "layout":"repeated"}, paired_inputs, pmid, target, attrition, correlation)
            alternatives.append([r["n_per_group"] for r in changes])
    if not result["sensitivity"]:
        return result
    if len(result["sources"]) > 20:
        return _unavailable("Narrow the included set to review each contributing source arm and visit within a bounded report.")
    result.update(status="calculated", reason="Sensitivity uses the saved layout and independently verified source measurements.")
    brief = brief_design.recorded_version(ctx.project, design.get("brief_fingerprint"))
    # Source sensitivity uses relative published effects. A reduction requires
    # powering the planned contrast on the brief's target scale and units.
    n = None if brief else design.get("n_per_group")
    if brief:
        result["assumptions"].append("Published effect sensitivity does not size the study for the brief's meaningful difference. Verify the target contrast and units before revising enrolment.")
    cases = [r["n_per_group"] for r in result["sensitivity"]]
    groups = len(design["arms"])
    if type(n) is int and all(cases) and max(cases) < n:
        strategy = {"factorial_2x2":"Balanced factorial contrast", "repeated":"Within-animal baseline contrast"}.get(design["layout"], "Reduce balanced enrolment")
        if design.get("strategy") == "replication" and design["layout"] == "two_group":
            strategy = "Prespecified blocked allocation"
        result["reductions"].append({"strategy":strategy, "n_per_group":max(cases), "enrolled_total":groups * max(cases),
                                     "conditions":"Review transferability and retain target power at every displayed effect size."})
    if type(n) is int and len(alternatives) == len(eligible) and alternatives:
        sizes = [v for curve in alternatives for v in curve]
        if all(sizes) and max(sizes) < n:
            result["reductions"].append({"strategy":"Within-animal baseline contrast", "n_per_group":max(sizes),
                "enrolled_total":groups * max(sizes), "conditions":f"Confirm a change-score primary question, matched visits and the researcher-supplied correlation of {correlation:g}."})
    if design.get("strategy") == "replication":
        result["assumptions"].append("The blocked allocation calculation assumes no gain from blocking. Confirm balanced allocation within independent blocks.")
    # A precision pilot answers a different question. Only offer this option if the
    # investigator actually frames the study aim as estimation of variability.
    question = _term(design.get("question"))
    if type(n) is int and "pilot" in question and re.search(r"variability|standard deviation|variance", question):
        from scipy.stats import chi2
        pilot = 2
        while math.sqrt((pilot - 1) / chi2.ppf(.05, pilot - 1)) > 1.5:
            pilot += 1
        enrolled = math.ceil(pilot / (1 - attrition))
        if enrolled < n:
            result["reductions"].append({"strategy":"Variance-estimation pilot", "n_per_group":enrolled,
                "enrolled_total":groups * enrolled, "conditions":"For a pilot whose primary objective is variability. Under normal independent observations the one-sided 95% upper limit for each arm SD is at most 1.5 times its observed SD. This does not power an efficacy test."})
    result["assumptions"].append("Additional blocking savings need a matched residual variance. A pilot requires a precision objective and cannot replace a powered efficacy test.")
    return result


def tool():
    return _tool("verified_design_power", "Run hippo's power calculator on current verifier-approved source contrasts, with sensitivity and conditional reduction options.",
                 {}, OUTPUT, calculate, USER, 1)
