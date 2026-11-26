"""Read-only project projections and adapters to EvoLab's deterministic calculators."""

import re

from .. import (clinical_design, clinical_power, clinical_workflow, design_workflow, experiment_design,
                lab_analysis, lab_workflow, lifecycle, power, run_kit, study_types, virtual_mouse)


COMPARISON_FIELDS = ("species", "strain", "sex", "age", "dose", "timing", "outcome", "n")
PROTOCOL_FIELDS = ("inclusion", "exclusion", "exposure", "comparison", "outcome", "outcome_window",
                   "confounders", "primary_analysis", "secondary_analyses", "missing_data", "ethics_status")


def _text_fields(source, keys):
    return {k: source[k] for k in keys if isinstance(source.get(k), str)}


def _display_numbers(value):
    """Quote calculated results to five significant figures. Preserve suppressed cells and labels."""
    if type(value) is float:
        rounded = float(format(value, ".5g"))
        # Short exponential text avoids a serial-number-shaped string of decimal
        # places and keeps the difference between very small values and zero.
        return format(rounded, ".4e") if re.search(r"\d{7,}", str(rounded)) else rounded
    if isinstance(value, list):
        return [_display_numbers(v) for v in value]
    if isinstance(value, dict):
        return {k: _display_numbers(v) for k, v in value.items()}
    return value


def get_project(ctx, args):
    # Use explicit projections. Complete project/kit/dataset JSON contains secrets,
    # uploaded filenames, recruitment paperwork, allocation keys or row data.
    project = ctx.project
    section = args["section"]
    result = {"section": section}
    if section in ("overview", "question"):
        result["question"] = project["question"]
        if section == "overview":
            result["study_type"] = project["study_type"]
    elif section == "ask":
        result["fields"] = _text_fields(project.get("question_structured") or {}, lifecycle.FIELDS)
    elif section == "run_kit":
        run = run_kit._latest(run_kit._folder(ctx.store, project))
        result["status"] = run["status"] if run else "not started"
        result["steps"] = [_text_fields(step, ("title", "status")) for step in run["steps"]] if run else []
    elif section == "results":
        clinical = project["study_type"] == study_types.CLINICAL
        entries = project.get("clinical_runs" if clinical else "lab_runs", [])
        result["analyses"] = [_text_fields(record, ("id", "data_kind")) for record in entries[-16:]]
        return ("patient_aggregate" if clinical else "lab_aggregate"), result
    elif section in ("protocol", "design"):
        clinical = project["study_type"] == study_types.CLINICAL
        if clinical == (section == "protocol"):
            if clinical:
                state = clinical_design._verified(project)
                name, fields = "protocol", PROTOCOL_FIELDS
            else:
                state = experiment_design._verified(project)
                name, fields = "design", experiment_design.TEXT_FIELDS
            locked = state["versions"][-1] if state["versions"] else None
            draft = state.get("draft") or {}
            item = draft.get(name, draft) if draft else (locked[name] if locked else {})
            result["status"] = "draft" if draft else "locked" if locked else "not started"
            result["fields"] = _text_fields(item, fields)
        else:
            result["status"] = "unavailable"
    return "user_text", result


def compare_design(ctx, args):
    matches = []
    for field in COMPARISON_FIELDS:
        a, b = args["design"][field], args["study_record"][field]
        normalized_a, normalized_b = (" ".join(x.casefold().split()) for x in (a, b))
        unknown = {"", "not reported", "unknown", "unreported"}
        match = "unknown" if unknown.intersection((normalized_a, normalized_b)) else "match" if normalized_a == normalized_b else "mismatch"
        matches.append({"field": field, "planned": a, "reported": b, "match": match})
    return {"fields": matches}


