"""Bounded, read-only audit of the user-selected primary analysis."""
import math

from .. import analysis_audit as calc
from .. import clinical_design, clinical_workflow, experiment_design, lab_analysis, lab_workflow, study_types
from ..clinical_schema import ROBUST_LOGISTIC_CHECK
from . import runtime, validation
from .analysis_target import clinical_estimand, clinical_ratio, selected_id
from .contracts import AGGREGATES, NULL_NUMBER, RECEIPTS, _tool, array, choice, obj, text
from .research import _display_numbers

HEADLINES = {"robust": "The locked result was robust to the reported sensitivity analysis.",
             "fragile": "The locked result is fragile under the reported checks.",
             "insufficient": "There is insufficient evidence to establish robustness."}
SCOPE = {
    "lab": "The audit follows the locked primary endpoint, analysis scale and experimental unit.",
    "adjusted": "The primary target is the complete-case adjusted exposure odds ratio.",
    "marginal": "The primary target is the locked between-group binary outcome comparison.",
    "other": "The released marginal table cannot reproduce the protocol’s specified primary estimand.",
}
LIMITED = "The package permits a supplementary marginal comparison only. It cannot establish robustness of this primary estimand."
PROTECTED = "Released aggregates are insufficient for a compatible sensitivity analysis."
AGREE = "The sensitivity agrees with the locked decision at its prespecified threshold."
DIFFER = "The sensitivity changes the locked decision or reverses its estimated direction."
NO_FIT = "The alternative model could not estimate this contrast with finite uncertainty."


def _selected(ctx):
    identifier = selected_id(ctx)
    if ctx.project["study_type"] == study_types.CLINICAL:
        result = clinical_workflow.result_view(ctx.store, ctx.project, identifier)
        version = clinical_design._verified(ctx.project)["versions"][-1]
        target = clinical_estimand(version)
        comparison = result["comparison"]
        table = comparison["test"]
        measure = clinical_ratio(version)
        ratio = comparison[measure] or {}
        model = comparison["adjusted"]
        checks = calc.clinical_checks(result)
        methods = calc.clinical_methods(result)
        adjusted = target == "adjusted"
        primary = {"method": model["method"] if adjusted else table["method"] if target == "marginal" else None,
                   "effect": (model if adjusted else ratio).get("estimate") if target != "other" else None,
                   "p": (model if adjusted else table).get("p") if target != "other" else None, "alpha": .05,
                   "measure": "adjusted_odds_ratio" if adjusted else measure if target == "marginal" else "unspecified"}
        if adjusted:
            for row in model["checks"]:
                if row["check"] != ROBUST_LOGISTIC_CHECK and not row["passed"] and row["check"] not in (
                        "Events and non-events in both groups", "No complete or quasi-complete separation"):
                    checks.append(calc.flag("model_fit", "flagged", "The browser flagged the adjusted model check for " + row["check"].lower() + "."))
        if adjusted and not model.get("protected") and any(row["check"] == ROBUST_LOGISTIC_CHECK for row in model["checks"]):
            methods = [calc.LOGISTIC]
        return "patient_aggregate", target, result, None, primary, checks, methods
    design = experiment_design._verified(ctx.project)["versions"][-1]
    _, run = lab_workflow._get(ctx.store, ctx.project, "runs", "lab_runs", identifier)
    if not run.get("checked") or run["design_fingerprint"] != design["fingerprint"]:
        raise ValueError("The analysis must belong to the selected lock.")
    outcome = next(row for row in run["outcomes"] if row["role"] == "primary")
    test = lab_analysis._main_test(outcome) or {}
    primary = {"method": test.get("test"), "effect": test.get("effect"), "measure": "locked_contrast",
               "p": test.get("p_adjusted") if test.get("adjustment") else test.get("p"), "alpha": design["design"]["alpha"]}
    checks = calc.lab_checks(design["design"], outcome)
    methods = calc.lab_methods(design["design"]) if primary["p"] is not None and checks[0]["code"] != "model_fit" else []
    return "lab_aggregate", "lab", run, (design["design"], outcome), primary, checks, methods


def assumptions(ctx, args):
    category, target, result, _, primary, checks, methods = _selected(ctx)
    partial = target == "other" or (target == "adjusted" and calc.LOGISTIC not in methods)
    limitation = PROTECTED if not methods else LIMITED if partial else ""
    if not methods and target == "lab":
        limitation = (checks[0]["summary"] if checks[0]["code"] == "model_fit" else
                      "The saved laboratory primary has no estimable prespecified comparison.")
    if methods and target == "marginal" and primary["effect"] is None:
        limitation = "The comparison test is available, but the released effect estimate is unbounded or unavailable."
    return category, _display_numbers({"data_kind": result["data_kind"], "scope": SCOPE[target],
        "primary": primary, "checks": checks, "allowed_methods": methods, "limitation": limitation})


