"""Store and serve only validated, disclosure-controlled browser results."""

import hashlib
import re
import secrets

from . import clinical_design, clinical_rates, clinical_schema, experiment_design, lifecycle
from .public_errors import PublicValidationError
from .storage import file_lock, read_json, utc_now, write_json


ATTESTATION = "I confirm this study has the approval stated above and I am authorised to access these records."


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
    return _folder(store, project) / "clinical-results" / (identifier + ".json")


def state(store, project, min_cell=5):
    locked = _lock(project)
    if not locked:
        return {"available": False, "reason": "Lock the chart-review protocol in Design to start practice or analyse records.",
                "fingerprint": None, "runs": []}
    runs = [entry for entry in reversed(project.get("clinical_runs", []))
            if entry["fingerprint"] == locked["fingerprint"]]
    rates = clinical_rates.state(store, project)
    if rates["protocol_notice"]:
        return {"available": False, "reason": rates["protocol_notice"], "fingerprint": locked["fingerprint"], "runs": runs}
    folder = _folder(store, project)
    salt_file = folder / "clinical-salt.json"
    with file_lock(folder / "project.lock", blocking=True):
        if not salt_file.exists():
            write_json(salt_file, secrets.token_hex(32))
        salt = read_json(salt_file)
    if not isinstance(salt, str) or not re.fullmatch(r"[0-9a-f]{64}", salt):
        raise ValueError("The project's dataset fingerprint key is unavailable.")
    return {"available": True, "locked": locked, "fingerprint": locked["fingerprint"],
            "protocol_version": locked["version"], "schema": clinical_schema.describe(locked),
            "salt": salt, "min_cell": min_cell, "observed_allowed": clinical_design.observed_allowed(locked),
            "attestation_text": ATTESTATION, "literature": rates["matches"], "runs": runs}


def manuscript_result(store, project, run):
    from . import clinical_analysis, clinical_results

    if run not in project.get("clinical_runs", []):
        raise ValueError("Choose a saved chart-review analysis.")
    locked = next((version for version in clinical_design._verified(project)["versions"]
                   if version["fingerprint"] == run["fingerprint"]), None)
    if not locked:
        raise ValueError("This analysis has no verified locked protocol.")
    saved = read_json(_run_path(store, project, run["id"]))
    if experiment_design._hash(saved) != run["digest"]:
        raise ValueError("This analysis failed its integrity check. Re-run the locked analysis.")
    package = saved["package"]
    result = clinical_results.validate_package(package, locked, package["min_cell"])
    if (package["data_kind"] != run["data_kind"] or package["dataset_fingerprint"] != run["dataset_fingerprint"]
            or (package["data_kind"] == "real" and not saved["attestation"])):
        raise ValueError("This analysis failed its integrity check. Re-run the locked analysis.")
    result["attestation"] = saved["attestation"]
    result["literature"] = clinical_analysis._compare_literature(result["incidence"], saved["literature"])
    return run["digest"], result


def result_view(store, project, identifier):
    from . import clinical_figures

    run = next((entry for entry in project.get("clinical_runs", []) if entry["id"] == identifier), None)
    if not run:
        raise ValueError("Choose a saved chart-review analysis.")
    _, result = manuscript_result(store, project, run)
    return {**result, "id": identifier, "created": run["created"], "dataset_fingerprint": run["dataset_fingerprint"],
            "min_cell": run["min_cell"], "figures": clinical_figures.available(result)}


def save_result(store, project, payload, *, min_cell, account):
    from . import clinical_results

    if set(payload) != {"package", "attested"} or type(payload["attested"]) is not bool or not isinstance(payload["package"], dict):
        raise ValueError("Submit only the browser's aggregate result package and attestation choice.")
    package = payload["package"]
    folder = _folder(store, project)
    with (file_lock(folder / "project.lock", blocking=True),
          file_lock(lifecycle.evidence_dir(store, lifecycle.load(store, project["id"])) / "evidence.lock", blocking=True)):
        current = lifecycle.load(store, project["id"])
        locked = _selected(current, package.get("protocol_fingerprint"))
        if blocker := clinical_design.collection_blocker(store, current):
            raise PublicValidationError(blocker)
        real = package.get("data_kind") == "real"
        if real and (not clinical_design.observed_allowed(locked) or not payload["attested"]):
            raise ValueError("Observed records require a locked ethics approval or waiver and your attestation.")
        if not real and payload["attested"]:
            raise ValueError("Synthetic practice does not require an ethics attestation.")
        try:
            clinical_results.validate_package(package, locked, min_cell)
        except (ValueError, TypeError, KeyError, IndexError, OverflowError, RecursionError):
            raise PublicValidationError("The package does not match the locked aggregate schema or its small-cell rules.") from None
        matches = clinical_rates._matches(current, locked, clinical_rates.catalog(store, current))
        user_hash = account if re.fullmatch(r"[a-f0-9]{64}", account) else hashlib.sha256(account.encode()).hexdigest()
        identifier = experiment_design._hash([package, matches, user_hash if real else None])[:16]
        path = _run_path(store, current, identifier)
        runs = current.setdefault("clinical_runs", [])
        previous = next((entry for entry in runs if entry.get("package_key", entry["id"]) == identifier), None)
        if previous:
            identifier = previous["id"]
        else:
            created = utc_now()
            receipt = {"text": ATTESTATION, "time": created, "user_hash": user_hash,
                       "protocol_fingerprint": locked["fingerprint"]} if real else None
            saved = {"package": package, "literature": matches, "attestation": receipt}
            metadata = {"id": identifier, "fingerprint": locked["fingerprint"], "data_kind": package["data_kind"],
                        "dataset_fingerprint": package["dataset_fingerprint"], "min_cell": min_cell,
                        "created": created, "digest": experiment_design._hash(saved)}
            write_json(path, saved)
            runs.append(metadata)
            if real:
                current["stages"]["analyse"] = {"status": "done", "summary": "Disclosure-controlled chart-review results saved."}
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
