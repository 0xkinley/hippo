"""Research-project workflow for confirmed lab data and immutable analysis runs."""

import base64
import binascii
import csv
import hashlib
import io
import re
import statistics
from datetime import datetime, timezone
from urllib.parse import parse_qs

from . import design_workflow, experiment_design, lifecycle, study_types, virtual_mouse
from .storage import file_lock, read_json, utc_now, write_json

MAX_BYTES = 8 * 1024 * 1024
MAX_REQUEST = (MAX_BYTES * 4 // 3) + 262_144
DATA_KINDS = ("real", "synthetic")


def _version(store, project, fingerprint=None):
    rules = study_types.for_project(project)
    if not rules["design_available"] or not rules["allowed_analyses"]:
        raise ValueError("Lab analysis needs a lab experiment with a locked design.")
    versions = experiment_design.state(store, project["id"])["versions"]
    version = versions[-1] if versions else None
    if fingerprint is not None and (not version or fingerprint != version["fingerprint"]):
        raise ValueError("This design version changed. Reopen Analyse to use the current lock.")
    return version


def _required_version(store, project, fingerprint):
    if not isinstance(fingerprint, str) or not re.fullmatch("[0-9a-f]{64}", fingerprint):
        raise ValueError("Choose the current locked design.")
    return _version(store, project, fingerprint)


def _folder(store, project):
    return lifecycle.project_dir(store, project["id"])


def _kind(kind):
    if kind not in DATA_KINDS:
        raise ValueError("Choose real measurements or synthetic practice data.")
    return kind


def _path(store, project, kind, category, identifier):
    if not isinstance(identifier, str) or not re.fullmatch("[0-9a-f]{16}", identifier):
        raise ValueError("Choose a saved lab record.")
    return _folder(store, project) / "lab" / _kind(kind) / category / (identifier + ".json")


def _catalogue(project, name, version):
    return [item for item in project.get(name, []) if item["fingerprint"] == version["fingerprint"]]


def state(store, project):
    from . import lab_data

    version = _version(store, project)
    if not version:
        return {"version": None, "datasets": [], "runs": [], "virtual": None}
    simulation = design_workflow.simulation_state(store, project).get("last_run")
    available = simulation and simulation.get("cohort_count") and not simulation.get("sources_changed")
    return {
        "version": {"version": version["version"], "fingerprint": version["fingerprint"],
                    "title": version["design"]["title"], "fields": lab_data.describe(version)},
        "datasets": _catalogue(project, "lab_datasets", version),
        "runs": _catalogue(project, "lab_runs", version),
        "virtual": {"id": simulation["id"], "outcome": simulation["endpoint"]} if available else None,
    }


def template(store, project, kind):
    from . import lab_data

    version = _version(store, project)
    templates = lab_data.templates(version) if version else {}
    if kind not in templates:
        raise ValueError("This template is unavailable for the locked design.")
    return templates[kind]


def _sources(payload):
    files = payload.get("files")
    if not isinstance(files, list) or not 1 <= len(files) <= 12:
        raise ValueError("Choose between one and twelve CSV or Excel files.")
    sources = []
    size = 0
    for entry in files:
        if not isinstance(entry, dict) or not isinstance(entry.get("data"), str):
            raise ValueError("Supply a file with its column mapping.")
        try:
            data = base64.b64decode(entry["data"], validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ValueError("A file could not be decoded. Choose it again.") from exc
        size += len(data)
        if size > MAX_BYTES or not data:
            raise ValueError("Supply nonempty files totalling up to 8 MiB.")
        sources.append({**entry, "data": data})
    return sources


def inspect(store, project, payload):
    from . import lab_data

    version = _required_version(store, project, payload.get("fingerprint"))
    preview = lab_data.inspect(version, _sources(payload), _kind(payload.get("data_kind")))
    return {key: value for key, value in preview.items() if key not in ("rows", "animals")}


def _observed_time(value):
    if value in (None, ""):
        return None
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError("Enter the earliest collection date and time across this upload.")
    try:
        moment = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("Enter the earliest collection date and time across this upload.") from exc
    if moment.tzinfo is None or moment > datetime.now(timezone.utc):
        raise ValueError("Enter a measurement time with a timezone, in the past.")
    return moment.isoformat(timespec="seconds")


def confirm(store, project, payload):
    from . import lab_data

    version = _required_version(store, project, payload.get("fingerprint"))
    kind = _kind(payload.get("data_kind"))
    dataset = lab_data.confirm(version, _sources(payload), kind, payload.get("digest"), payload.get("acknowledged", []))
    observed = _observed_time(payload.get("observed_at")) if kind == "real" else None
    identifier = virtual_mouse._key([dataset["digest"], observed])[:16]
    path = _path(store, project, kind, "datasets", identifier)
    with file_lock(_folder(store, project) / "project.lock", blocking=True):
        current = lifecycle.load(store, project["id"])
        _required_version(store, current, version["fingerprint"])
        records = current.setdefault("lab_datasets", [])
        existing = next((record for record in records if record["id"] == identifier), None)
        if existing:
            return existing
        meta = {"id": identifier, "created": utc_now(), "fingerprint": version["fingerprint"],
                "data_kind": kind, "files": [item["filename"] for item in dataset["files"]],
                "row_count": dataset["row_count"], "observed_at": observed}
        write_json(path, {**meta, **dataset})
        records.append(meta)
        if kind == "real" and current["stages"]["analyse"]["status"] != "done":
            current["stages"]["analyse"] = {"status": "in progress", "summary": "Lab measurements confirmed."}
        write_json(_folder(store, project) / "project.json", current)
        return meta


def _get(store, project, category, catalogue, identifier):
    entry = next((item for item in project.get(catalogue, []) if item["id"] == identifier), None)
    if not entry:
        raise FileNotFoundError("Lab record")
    path = _path(store, project, entry["data_kind"], category, identifier)
    return path, read_json(path)


def _frozen(store, project, version):
    directory = store.root / "virtual-mouse" / "forecasts"
    for path in sorted(directory.glob("*.json")):
        if not re.fullmatch("[0-9a-f]{64}", path.stem):
            continue
        record = read_json(path)
        if record["project_id"] == project["id"] and record["design_hash"] == version["fingerprint"]:
            yield path.stem, record


def _comparison(means, query, outcome, observed_at, location, data_kind):
    control, treated = means
    measurement = {**query, "record_type": "arms", "unit": outcome["plot_unit"], "locator": location,
                   "observed_at": observed_at, "data_kind": data_kind}
    for prefix, values in (("control", control), ("treated", treated)):
        measurement.update({prefix + "_mean": statistics.mean(values), prefix + "_sd": statistics.stdev(values),
                            prefix + "_n": len(values)})
    converted = dict(measurement)
    try:
        virtual_mouse._convert(measurement, converted)
    except ValueError:
        return None
    return measurement, converted["effect"], converted["variance"] is not None


def _compare(project, version, analysis, dataset, identifier, forecasts):
    """Find like-for-like arm comparisons at a preregistered visit."""
    from .lab_data import sex_label

    matches = []
    design = version["design"]
    observed_at = dataset["observed_at"]
    by_outcome = {result["outcome"]: result for result in analysis["outcomes"]}
    for forecast_id, frozen in forecasts:
        prediction = frozen.get("prediction", {})
        interval = prediction.get("prediction_interval")
        query = prediction.get("query", {})
        if not interval or query.get("endpoint") not in by_outcome:
            continue
        outcome = by_outcome[query["endpoint"]]
        for arm in design["arms"][1:]:
            requested = design_workflow._arm_query(design, arm, outcome["outcome"], query["day"],
                arm["cumulative_dose_mg_kg"], arm["coexposure"])
            if any(requested[key] != query.get(key) for key in ("day", "dose_mg_kg")) or any(
                virtual_mouse._norm(value) != virtual_mouse._norm(query.get(key))
                for key, value in requested.items() if key not in ("day", "dose_mg_kg")
            ):
                continue
            visits = [visit for visit in design["time_points"] if virtual_mouse._day(visit) == query["day"]]
            if len(visits) != 1:
                continue
            groups = (design["arms"][0]["name"], arm["name"])
            points = [[point for point in outcome["plot_points"] if point["group"] == group
                       and point["time_point"] == visits[0]] for group in groups]
            if any(len(group) < 2 for group in points):
                continue
            location = f"Lab analysis {identifier}, {outcome['outcome']} at {visits[0]}, {arm['name']}"
            observed = _comparison([[point["value"] for point in group] for group in points],
                                   query, outcome, observed_at, location, analysis["data_kind"])
            if observed is None:
                continue
            measurement, effect, has_variance = observed
            cohort = sorted(virtual_mouse._key([project["id"], animal]) for animal, metadata in dataset["animals"].items()
                            if metadata["group"] in groups)
            forecast_sex = sex_label(query["sex"])
            sexes = [set(map(sex_label, dataset["animals"][point["animal_id"]]["sex"])) for group in points for point in group]
            context = virtual_mouse._calibration_key(query)
            measurement_id = "cohort-" + virtual_mouse._key([project["id"], cohort, context])[:24]
            reason = ""
            if analysis["data_kind"] != "real":
                reason = "Only observed lab data can update future forecasts."
            elif forecast_sex and any(sex != {forecast_sex} for sex in sexes):
                reason = "Every compared animal needs a recorded sex that matches the forecast setting."
            elif not has_variance:
                reason = "The groups have no estimable variability for calibration."
            elif observed_at is None or datetime.fromisoformat(frozen["saved_at"]) >= datetime.fromisoformat(observed_at):
                reason = "Calibration requires a forecast saved before the earliest collection in the upload."
            matches.append({"forecast_id": forecast_id, "measurement_id": measurement_id,
                           "outcome": outcome["outcome"], "group": groups[1], "control": groups[0], "visit": visits[0],
                           "effect": effect, "scale": query["scale"], "predicted": prediction["effect"], "interval": interval,
                           "effect_basis": "Ratio of the displayed group means" if outcome["assay"] != "continuous" else "",
                           "position": "inside" if interval[0] <= effect <= interval[1] else "below" if effect < interval[0] else "above",
                           "eligible": not reason, "calibration_note": reason,
                           "measurement": {**measurement, "measurement_id": measurement_id,
                               "cohort_members": cohort}})
    return matches


def _calibration_measurements(comparisons, visits):
    eligible = sorted((entry for entry in comparisons if entry["eligible"]),
                      key=lambda entry: visits.index(entry["visit"]), reverse=True)
    seen = {}
    for entry in eligible:
        measurement = entry["measurement"]
        cohort = set(measurement["cohort_members"])
        members = seen.setdefault(virtual_mouse._calibration_key(measurement), set())
        if members & cohort:
            entry["eligible"] = False
            entry["calibration_note"] = "These animals are represented at the later visit for this forecast check."
        else:
            members.update(cohort)
    return [entry["measurement"] for entry in eligible if entry["eligible"]]


def run(store, project, payload):
    from . import lab_analysis

    version = _required_version(store, project, payload.get("fingerprint"))
    _, data = _get(store, project, "datasets", "lab_datasets", payload.get("dataset_id"))
    if data["fingerprint"] != version["fingerprint"]:
        raise ValueError("These data belong to another locked design version.")
    result = lab_analysis.analyse(version["design"], data, study_type=project.get("study_type", study_types.DEFAULT),
                                  design_fingerprint=version["fingerprint"])
    forecasts = list(_frozen(store, project, version))
    identifier = virtual_mouse._key([data["id"], result, [key for key, _ in forecasts]])[:16]
    comparisons = _compare(project, version, result, data, identifier, forecasts)
    kind = data["data_kind"]
    meta = {"id": identifier, "fingerprint": version["fingerprint"], "created": utc_now(),
            "data_kind": kind, "dataset_id": data["id"], "outcome_count": len(result["outcomes"])}
    measurements = _calibration_measurements(comparisons, version["design"]["time_points"])
    artifact = {**result, **meta, "checked": True, "comparisons": comparisons, "measurements": measurements}
    with file_lock(_folder(store, project) / "project.lock", blocking=True):
        current = lifecycle.load(store, project["id"])
        _required_version(store, current, version["fingerprint"])
        records = current.setdefault("lab_runs", [])
        if not any(entry["id"] == identifier for entry in records):
            write_json(_path(store, current, kind, "runs", identifier), artifact)
            records.append(meta)
            if kind == "real":
                complete = any(outcome["role"] == "primary" and any(
                    test.get("role") == "primary" and test.get("p") is not None for test in outcome["tests"])
                    for outcome in result["outcomes"])
                current["stages"]["analyse"] = {"status": "done" if complete else "needs attention",
                    "summary": "Analysis saved for the locked design." if complete else "Review the primary outcome and its assumptions."}
            write_json(_folder(store, project) / "project.json", current)
    return result_view(store, lifecycle.load(store, project["id"]), identifier)


def result_view(store, project, identifier):
    from . import orthology

    _, result = _get(store, project, "runs", "lab_runs", identifier)
    public = {key: value for key, value in result.items() if key not in ("measurements", "checked")}
    public["comparisons"] = [{key: value for key, value in entry.items() if key != "measurement"}
                             for entry in result["comparisons"]]
    public["calibration"] = virtual_mouse.calibrated_context(store.root)
    public["translation"] = orthology.translate(store, project, result)
    return public


def calibrate(store, project, identifier):
    with file_lock(_folder(store, project) / "project.lock", blocking=True):
        project = lifecycle.load(store, project["id"])
        path, artifact = _get(store, project, "runs", "lab_runs", identifier)
        if artifact["data_kind"] != "real":
            raise ValueError("Calibration uses checked real measurements.")
        _required_version(store, project, artifact["fingerprint"])
        eligible = [entry for entry in artifact["comparisons"] if entry["eligible"]]
        if not eligible:
            raise ValueError("No eligible real measurements were collected after a matching forecast was registered.")
        saved = store.root / "virtual-mouse" / "calibration.json"
        summary = virtual_mouse.calibrated_context(store.root)
        check = {"artifact": str(path.relative_to(_folder(store, project))),
                 "data_digest": hashlib.sha256(path.read_bytes()).hexdigest()}
        for entry in eligible:
            rows = read_json(saved).values() if saved.is_file() else ()
            if any(r["measurement_id"] == entry["measurement_id"] for r in rows):
                continue
            summary = virtual_mouse.record_calibration(store.root, entry["forecast_id"], check,
                                                       measurement_id=entry["measurement_id"])
    return summary


def _virtual_result(store, project, identifier):
    version = _version(store, project)
    if not version:
        raise FileNotFoundError("Simulation")
    run = design_workflow.simulation_state(store, project).get("last_run")
    if not run or identifier != run["id"] or not run["cohort_count"] or run.get("sources_changed"):
        raise FileNotFoundError("Simulation")
    rows = csv.DictReader(io.StringIO(design_workflow.dataset(_folder(store, project), identifier).decode()))
    endpoint = run["endpoint"]
    groups = [arm["name"] for arm in version["design"]["arms"]]
    visit = f"Day {run['day']:g}"
    cohort_groups = [run["control"], *sorted(run["predictions"])]
    animals = {f"SIM-{index}-{animal}": group for index, group in enumerate(cohort_groups, 1)
               for animal in range(1, run["n"] + 1)}
    column = design_workflow._csv_cell(endpoint)
    points = []
    for row in rows:
        animal = row.get("animal_id")
        group = animals.get(animal)
        if group and row.get("data_kind") == virtual_mouse.STAMP and row.get("group") == design_workflow._csv_cell(group):
            points.append({"animal_id": animal, "group": group, "time_point": visit, "value": float(row[column])})
    summaries = []
    for group in groups:
        values = [row["value"] for row in points if row["group"] == group]
        if values:
            summaries.append({"group": group, "time_point": visit, "n": len(values), "mean": statistics.mean(values),
                              "sd": statistics.stdev(values) if len(values) > 1 else None})
    scale = next(iter(run["predictions"].values())).get("scale")
    unit = "%" if scale == "percentage_points" else next(iter(run["predictions"].values())).get("unit") or ""
    return {"data_kind": "simulated", "data_label": virtual_mouse.STAMP, "groups": groups, "time_points": [visit],
            "outcomes": [{"outcome": endpoint, "assay": "continuous", "assessment_time": visit, "plot_unit": unit,
                          "analysis_unit": unit, "plot_points": points, "group_summaries": summaries, "tests": []}]}


def figure(store, project, source, identifier, format, query):
    from . import figures

    if format not in ("svg", "png", "pdf", "legend"):
        raise ValueError("Choose SVG, PNG, PDF or figure legend.")
    if source == "virtual":
        result = _virtual_result(store, project, identifier)
    elif source == "lab":
        _, result = _get(store, project, "runs", "lab_runs", identifier)
    else:
        raise ValueError("Choose a lab analysis or a simulated preview.")
    options = parse_qs(query, max_num_fields=8)
    rendered = figures.render(result, options.get("outcome"), annotate=options.get("annotate", []) == ["1"])
    return rendered[format], result["data_kind"]