def alternative(ctx, args):
    evidence = (ctx.evidence or {}).values()
    if not any(r["tool"] == "assumption_checks" for r in evidence):
        raise ValueError("Check assumptions before choosing a sensitivity method.")
    prior = [r["value"]["method"] for r in evidence if r["tool"] == "alternative_analysis"]
    method = args["method"]
    if len(prior) >= 3 or method in prior:
        raise ValueError("Choose at most three distinct compatible sensitivity methods.")
    category, target, result, lab, primary, _, methods = _selected(ctx)
    if method not in methods:
        raise ValueError("Choose a sensitivity supported by the saved analysis.")
    if method == calc.LOGISTIC:
        model = result["comparison"]["adjusted"]
        agrees = next(row["passed"] for row in model["checks"] if row["check"] == ROBUST_LOGISTIC_CHECK)
        effect, p = model["estimate"], None
        message = "The browser compared empirical sandwich and model-based uncertainty for the same adjusted exposure coefficient."
    else:
        try:
            if lab:
                effect, p, message = calc.lab_sensitivity(*lab, method)
            else:
                measure = primary["measure"] if target == "marginal" else None
                effect, p, message = calc.clinical_sensitivity(result, method, measure)
        except (ValueError, ArithmeticError):
            effect, p, message = None, None, NO_FIT
        null = 0 if lab else 1
        primary_effect = primary["effect"]
        both_effects = effect is not None and primary_effect is not None
        reverses = both_effects and (effect - null) * (primary_effect - null) < 0 and not math.isclose(primary_effect, null, abs_tol=1e-12)
        agrees = p is not None and primary["p"] is not None and (p < primary["alpha"]) == (primary["p"] < primary["alpha"]) and not reverses
    comparable = target in ("lab", "marginal") or method == calc.LOGISTIC
    status = "unavailable" if message == NO_FIT else "supplementary" if not comparable else "agrees" if agrees else "changes"
    explanation = {"agrees": AGREE, "changes": DIFFER, "supplementary": LIMITED, "unavailable": NO_FIT}[status]
    if comparable and message != NO_FIT:
        original = primary["effect"]
        if method == calc.LOGISTIC:
            message += " The coefficient estimate is shared by the two covariance methods."
        elif original is None or effect is None:
            message += " A signed estimate comparison is unavailable for this test."
        elif math.isclose(effect, original, rel_tol=1e-6, abs_tol=1e-12):
            message += " The independent and locked estimates agree within numerical tolerance."
        elif (effect - (0 if lab else 1)) * (original - (0 if lab else 1)) > 0:
            message += " The estimates have the same direction and different magnitudes."
        else:
            message += " The estimates differ in direction or one estimate is at the null."
    return category, _display_numbers({"label": calc.LABEL, "method": method, "effect": effect, "p": p,
        "status": status, "summary": f"{calc.LABEL}. {message} {explanation}" if message != NO_FIT else f"{calc.LABEL}. {NO_FIT}"})


def _report(records):
    baseline = next((r for r in records if r["tool"] == "assumption_checks"), None)
    if baseline is None:
        raise ValueError("Cite the primary assumption checks.")
    evidence = baseline["value"]
    alts = [r for r in records if r["tool"] == "alternative_analysis"]
    if (not alts and evidence["allowed_methods"]) or len(alts) > 3 or len({r["value"]["method"] for r in alts}) != len(alts):
        raise ValueError("Audit the primary using one to three distinct available sensitivities.")
    flagged = [c for c in evidence["checks"] if c["status"] == "flagged"]
    findings = [(c["summary"], baseline["id"]) for c in flagged]
    if evidence["scope"] == SCOPE["lab"]:
        findings.extend((c["summary"], baseline["id"]) for c in evidence["checks"]
                        if c["status"] == "unavailable" and c["summary"] != evidence["limitation"])
    if evidence["limitation"]:
        findings.append((evidence["limitation"], baseline["id"]))
    findings.extend((r["value"]["summary"], r["id"]) for r in alts)
    status = {r["value"]["status"] for r in alts}
    primary_flag = any(c["code"] in ("separation", "model_fit") for c in flagged) if evidence["scope"] == SCOPE["adjusted"] else (
        bool(flagged) if evidence["scope"] == SCOPE["lab"] else False)
    incomplete = evidence["scope"] == SCOPE["lab"] and any(c["status"] == "unavailable" for c in evidence["checks"])
    if (primary_flag and (evidence["primary"]["p"] is not None or evidence["scope"] == SCOPE["adjusted"])) or "changes" in status:
        verdict = "fragile"
    elif not alts or status - {"agrees"} or incomplete or evidence["limitation"]:
        verdict = "insufficient"
    else:
        verdict = "robust"
    return verdict, findings


