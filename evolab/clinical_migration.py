"""Retire server-side chart snapshots before accepting dashboard requests."""

import logging
import re
import shutil

from . import clinical_design, experiment_design
from .storage import file_lock, read_json, write_json

_LOG = logging.getLogger(__name__)
_LEGACY_ANALYSIS_FIELDS = {
    "source", "data_kind", "data_label", "design_fingerprint", "group_labels", "by", "outcome",
    "outcome_window", "missing_data_plan", "flow", "table1", "missingness", "incidence",
    "incidence_notice", "comparison", "paired", "survival", "literature", "caveats",
}
_ROW_FIELDS = {"rows", "records", "patients", "record_code", "index_date", "patient_id", "mrn", "dob",
               "phone", "email", "address", "patient_name", "raw", "csv", "filename"}


def _contains_rows(value):
    if isinstance(value, list):
        return any(_contains_rows(item) for item in value)
    if isinstance(value, dict):
        # Public literature records were originally copied by the server. The archive omits that section.
        return bool(_ROW_FIELDS.intersection(value)) or any(_contains_rows(item) for item in value.values())
    return False


def _archive_aggregate(file, folder, catalogue, versions, min_cell):
    from . import clinical_results

    entry = catalogue.get(file.stem)
    if file.is_symlink() or not entry:
        return False
    try:
        previous = read_json(file)
        if set(previous) != _LEGACY_ANALYSIS_FIELDS or experiment_design._hash(previous) != entry["digest"]:
            return False
        if _contains_rows({k: v for k, v in previous.items() if k != "literature"}):
            return False
        # Unbinned event/censor times can represent individuals in the old format.
        if any(group["points"] for group in (previous.get("survival") or {}).get("groups", {}).values()):
            return False
        locked = versions[entry["fingerprint"]]
        if previous["source"]["design_fingerprint"] != locked["fingerprint"]:
            return False
        # Reuse the bounded aggregate projection. No old dataset digest becomes a browser HMAC.
        safe = clinical_results.make_package(previous, locked, "0" * 64, min_cell)
        clinical_results.validate_package(safe, locked, min_cell)
        archive = {"version": safe["version"], "provenance": "Pre-browser aggregate archive", "protocol_fingerprint": locked["fingerprint"],
                   "min_cell": min_cell, "data_kind": safe["data_kind"], "aggregates": safe["aggregates"]}
    except (ValueError, KeyError, TypeError, IndexError, OverflowError, RecursionError):
        return False
    write_json(folder / "clinical-aggregate-archive" / file.name, archive)
    return True


def _unlink_tree(path):
    if path.is_symlink() or path.is_file():
        path.unlink()
        return 1
    count = sum(file.is_file() or file.is_symlink() for file in path.rglob("*"))
    shutil.rmtree(path)
    return count


def migrate(root, min_cell):
    """Idempotent across single-user and hosted stores. Never open a chart snapshot."""
    workspaces = [root]
    users = root / "users"
    if users.is_dir() and not users.is_symlink():
        workspaces.extend(p for p in users.iterdir() if p.is_dir() and not p.is_symlink())
    counts = {"row_files": 0, "old_analyses": 0, "aggregate_archives": 0}
    for workspace in workspaces:
        research = workspace / "research"
        if not research.is_dir() or research.is_symlink():
            continue
        for folder in research.iterdir():
            if folder.is_symlink() or not folder.is_dir():
                continue
            rows, old = folder / "clinical-data", folder / "clinical-analysis"
            artifacts = (rows, old, folder / "clinical-results", folder / "clinical-aggregate-archive")
            if not any(p.exists() or p.is_symlink() for p in artifacts):
                continue
            with file_lock(folder / "project.lock", blocking=True):
                if rows.exists() or rows.is_symlink():
                    counts["row_files"] += _unlink_tree(rows)
                project_file = folder / "project.json"
                project = read_json(project_file) if project_file.is_file() and not project_file.is_symlink() else {}
                runs = project.get("clinical_runs", [])
                legacy = {item["id"]: item for item in runs if "dataset_fingerprint" not in item}
                if old.is_dir() and not old.is_symlink():
                    versions = {}
                    if legacy:
                        try:
                            versions = {v["fingerprint"]: v for v in clinical_design._verified(project)["versions"]}
                        except (TypeError, KeyError, ValueError):
                            # A broken history cannot substantiate any historical aggregate.
                            pass
                    for file in old.glob("*.json"):
                        if _archive_aggregate(file, folder, legacy, versions, min_cell):
                            counts["aggregate_archives"] += 1
                if legacy:
                    project["clinical_runs"] = [item for item in runs if item["id"] not in legacy]
                    if not project["clinical_runs"]:
                        for stage in ("analyse", "write"):
                            project["stages"][stage] = {"status": "not started",
                                "summary": "Choose the original chart file in your browser for a current analysis."}
                    marker = folder / "manuscripts" / "current.json"
                    if marker.is_file():
                        draft_id = read_json(marker).get("id", "")
                        if re.fullmatch(r"[a-f0-9]{16}", draft_id):
                            draft = marker.parent / (draft_id + ".json")
                            if draft.is_file() and read_json(draft).get("run_id") in legacy:
                                # Preserve author work, but never select an old draft as a current result.
                                marker.unlink()
                    write_json(project_file, project)
                if old.exists() or old.is_symlink():
                    counts["old_analyses"] += _unlink_tree(old)
                from . import clinical_disclosure_migration
                clinical_disclosure_migration.upgrade(folder, project)
    if any(counts.values()):
        _LOG.warning("Clinical migration removed %d record files and %d old analysis files; retained %d aggregate archives.",
                     counts["row_files"], counts["old_analyses"], counts["aggregate_archives"])
    return counts
