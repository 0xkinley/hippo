"""Upgrade stored browser results and the manuscripts derived from them before serving requests."""

import re

from . import clinical_analysis, clinical_design, clinical_manuscript, clinical_results, experiment_design, manuscript, manuscript_text
from .storage import read_json, utc_now, write_json


def _redactor(old, new, locked):
    """Match withdrawn quantities in author prose, including their browser and manuscript display precision."""
    removed, percentages = set(), set()

    def add(values, number):
        values.add(manuscript_text._normal_number(number))
        if isinstance(number, float):
            for precision in range(2, 16):
                values.add(manuscript_text._normal_number(format(number, f".{precision}g")))
            for precision in (1, 2, 3):
                rounded = manuscript_text._normal_number(format(number, f".{precision}f"))
                if rounded != rounded.to_integral_value():
                    values.add(rounded)

    def visit(before, after, path):
        if isinstance(before, dict):
            for key, value in before.items():
                if key != "confidence_level":
                    visit(value, after.get(key) if isinstance(after, dict) else None, (*path, key))
        elif isinstance(before, list):
            for i, value in enumerate(before):
                visit(value, after[i] if isinstance(after, list) and i < len(after) else None, path)
        elif type(before) in (float, int) and before != after:
            add(removed, before)
            if (path[0] == "incidence" and path[-1] in ("rate", "interval")) or path[-1] == "event_free":
                add(percentages, 100 * before)

    for section in ("comparison", "incidence", "paired", "survival", "flow"):
        visit(old.get(section), new.get(section), (section,))
    # Numeric components of a pinned citation or a literal study label are metadata.
    labels = [*locked["protocol"].values(), *old["group_labels"].values()]
    for item in locked.get("collection_fields", []):
        labels.extend((item.get("label"), item.get("unit")))
    labels = {label for label in labels if isinstance(label, str) and re.search(r"\d", label) and re.search(r"[a-z]", label, re.I)}
    literals = [manuscript_text.CITATION.pattern, *map(re.escape, sorted(labels, key=len, reverse=True))]
    tokens = re.compile("(?P<literal>" + "|".join(literals) + ")|(?P<number>" + manuscript_text.NUMBER.pattern + ")", re.I)

    def replace(match):
        raw = match.group("number")
        if raw is not None:
            number = manuscript_text._normal_number(raw.replace("−", "-"))
            if number in removed or (number in percentages and match.string[match.end():].lstrip().startswith("%")):
                return "{complete in local copy}"
        return match.group()

    return lambda value: tokens.sub(replace, value)


def _upgrade_drafts(folder, run, old, saved, locked, versions, digest):
    directory = folder / "manuscripts"
    if not directory.is_dir() or directory.is_symlink():
        return False
    marker = directory / "current.json"
    active = read_json(marker).get("id") if marker.is_file() and not marker.is_symlink() else None
    package = saved["package"]
    after = clinical_results.validate_package(package, locked, package["min_cell"])
    before = clinical_results._validate_package(old, locked, old["min_cell"], legacy=True)
    for result in (before, after):
        result["attestation"] = saved["attestation"]
        result["literature"] = clinical_analysis._compare_literature(result["incidence"], saved["literature"])
    slots = clinical_manuscript.protected_results(after)
    redact = _redactor(before, after, locked)
    reopen = False

    for file in directory.glob("*.json"):
        if file.is_symlink() or file.stem in ("current", "job"):
            continue
        draft = read_json(file)
        if draft.get("run_id") != run["id"]:
            continue
        if slots and file.stem == active:
            reopen = True
        if draft.get("analysis_digest") == digest:
            continue
        if draft.get("analysis_digest") == run["digest"]:
            draft["analysis_digest"] = digest
        draft["figures"] = clinical_manuscript.figure_plan(after)
        draft["private_result_placeholders"] = [{"label": s["label"], "marker": s["marker"]} for s in slots]
        if slots:
            # Recreate the original template with the original software citation. Keep
            # unrelated paragraphs, citations and edits, including their history.
            records = {source["pmid"]: source for source in draft["source_records"]}
            def template(result):
                return clinical_manuscript.draft_text(locked, result, records, [], versions, draft["software"])
            previous, current = template(before), template(after)
            for section in draft["sections"]:
                key = section["id"]
                discarded = set(previous[key]) - set(current[key])
                additions = [line for line in current[key] if line not in previous[key]]
                changed = False
                for version in [*section["history"], section]:
                    paragraphs = []
                    for paragraph in version["paragraphs"]:
                        if paragraph["kind"] == "template" and paragraph["text"] in discarded:
                            changed = True
                            continue
                        if key != "references" and (paragraph["kind"] != "template" or
                                (key in ("results", "abstract") and paragraph["text"] not in current[key])):
                            clean = redact(paragraph["text"])
                            changed |= clean != paragraph["text"]
                            paragraph["text"] = clean
                        paragraphs.append(paragraph)
                    version["paragraphs"] = paragraphs
                if additions:
                    section["paragraphs"].extend(manuscript._paragraph(value) for value in additions)
                    changed = True
                if changed:
                    section["warnings"] = []
                    section.pop("accepted_warnings", None)
                    section.pop("accepted_at", None)
                    section["status"] = "draft"
            draft["review_verdict"], draft["publication_note"] = clinical_manuscript.publication_review(locked, after)
            draft["publication_ready"] = False
            manuscript._disclosure(draft, False)
        draft["revision"] += 1
        draft["updated_at"] = utc_now()
        write_json(file, draft)
    return reopen


