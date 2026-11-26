"""Score prospective interval forecasts against observed contrasts in their own workspace."""
import math
import re
from collections import defaultdict

from . import virtual_mouse
from .storage import read_json, write_json


MODELS = {"direct-v1": "Direct random-effects model", "additive-v1": "Conditional additive model"}
NOMINAL = 0.95


def group_key(query, case):
    model = "additive-v1" if case == "additive" else "direct-v1"
    outcome = virtual_mouse._endpoint(query["endpoint"])
    return virtual_mouse._key([outcome, query["scale"], model]), outcome, model


def _records(folder, project):
    for run in project.get("lab_runs", []):
        if run.get("forecast_scored") and run["data_kind"] == "real":
            yield from read_json(folder / (run["id"] + ".json"))


def _score(prediction, actual):
    estimate = prediction["effect"]
    low, high = prediction["prediction_interval"]
    error = abs(actual - estimate)
    key, outcome, model = group_key(prediction["query"], prediction.get("case"))
    # Compare with the unadjusted half-width on the same side as the observation.
    half_width = high - estimate if actual >= estimate else estimate - low
    base_width = half_width / math.sqrt(prediction.get("variance_inflation", 1.0))
    same_direction = ((actual > 0) - (actual < 0)) == ((estimate > 0) - (estimate < 0))
    return {"group_key": key, "outcome": outcome, "scale": prediction["query"]["scale"], "model": model,
            "predicted": estimate, "observed": actual, "interval": [low, high],
            "absolute_error": error, "covered": low <= actual <= high, "direction_correct": same_direction,
            "base_error_ratio": error / base_width if base_width > 0 else None}


def score_run(folder, project, run, comparisons, forecasts):
    """Caller holds project.lock. The project catalogue atomically publishes this score shard."""
    if run["data_kind"] != "real" or run.get("forecast_scored"):
        return False
    eligible = [entry for entry in comparisons if entry["scoreable"]]
    if not eligible:
        return False
    folder = folder / "lab" / "real" / "forecast-scores"
    used = defaultdict(set)
    for previous in _records(folder, project):
        used[previous["forecast_id"]].update(previous["cohort_members"])
    scores = []
    for entry in eligible:
        fid = entry["forecast_id"]
        cohort = set(entry["measurement"]["cohort_members"])
        if not cohort or used[fid].intersection(cohort):
            continue
        metrics = _score(forecasts[fid]["prediction"], entry["effect"])
        scores.append({**metrics, "forecast_id": fid, "analysis_id": run["id"], "design_hash": run["fingerprint"],
                       "arm": entry["group"], "control": entry["control"], "visit": entry["visit"],
                       "measurement_id": entry["measurement_id"], "cohort_members": sorted(cohort)})
        used[fid].update(cohort)
    if not scores:
        return False
    write_json(folder / (run["id"] + ".json"), scores)
    run["forecast_scored"] = True
    return True


def summary(workspace, manual=()):
    grouped = defaultdict(list)
    seen, members = set(), defaultdict(set)
    for folder in (workspace / "research").glob("*/lab/real/forecast-scores"):
        project_dir = folder.parents[2]
        if (not re.fullmatch(r"[0-9a-f]{12}", project_dir.name) or folder.resolve() != folder
                or not (project_dir / "project.json").is_file()):
            continue
        for row in _records(folder, read_json(project_dir / "project.json")):
            grouped[row["group_key"]].append(row)
            seen.add((row["forecast_id"], row["measurement_id"]))
            members[row["forecast_id"]].update(row["cohort_members"])
    # Older cohorts were scored only when a researcher explicitly checked their
    # prediction. Reuse those checked artifacts once without rewriting history.
    directory = workspace / "virtual-mouse" / "forecasts"
    for check in manual:
        fid = check["forecast_id"]
        if (fid, check["measurement_id"]) in seen or members[fid].intersection(check.get("cohort_members", [])):
            continue
        if not re.fullmatch("[0-9a-f]{64}", fid) or not (path := directory / (fid + ".json")).is_file():
            continue
        frozen = read_json(path)
        if virtual_mouse.registered_forecast(directory, fid, frozen):
            row = _score(frozen["prediction"], check["observed"])
            grouped[row["group_key"]].append(row)
    result = {}
    for key, rows in grouped.items():
        count = len(rows)
        ratios = sorted(row["base_error_ratio"] for row in rows if row["base_error_ratio"] is not None)
        # Use the empirical order statistic (nearest rank) of unadjusted relative errors.
        factor = max(1.0, ratios[math.ceil(NOMINAL * len(ratios)) - 1]) if ratios else 1.0
        covered = sum(row["covered"] for row in rows)
        first = rows[0]
        result[key] = {"outcome": first["outcome"], "scale": first["scale"], "model": first["model"],
                       "model_name": MODELS[first["model"]], "checked": count, "covered": covered,
                       "coverage": covered / count, "mean_absolute_error": math.fsum(r["absolute_error"] for r in rows) / count,
                       "direction_correct": sum(r["direction_correct"] for r in rows), "width_factor": factor}
    return result


def public_scores(project_folder, run):
    if not run.get("forecast_scored"):
        return []
    rows = read_json(project_folder / "lab" / "real" / "forecast-scores" / (run["id"] + ".json"))
    return [{k: v for k, v in row.items() if k not in ("cohort_members", "measurement_id", "group_key", "base_error_ratio")}
            for row in rows]
