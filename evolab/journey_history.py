"""Read-only snapshots of completed evidence maps before their source records change."""

import re

from . import evidence, full_text_evidence, journey, lifecycle, opportunity_plan
from .storage import read_json, write_json


def _folder(store, project):
    return lifecycle.project_dir(store, project["id"]) / "journey" / "evidence"


def artifacts(store, project):
    return journey._read(_folder(store, project) / "index.json", [])


def _source(store, project, search):
    return journey._evidence(store, project, search, journey._question(project, search))


def _report(folder, manifest):
    rows = manifest["rows"]
    sources = manifest["sources"]
    report = evidence.gap_map(rows, trials=sources.get("trials", {}).get("matches", []),
                              geo=sources.get("geo", {}).get("matches", []), included_pmids=manifest["included"])
    full_text_evidence.apply_records(report, manifest["full_text"], rows)
    for plan in opportunity_plan.attach(folder, report["matrix"]).values():
        # Personal checkmarks remain with the working copy, not the evidence artifact.
        plan["completed"] = []
    if pmids := sorted(manifest.get("exceptions", [])):
        count = len(pmids)
        label = "paper was" if count == 1 else "papers were"
        report["reviewer"].append({"code": "screening-exceptions", "severity": "note",
            "message": f"{count} {label} included by researcher decision. See the screening decisions "
                       f"for the original assessment of PMID {', '.join(pmids)}."})
    return report


def _envelope(artifact, project, folder, manifest):
    snapshot = {"project_id": project["id"], "artifact": artifact, "manifest": manifest, "map": _report(folder, manifest)}
    return {**snapshot, "checksum": journey._hash(snapshot)}


def archive(store, project, *, expected=None):
    """Keep the current complete map under the caller's project lock before changing its inputs."""
    source = _source(store, project, journey._active_search(project))
    if expected is not None and (not source or source[0]["fingerprint"] != expected):
        raise ValueError("The evidence map changed before this output was saved. Reopen it before continuing.")
    if not source:
        return None
    artifact, evidence_folder, _, manifest = source
    fingerprint = artifact["fingerprint"]
    folder = _folder(store, project)
    path = folder / f"{fingerprint}.json"
    if path.is_file():
        _checked(read_json(path), project, fingerprint)
    else:
        write_json(path, _envelope(artifact, project, evidence_folder, manifest))
    index = folder / "index.json"
    history = artifacts(store, project)
    if not any(item["fingerprint"] == fingerprint for item in history):
        write_json(index, [*history, artifact])
    return artifact


def _checked(saved, project, fingerprint):
    if not isinstance(saved, dict) or any(not isinstance(saved.get(key), dict) for key in ("artifact", "manifest", "map")):
        raise ValueError("The saved evidence map failed its fingerprint check.")
    envelope = {key: value for key, value in saved.items() if key != "checksum"}
    artifact = envelope["artifact"]
    if (envelope.get("project_id") != project["id"] or artifact.get("fingerprint") != fingerprint
            or journey._hash(envelope["manifest"]) != fingerprint or journey._hash(envelope) != saved.get("checksum")):
        raise ValueError("The saved evidence map failed its fingerprint check.")
    return envelope


def _saved(store, project, fingerprint):
    if not isinstance(fingerprint, str) or not re.fullmatch(r"[a-f0-9]{64}", fingerprint):
        raise ValueError("Choose a version from the evidence map history.")
    path = _folder(store, project) / f"{fingerprint}.json"
    if path.is_file():
        return _checked(read_json(path), project, fingerprint)


def _matching_source(store, project, fingerprint):
    searches = [journey._active_search(project), *reversed(project.get("search_history", []))]
    for search in searches:
        source = _source(store, project, search)
        if source and source[0]["fingerprint"] == fingerprint:
            return source


def evidence_map(store, project, fingerprint):
    """Open the requested artifact, or rebuild it from an intact saved search with the same fingerprint."""
    if saved := _saved(store, project, fingerprint):
        return {key: saved[key] for key in ("artifact", "map")}
    if source := _matching_source(store, project, fingerprint):
        artifact, folder, _, manifest = source
        return {"artifact": artifact, "map": _report(folder, manifest)}
    raise ValueError("This map changed before its exact contents could be archived. Open Know to see the current evidence.")


def manuscript_rows(store, project, fingerprint):
    """Return the verified extracted rows and included PMIDs behind one evidence map."""
    saved = _saved(store, project, fingerprint)
    source = _matching_source(store, project, fingerprint) if not saved else None
    manifest = saved["manifest"] if saved else source[3] if source else None
    if manifest:
        return [row for row in manifest["rows"] if evidence.usable(row)], manifest["included"]
    return None
