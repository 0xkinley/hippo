"""Evo's project suggestions and researcher-approved tool receipts."""

from . import design_workflow, evidence, lifecycle, study_types
from .storage import file_lock, read_json, utc_now, write_json


def _step(key, stage, label, reason):
    return {"key": key, "stage": stage, "label": label, "reason": reason, "by": "EvoLab project rules"}


def suggest(store, project):
    stages = project["stages"]
    workflow = study_types.for_project(project)
    if not project.get("confirmed_at"):
        return _step("question", "ask", "Review the question",
                     "Confirm who you are studying, what you will measure and which words to search.")
    if stages["know"]["status"] != "done":
        return _step("evidence", "know", "Open the evidence search",
                     "The search still has work to do. Check the terms, progress and any papers needing attention.")
    if not workflow["design_available"]:
        return _step("clinical-evidence", "know", "Review the papers",
                     "The chart-review protocol builder is coming soon. You can check the papers behind this review now.")
    design = project.get("experiment_design") or {}
    if design.get("draft"):
        return _step("draft", "design", "Review your design",
                     "A design is ready to edit. Check the groups and primary outcome before you decide whether to lock it.")
    if not design.get("versions"):
        _, rows = design_workflow.current_evidence(store, project)
        disagreements = evidence.gap_map(rows)["disagree"]
        if disagreements:
            finding = disagreements[0]
            count = len(set(finding["increase"]) | set(finding["decrease"]))
            reason = (f"{count} papers disagree about {finding['endpoint']} at {finding['time_point']}. "
                      "Review the papers before choosing a design.")
        else:
            reason = "The evidence review is ready. Check what the papers covered before choosing an experiment."
        return _step("choose-design", "know", "Look for a research gap", reason)
    if stages["simulate"]["status"] != "done":
        return _step("simulate", "simulate", "Check your locked design",
                     "See which of your planned settings the published measurements can support.")
    return _step("review-design", "design", "Review the locked plan",
                 "Your simulation is saved. Keep the locked plan handy when you collect your measurements.")


def _notebook_path(store, project):
    return lifecycle.project_dir(store, project["id"]) / "evo-notebook.json"


def _entries(path):
    return read_json(path) if path.is_file() else []


def notebook(store, project):
    return list(reversed(_entries(_notebook_path(store, project))[-20:]))


def _record(store, project, action, tool, result, *, data_kind=None):
    path = _notebook_path(store, project)
    entry = {"at": utc_now(), "action": action, "tool": tool, "result": result, "by": "EvoLab"}
    if data_kind:
        entry["data_kind"] = data_kind
    with file_lock(path.with_suffix(".lock"), blocking=True):
        write_json(path, [*_entries(path), entry])
    return entry


def approve(store, project, payload):
    step = suggest(store, project)
    if payload.get("key") != step["key"]:
        raise ValueError("Evo has a different next step now. Reload the project for the latest suggestion.")
    _record(store, project, step["label"], "Project navigation", f"Researcher approved opening {step['stage'].title()}.")
    return step


def what_if(store, project, payload):
    result = design_workflow.preview_simulation(store, project, payload)
    prediction = result["prediction"]
    if prediction["status"] == "predicted":
        low, high = prediction["prediction_interval"]
        scale = {"percentage_points": "percentage points", "percent_change": "% change",
                 "log2_fold": "log₂ fold change"}[prediction["scale"]]
        interval = "conditional 95% prediction interval" if prediction.get("case") == "additive" else "95% prediction interval"
        message = (f"{result['endpoint']} on day {result['day']:g} might change by {prediction['effect']:+.3g} "
                   f"{scale}. The {interval} is {low:+.3g} to {high:+.3g} {scale}.")
        if prediction.get("assumption"):
            message += " " + prediction["assumption"]
    else:
        message = prediction["reason"]
    action = f"Checked {result['arm_name']} for {result['endpoint']} on day {result['day']:g}."
    entry = _record(store, project, action, "Virtual mouse what-if", message, data_kind=result["data_kind"])
    return {**result, "message": message, "notebook_entry": entry}