def report_schema(schema, receipts):
    used = [r for r in receipts.values() if r["tool"] in ("assumption_checks", "alternative_analysis")]
    try:
        verdict, findings = _report(used)
    except ValueError:
        # The planner can still request a missing diagnostic or sensitivity.
        return schema
    fields = schema["properties"]
    fields["verdict"] = choice(verdict)
    fields["headline"] = choice(HEADLINES[verdict])
    fields["receipts"] = array(choice(*(r["id"] for r in used)), len(used), len(used))
    item = obj({"text": choice(*dict.fromkeys(statement for statement, _ in findings)),
                "agent": choice("analysis_auditor"),
                "receipts": array(choice(*dict.fromkeys(key for _, key in findings)), 1, 1)})
    fields["findings"] = array(item, len(findings), len(findings))
    return schema


def validate_final(output, receipts):
    used = [r for r in receipts.values() if r["tool"] in ("assumption_checks", "alternative_analysis")]
    verdict, required = _report(used)
    findings = {(item["text"], r) for item in output["findings"] for r in item["receipts"]}
    problems = []
    if output["verdict"] != verdict:
        problems.append(f"verdict: use the diagnostic verdict {verdict}.")
    if output["headline"] != HEADLINES[verdict]:
        problems.append(f"headline: copy the headline for {verdict}.")
    if set(output["receipts"]) != {r["id"] for r in used}:
        problems.append("receipts: include every assumption_checks and alternative_analysis result.")
    for n, finding in enumerate(output["findings"], 1):
        if any((finding["text"], key) not in required for key in finding["receipts"]):
            problems.append(f"finding {n}: copy one complete required diagnostic or sensitivity statement with its receipt.")
    for statement, key in required:
        if (statement, key) not in findings:
            problems.append(f"findings: missing verbatim statement from {key}: {statement}")
    if problems:
        raise validation.ReportProblems(problems)


def tool_definitions():
    diag = obj({"code": text(48), "status": choice("flagged","clear","unavailable"), "summary": text(300), "p": NULL_NUMBER})
    base = obj({"data_kind": choice("real","synthetic","simulated"), "scope": choice(*SCOPE.values()),
        "primary": obj({"method": {"type": ["string", "null"]}, "effect": NULL_NUMBER, "p": NULL_NUMBER, "alpha": NULL_NUMBER,
                        "measure": choice("risk_ratio","odds_ratio","adjusted_odds_ratio","locked_contrast","unspecified")}),
        "checks": array(diag, 16), "allowed_methods": array(choice(*calc.METHODS), 3), "limitation": text(250)})
    sensitivity = obj({"label": choice(calc.LABEL), "method": choice(*calc.METHODS), "effect": NULL_NUMBER,
        "p": NULL_NUMBER, "status": choice("agrees","changes","supplementary","unavailable"), "summary": text(550)})
    return (_tool("assumption_checks", "Read deterministic assumption diagnostics for the selected saved primary.", {},
                  base, assumptions, AGGREGATES, 1.),
            _tool("alternative_analysis", "Calculate a compatible, nonprespecified sensitivity for that same saved result.",
                  {"method": choice(*calc.METHODS)}, sensitivity, alternative, AGGREGATES, 1.))


def make_spec():
    schema = obj({"headline": choice(*HEADLINES.values()), "verdict": choice(*HEADLINES),
        "findings": array(obj({"text": text(550), "agent": choice("analysis_auditor"), "receipts": RECEIPTS}), 24, 1),
        "receipts": RECEIPTS})
    return runtime.AgentSpec(name="analysis_auditor", version="1", tools=("assumption_checks", "alternative_analysis"),
        output_schema=schema, validate_output=validate_final, synthesis_schema=report_schema, max_parallel=1, instructions=(
            "Audit the pinned locked primary. Read assumption_checks, then choose one to three distinct allowed sensitivities "
            "based on the diagnosed issues, e.g. robust covariance for unequal variance. Do not run unavailable methods. "
            "Copy each flagged diagnostic summary, each unavailable lab diagnostic, nonempty limitation, and every labelled sensitivity summary verbatim "
            "into separate findings with its own receipt. Omit clear checks and any extra p-values. Include each required finding once. "
            "A changed direction or decision, a flagged primary lab diagnostic, "
            "or a flagged primary adjusted-model check makes the result fragile. With supplementary-only, unavailable or "
            "incomplete primary diagnostics report insufficient. Otherwise report robust to the selected sensitivity. "
            "Use the matching headline from the schema; cite every tool receipt. Never replace the locked primary."))