def plan_power(ctx, args):
    design, effect, sd, alpha, target = (args[k] for k in ("design", "effect", "sd", "alpha", "power"))
    reason = "Explicit planning assumptions supplied to the calculator."
    if ctx.project["study_type"] == study_types.CLINICAL:
        if design != "two_proportions":
            raise ValueError("Choose two-proportion planning for the clinical project.")
        # For proportions the two effect inputs are rates; there is no supplied SD.
        if not isinstance(effect, list) or len(effect) != 2 or sd != []:
            raise ValueError("Supply two event proportions and no SD for binary outcomes.")
        assumption = {"kind": "assumption", "reason": reason}
        result = clinical_power.estimate({"method": design, "rate_a": effect[0], "rate_b": effect[1],
                                          "source_a": assumption, "source_b": assumption, "alpha": alpha, "power": target}, [])
        return {"n_per_group": result["n_per_group"], "assumptions": reason, "inputs": args, "method": result["rationale"]}
    if not isinstance(effect, list):
        if design != "two_group":
            raise ValueError("Enter the expected group means for this layout.")
        effect = [0, effect]
    if not isinstance(sd, list):
        sd = [sd] * len(effect)
    result = power.estimate({"layout": design, "source": reason, "means": effect, "sds": sd, "alpha": alpha,
                             "target_power": target})
    return {"n_per_group": result["n_per_group"], "assumptions": reason, "inputs": args,
            "method": result.get("method", result["message"])}


def forecast(ctx, args):
    versions = experiment_design.state(ctx.store, ctx.project["id"])["versions"]
    if not versions or versions[-1]["version"] != args["locked_design"]:
        raise ValueError("Choose the current locked lab design version.")
    version = versions[-1]
    design = version["design"]
    day = virtual_mouse._day(design["time_points"][-1])
    if day is None or len(design["arms"]) < 2:
        raise ValueError("The locked design needs a numeric assessment day and intervention arm.")
    view = design_workflow.preview_simulation(ctx.store, ctx.project, {"fingerprint": version["fingerprint"],
                                              "endpoint": design["primary_outcome"], "arm": 1, "day": day})
    prediction = view["prediction"]
    model = prediction.get("model_forecast") or {}
    return _display_numbers({"outcome": view["endpoint"], "arm": view["arm_name"], "day": view["day"],
            "support": prediction["status"], "reason": prediction.get("reason", ""),
            "effect": prediction.get("effect") if prediction.get("effect") is not None else model.get("effect"),
            "interval": prediction.get("prediction_interval"), "held_out_mae": (model.get("validation") or {}).get("mae"),
            "fitted_model_note": view.get("model_note", "")})


def _lab_summary(result):
    # Every field here is generated by locked-plan code. plot_points, residuals,
    # exclusions, animal IDs, observed filenames and individual values stay out.
    outcomes = []
    for outcome in result["outcomes"][:16]:
        summaries = [{k: group[k] for k in ("group", "time_point", "n", "mean", "sd")}
                     for group in outcome["group_summaries"] if group["n"] >= 2]
        tests = [{k: test.get(k) for k in ("label", "role", "test", "p", "p_adjusted", "effect", "interval")}
                 for test in outcome["tests"]]
        outcomes.append({"outcome": outcome["outcome"], "effect_unit": outcome["effect_unit"], "plot_unit": outcome["plot_unit"],
                         "summaries": summaries[:16], "tests": tests[:16],
                         "available_summaries": len(summaries), "available_tests": len(tests)})
    return _display_numbers({"data_kind": result["data_kind"], "outcomes": outcomes,
                             "available_outcomes": len(result["outcomes"])})


def run_locked(ctx, args):
    if ctx.project["study_type"] == study_types.CLINICAL:
        raise ValueError("Patient rows stay in the browser. Choose a saved protected result instead.")
    project = ctx.project
    version = lab_workflow._version(ctx.store, project)
    if not version:
        raise ValueError("The lab design needs a lock before analysis.")
    _, dataset = lab_workflow._get(ctx.store, project, "datasets", "lab_datasets", args["dataset_id"])
    if dataset["fingerprint"] != version["fingerprint"]:
        raise ValueError("These measurements use a different design version.")
    result = lab_analysis.analyse(version["design"], dataset, study_type=project["study_type"],
                                  design_fingerprint=version["fingerprint"])
    return _lab_summary(result)


def get_analysis(ctx, args):
    project = ctx.project
    if project["study_type"] == study_types.CLINICAL:
        # This reader revalidates the saved browser digest, protection schema,
        # protocol and attestation. Never open a patient dataset.
        result = clinical_workflow.result_view(ctx.store, project, args["id"])
        return "patient_aggregate", _display_numbers({k: result[k] for k in ("data_kind", "incidence", "comparison")})
    _, result = lab_workflow._get(ctx.store, project, "runs", "lab_runs", args["id"])
    return "lab_aggregate", _lab_summary(result)
