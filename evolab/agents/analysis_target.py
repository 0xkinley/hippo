"""Bind analysis specialists to one saved result in the requesting project."""
import re

from .. import clinical_design, experiment_design, study_types
from . import runtime, validation

SPECIALISTS = ("data_qa", "analysis_auditor", "interpreter")
HEADLINE = "Review of the saved analysis"
NEXT_ACTION = "Review the specialist receipts alongside the locked result."


def evidence_class(project):
    return "patient_aggregate" if project["study_type"] == study_types.CLINICAL else "lab_aggregate"


def supported(receipt):
    if receipt["tool"] != "call_subagent":
        return set()
    child = receipt["value"]
    output = child.get("output") or {}
    return {output.get("headline", ""), *(row["text"] for row in output.get("findings", []))} - {""}


def validate_summary(report, receipts):
    """A parent summarising scientific findings inherits the child's claim boundary."""
    reviews = {key: r for key, r in receipts.items() if r["tool"] == "call_subagent"
               and r["value"]["name"] in SPECIALISTS}
    if not reviews:
        return
    problems = []
    if report["headline"] != HEADLINE:
        problems.append(f"headline: use '{HEADLINE}'.")
    if report["next_action"] != NEXT_ACTION:
        problems.append(f"next_action: use '{NEXT_ACTION}'.")
    for index, finding in enumerate(report["findings"], 1):
        if not any(key in receipts and finding["text"] in supported(receipts[key]) and
                   finding["agent"] == receipts[key]["value"]["name"] for key in finding["receipts"]):
            problems.append(f"finding {index}: quote a finding from its cited specialist.")
    for index, conflict in enumerate(report["conflicts"], 1):
        if len(conflict["agents"]) != 2:
            problems.append(f"conflict {index}.agents: choose both specialists in the disagreement.")
            continue
        first, second = conflict["agents"]
        by_agent = {r["value"]["name"]:supported(r) for key in conflict["receipts"]
                    if (r := receipts.get(key, {})).get("tool") == "call_subagent"}
        if not any(conflict["text"] == a + " " + b for a in by_agent.get(first, ()) for b in by_agent.get(second, ())):
            problems.append(f"conflict {index}: quote both specialists in the order given by agents.")
    missing = {r["value"]["name"] for r in reviews.values()} - {f["agent"] for f in report["findings"]}
    for name in sorted(missing):
        problems.append(f"findings: cite the completed {name} review.")
    if problems:
        raise validation.ReportProblems(problems)


def choose(project, requested=None):
    clinical = project["study_type"] == study_types.CLINICAL
    state = clinical_design._verified(project) if clinical else experiment_design._verified(project)
    versions = state["versions"]
    runs = project.get("clinical_runs" if clinical else "lab_runs", [])
    current = [r for r in runs if versions and r["fingerprint"] == versions[-1]["fingerprint"]]
    if requested is None:
        return current[-1]["id"] if current else None
    if not isinstance(requested, str) or not any(r["id"] == requested for r in current):
        raise ValueError("Choose a saved analysis for this project's current lock.")
    return requested


def selected_id(ctx):
    if ctx.run_id:
        run = runtime.load_run(ctx.store, ctx.project["id"], ctx.run_id)
        if run.get("parent_run"):
            run = runtime.load_run(ctx.store, ctx.project["id"], run["parent_run"])
        if "launch" in run:
            selected = run["launch"].get("analysis_id")
            if selected is None:
                raise ValueError("Select a saved analysis before requesting this review.")
            return choose(ctx.project, selected)
    identifier = choose(ctx.project)
    if identifier is None:
        raise ValueError("Save the locked analysis before requesting this review.")
    return identifier


def clinical_ratio(plan):
    wording = plan["protocol"]["primary_analysis"].casefold()
    case_control = plan.get("analysis_plan", {}).get("sampling") == "outcome_selected"
    return "odds_ratio" if case_control or re.search(r"odds|logistic|logit", wording) else "risk_ratio"


def clinical_estimand(plan):
    """Map only identifiable protocol targets to the fits released by this worker."""
    wording = plan["protocol"]["primary_analysis"].casefold()
    if re.search(r"paired|within.patient|survival|log.rank|hazard|kaplan|\bcox\b|time.to.event|"
                 r"log.binomial|poisson|rate ratio|risk difference|risk reduction|person.time|incidence rate|"
                 r"matched|conditional logistic|firth|penali[sz]ed|ordinal|multinomial|random.effect|mixed.effect|"
                 r"propensity|weighting|standardi[sz]ed|stratified|subgroup|correlation|mean difference", wording):
        return "other"
    rr = bool(re.search(r"risk ratio|relative risk", wording))
    odds = bool(re.search(r"odds ratio|logistic|logit", wording))
    positive = re.sub(r"without (?:covariates|adjustment)", "", wording)
    adjusted = bool(re.search(r"\badjust(?:ed|ment|ing)?\b|multivaria|control(?:ling)? for", positive))
    unadjusted = bool(re.search(r"\bunadjusted\b|\bcrude\b|without (?:covariates|adjustment)", wording))
    if (rr and (odds or plan.get("analysis_plan", {}).get("sampling") == "outcome_selected")) or (adjusted and unadjusted):
        return "other"
    if adjusted:
        return "adjusted" if odds else "other"
    if not unadjusted and re.search(r"logistic|logit", wording) and plan.get("analysis_plan", {}).get("adjust", True):
        return "adjusted"
    group_rates = (re.search(r"proportion|incidence|event risk", wording) and re.search(r"compar|between", wording)
                   and re.search(r"group|arm", wording))
    if rr or odds or re.search(r"fisher|chi.square", wording) or group_rates:
        return "marginal"
    return "other"
