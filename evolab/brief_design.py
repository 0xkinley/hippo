"""Translate a signed study brief into editable Design fields and planning notes."""

import re
from datetime import date

from . import study_types
from .public_errors import PublicValidationError


BRIEF_TO_DESIGN = {
    "animal_experiment": {
        "question.species": ("species",), "question.strain": ("strain",), "question.sex": ("sex",),
        "question.population": ("age",), "question.exposure": ("arms",), "question.comparison": ("arms",),
        "question.time_frame": ("study_period",), "primary_outcome": ("primary_outcome", "time_points"),
        "secondary_outcomes": ("secondary_outcomes",), "known_pitfalls": ("statistician", "devils_advocate"),
        "smallest_meaningful_difference": ("power",), "approvals": ("ethics_notes",),
    },
    "retrospective_protocol": {
        "question.population": ("inclusion",), "question.exposure": ("exposure",),
        "question.comparison": ("comparison",), "question.time_frame": ("study_start", "study_end", "study_period"),
        "primary_outcome": ("outcome", "outcome_window"), "secondary_outcomes": ("secondary_analyses",),
        "known_pitfalls": ("confounders",), "smallest_meaningful_difference": ("power",),
        "approvals": ("ethics_approval_requirements", "consent_waiver_requirements"),
    },
}

_AGE = re.compile(r"\b(?:aged|age(?:d)?\s+at\s+enrolment\s*:?|age\s*:)\s*"
                  r"(\d+(?:\.\d+)?(?:\s*(?:–|-|to)\s*\d+(?:\.\d+)?)?\s*(?:days?|weeks?|months?|years?))\b", re.I)
_DATES = re.compile(r"(\d{4}-\d\d-\d\d)\s*(?:to|through|–|—|/)\s*(\d{4}-\d\d-\d\d)", re.I)
_BUILDERS = {"animal_experiment": "animal", "chart_review": "chart", "public_data": "tabular", "user_data": "tabular"}


def builder(version):
    return _BUILDERS.get(version["brief"]["route"])


def require_builder(version, kind):
    if builder(version) != kind:
        raise PublicValidationError("Open the Design tool for the route selected in the locked study brief.")


def publication_ids(version):
    return {match[1] for item in version["brief"]["prior_evidence"]
            if (match := re.fullmatch(r"(?:PMID\s+)?([1-9][0-9]{0,8})", item["source"], re.I))}


def recorded_version(project, fingerprint):
    if not fingerprint:
        return None
    from .study_brief import verified_versions

    return next((version for version in verified_versions(project) if version["fingerprint"] == fingerprint), None)


def published_comparisons(store, project, version):
    """Recover the attributed Methods and Results of studies the locked brief cites."""
    if not version or not (pmids := publication_ids(version)):
        return []
    from . import frame_jobs, journey
    from .agents import frame_check, novelty, runtime

    basis = version.get("based_on")
    if not isinstance(basis, dict) or not basis.get("check_fingerprint"):
        return []
    ref = basis["opportunity_ref"]
    _, latest = frame_jobs._saved(frame_jobs._folder(store, project["id"]), "check", ref)
    if not latest:
        return []
    check = next((item for item in (latest, *latest.get("history", []))
                  if item["fingerprint"] == basis["check_fingerprint"]), None)
    if not check or not check.get("run_id"):
        return []
    unsigned = {key: val for key, val in check.items() if key not in {"fingerprint", "history", "overrides"}}
    if journey._hash(unsigned) != check["fingerprint"]:
        return []
    try:
        run = runtime.load_run(store, project["id"], check["run_id"])
    except FileNotFoundError:
        return []
    if (run["name"] != "frame_gap_checker" or run.get("launch", {}).get("frame_target") !=
            {"ref": ref, "inputs_fingerprint": basis["inputs_fingerprint"]}):
        return []
    receipts = {receipt["id"]: receipt for receipt in run["receipts"]}
    saved = {receipt["id"]: receipt for receipt in check["receipts"]}
    result = []
    for receipt in receipts.values():
        if receipt["tool"] not in novelty.COMPARISONS or receipt["id"] not in saved:
            continue
        methods = receipt["value"]
        pmid = methods["citation"].removeprefix("PMID ")
        if pmid not in pmids or not (confirmed := frame_check._confirmed_outcome(receipts, receipt)):
            continue
        # Match the exact published passages in the signed gap check and the locked brief.
        sources = saved[receipt["id"]]["sources"]
        results = saved.get(confirmed[0], {}).get("sources", ())
        if confirmed[1] not in results or any(source not in sources for source in frame_check._sources(receipt)):
            continue
        result.append({"pmid": pmid, "label": methods["title"] or f"PMID {pmid}", "fields": {
            field["field"]: field["reported"] for field in methods["fields"] if field["quote"] and field["reported"]},
        })
    return result


