"""Provenance-checked aggregate runs for the locked chart-review workflow."""

import re

from . import clinical_data, clinical_design, clinical_rates, experiment_design, lifecycle
from .storage import file_lock, read_json, utc_now, write_json


def _lock(project):
    versions = clinical_design._verified(project)["versions"]
    return versions[-1] if versions else None


def _selected(project, fingerprint):
    locked = _lock(project)
    if not locked or fingerprint != locked["fingerprint"]:
        raise ValueError("Reopen this page to use the current locked chart-review protocol.")
    return locked


def _folder(store, project):
    return lifecycle.project_dir(store, project["id"])


def _run_path(store, project, identifier):
    if not isinstance(identifier, str) or not re.fullmatch(r"[a-f0-9]{16}", identifier):
        raise ValueError("Choose a saved chart-review analysis.")
    return _folder(store, project) / "clinical-analysis" / (identifier + ".json")


def state(store, project):
    collection = clinical_data.state(store, project)
    datasets = {entry["id"]: entry for entry in collection["datasets"]}
    runs = []
    for run in reversed(project.get("clinical_runs", [])):
        if run["fingerprint"] == collection.get("fingerprint"):
            source = datasets.get(run["dataset_id"], {})
            runs.append({**run, **{key: source.get(key) for key in ("filename", "source", "row_count")}})
    runs.sort(key=lambda run: run["created"], reverse=True)
    return {**collection, "runs": runs}


def manuscript_result(store, project, run):
    _selected(project, run["fingerprint"])
    if run not in project.get("clinical_runs", []):
        raise ValueError("Choose a saved chart-review analysis.")
    result = read_json(_run_path(store, project, run["id"]))
    digest = experiment_design._hash(result)
    if digest != run["digest"]:
        raise ValueError("This analysis failed its integrity check. Re-run the locked analysis.")
    dataset = clinical_data.load_dataset(store, project, run["dataset_id"])
    if result["source"]["dataset_fingerprint"] != dataset["seal"]:
        raise ValueError("This analysis no longer matches its saved chart records. Re-run the locked analysis.")
    return digest, result


def result_view(store, project, identifier):
    from . import clinical_figures

    run = next((entry for entry in project.get("clinical_runs", []) if entry["id"] == identifier), None)
    if not run:
        raise ValueError("Choose a saved chart-review analysis.")
    _, result = manuscript_result(store, project, run)
    return {**result, "id": identifier, "figures": clinical_figures.available(result)}


def run(store, project, payload):
    from . import clinical_analysis

    locked = _selected(project, payload.get("fingerprint"))
    dataset = clinical_data.load_dataset(store, project, payload.get("dataset_id"))
    rates = clinical_rates.state(store, project)["matches"]
    result = clinical_analysis.analyse(locked, dataset, literature=rates)
    digest = experiment_design._hash(result)
    identifier = digest[:16]
    metadata = {"id": identifier, "fingerprint": locked["fingerprint"], "data_kind": dataset["data_kind"],
                "dataset_id": dataset["id"], "created": utc_now(), "digest": digest}
    folder = _folder(store, project)
    with file_lock(folder / "project.lock", blocking=True):
        current = lifecycle.load(store, project["id"])
        _selected(current, metadata["fingerprint"])
        runs = current.setdefault("clinical_runs", [])
        previous = next((entry for entry in runs if entry["id"] == identifier), None)
        if previous and previous["digest"] != digest:
            raise ValueError("This analysis conflicts with a saved result.")
        write_json(_run_path(store, current, identifier), result)
        if previous is None:
            runs.append(metadata)
            if dataset["data_kind"] == "real":
                current["stages"]["analyse"] = {"status": "done", "summary": "Analysis saved for the locked chart-review protocol."}
            write_json(folder / "project.json", current)
    return result_view(store, current, identifier)


def figure(store, project, identifier, plot, extension):
    from . import clinical_figures

    if extension not in {"svg", "pdf", "png", "legend"}:
        raise ValueError("Choose a supported figure format.")
    result = result_view(store, project, identifier)
    number = next((index for index, item in enumerate(result["figures"], 1) if item["id"] == plot), None)
    if number is None:
        raise ValueError("This figure has no supported results.")
    formats = () if extension == "legend" else (extension,)
    return clinical_figures.render(result, plot, figure_number=number, formats=formats)[extension], result["data_kind"]