def upgrade(folder, project):
    """Project lock is held. A staged safe envelope makes each replacement restartable."""
    if project.get("study_type") != "clinical_retrospective":
        return
    results = folder / "clinical-results"
    archive = folder / "clinical-aggregate-archive"
    versions = clinical_design._verified(project)["versions"]
    protocols = {v["fingerprint"]: v for v in versions}
    if results.is_dir() and not results.is_symlink():
        catalogue = {r["id"]: r for r in project.get("clinical_runs", [])}
        for file in results.glob("*.json"):
            if file.is_symlink():
                continue
            run = catalogue.get(file.stem)
            staged = file.with_suffix(".upgrade")
            if run and staged.is_file() and not staged.is_symlink() and experiment_design._hash(read_json(staged)) == run["digest"]:
                staged.replace(file)
                continue
            saved = read_json(file)
            old = saved["package"]
            if old["version"] != 1:
                continue
            locked = protocols[old["protocol_fingerprint"]]
            if run and (run["digest"] != experiment_design._hash(saved)
                        or run["fingerprint"] != locked["fingerprint"]
                        or run["dataset_fingerprint"] != old["dataset_fingerprint"]
                        or run["min_cell"] != old["min_cell"]):
                raise ValueError("A stored clinical result failed its integrity check during the disclosure upgrade.")
            safe = {**saved, "package": clinical_results.upgrade_package(old, locked, old["min_cell"])}
            if run:
                digest = experiment_design._hash(safe)
                write_json(staged, safe)
                if _upgrade_drafts(folder, run, old, safe, locked, versions, digest):
                    project["stages"]["write"] = {"status": "in progress",
                        "summary": "Review the protected-result placeholders in the upgraded manuscript."}
                receipt = saved["attestation"]
                key = experiment_design._hash([safe["package"], saved["literature"], receipt["user_hash"] if receipt else None])
                run.update(digest=digest, package_key=key[:16])
                write_json(folder / "project.json", project)
                staged.replace(file)
            else:
                # A crash during the original save may have left an uncatalogued envelope.
                write_json(file, safe)

    if archive.is_dir() and not archive.is_symlink():
        for file in archive.glob("*.json"):
            if file.is_symlink():
                continue
            item = read_json(file)
            if item.get("version", 1) != 1:
                continue
            locked = protocols[item["protocol_fingerprint"]]
            old = {"version": 1, "code_version": "clinical-browser-1", "protocol_fingerprint": locked["fingerprint"],
                   "min_cell": item["min_cell"], "data_kind": item["data_kind"], "dataset_fingerprint": "0" * 64,
                   "aggregates": item["aggregates"], "figures": {}}
            safe = clinical_results.upgrade_package(old, locked, item["min_cell"], archive=True)
            write_json(file, {"version": safe["version"], "protocol_fingerprint": locked["fingerprint"],
                              "min_cell": safe["min_cell"], "data_kind": safe["data_kind"],
                              "provenance": "Pre-browser aggregate archive", "aggregates": safe["aggregates"]})