def _period(value):
    match = _DATES.fullmatch(value)
    if match:
        start, end = match.groups()
        try:
            if date.fromisoformat(start) <= date.fromisoformat(end):
                return {"study_start": start, "study_end": end}
        except ValueError:
            pass
    return {}


def _power_note(difference):
    if difference["unknown"]:
        return "The smallest meaningful difference is still unknown. Estimate it in Design."
    if difference["value"] is not None:
        return f"Researcher-specified smallest meaningful difference: {difference['value']} {difference['unit']}.".strip()
    return ""


def prefill(version, study_type):
    brief = version["brief"]
    question = brief["question"]
    primary = brief["primary_outcome"]
    target = dict(brief["smallest_meaningful_difference"])
    timeframe = question.get("time_frame", "")
    approvals = "\n".join(brief["approvals"])
    pitfalls = "\n".join(item["reason"] for item in brief["known_pitfalls"])
    measurement = "\n".join(dict.fromkeys(value for key in ("name", "definition", "measurement", "timing")
                                         if (value := primary[key])))
    notes = {"power": _power_note(target), "approvals": approvals,
             "known_pitfalls": pitfalls, "setting": question.get("setting", ""),
             "population_scale": question.get("population_scale", "")}
    warnings = []
    if approvals:
        warnings.append("Confirm approvals and any consent waiver before using records or starting the study.")
    fields = {}
    if builder(version) == "tabular":
        notes["primary_outcome"] = measurement
    elif study_type == study_types.CLINICAL:
        mapping = BRIEF_TO_DESIGN["retrospective_protocol"]
        fields = {mapping[f"question.{key}"][0]: question.get(key, "")
                  for key in ("population", "exposure", "comparison")}
        period = _period(timeframe)
        fields.update(period)
        fields.update(outcome="\n".join(dict.fromkeys(filter(None, (primary["name"], primary["definition"])))),
                      outcome_window=primary["timing"] or (timeframe if not period else ""))
        notes["primary_outcome"] = measurement
        secondary = "\n".join(brief["secondary_outcomes"])
        for key, value in (("secondary_analyses", secondary), ("confounders", pitfalls)):
            if len(value) <= 1200:
                fields[key] = value
            else:
                notes[key] = value
        if timeframe and not period:
            notes["study_period"] = timeframe
    else:
        mapping = BRIEF_TO_DESIGN["animal_experiment"]
        fields = {mapping[f"question.{key}"][0]: question.get(key, "") for key in ("species", "strain", "sex")}
        population = question.get("population", "")
        age = _AGE.search(population)
        fields.update(age=age[1] if age else "", primary_outcome=primary["name"],
                      secondary_outcomes=brief["secondary_outcomes"],
                      time_points=[primary["timing"]] if primary["timing"] else [])
        names = [question.get(key, "") for key in ("comparison", "exposure")]
        if all(names):
            from .experiment_design import _arm

            fields["arms"] = [_arm(name, name) for name in names]
        notes.update(population=population, primary_outcome=measurement)
        if timeframe and timeframe != primary["timing"]:
            notes["study_period"] = timeframe
    return {"fields": {key: value for key, value in fields.items() if value},
            "notes": {key: value for key, value in notes.items() if value},
            "prior_evidence": brief["prior_evidence"], "warnings": warnings,
            "power_target": target, "by": "from your brief"}


def current(store, project, fingerprint=None):
    from . import study_brief

    return study_brief.locked(store, project, fingerprint)


def present(store, project):
    try:
        version = current(store, project)
    except PublicValidationError:
        return {"brief": None, "brief_prefill": None}
    brief = version["brief"]
    return {"brief": {"fingerprint": version["fingerprint"], "version": version["n"], "title": brief["title"],
                      "route": brief["route"], "builder": builder(version), "question": brief["question"],
                      "lens": version["based_on"].get("lens")},
            "brief_prefill": prefill(version, project["study_type"])}
