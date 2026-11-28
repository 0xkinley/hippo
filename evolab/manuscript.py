"""Versioned, provenance-checked drafts based on saved analyses."""

from collections import Counter, defaultdict, deque
from contextlib import ExitStack
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version as package_version
import json
import re
import sys
from uuid import uuid4

from . import (ai_gateway, openai_review, clinical_design, clinical_manuscript, design_workflow, evidence, experiment_design,
               journey, journey_changes, journey_history, lab_workflow,
               lifecycle, manuscript_text as text, orthology, study_types)
from . import hosting, request_jobs
from .storage import file_lock, read_json, utc_now, write_json

AUTHOR = "hippo template"
RESEARCHER = "Written by you (researcher)"
OUTLINES = {
    "introduction": ("Summarize only what the included studies found.", "Explain what remains uncertain.",
                     "Connect the evidence gap to the locked research question."),
    "discussion": ("Start with the main result and its uncertainty.", "Compare studies with comparable groups and visits.",
                   "Describe pre-experiment simulation separately from observations.",
                   "Discuss human evidence, limitations and which conclusions need more evidence."),
}
FACT_TOKENS = re.compile(r"[^\W_]+|<=|>=|!=|[=<>±+/×÷−–-]|[≤≥≠≈%]")
RICH_LINK = re.compile(r"<\s*[A-Za-z!/][^>]*>|\[[^\]\n]+\]\s*\(")
SCHEMA = {"type": "object", "additionalProperties": False,
          "properties": {"text": {"type": "string", "minLength": 1, "maxLength": 12000}}, "required": ["text"]}
OUTLINE_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["outline"],
                  "properties": {"outline": {"type": "array", "minItems": 2, "maxItems": 6,
                                             "items": {"type": "string", "minLength": 1, "maxLength": 400}}}}
STYLES = ("vancouver", "apa")
MAX_PARAGRAPHS = 120


def _location(store, project):
    return lifecycle.project_dir(store, project["id"]) / "manuscripts"


def _current(folder):
    marker = folder / "current.json"
    if not marker.is_file():
        return None
    return read_json(folder / (read_json(marker)["id"] + ".json"))


def _work_record(folder):
    path = folder / "job.json"
    return read_json(path) if path.is_file() else None


def _job(folder):
    job = _work_record(folder)
    if job and job["status"] == "running":
        try:
            with file_lock(folder / "worker.lock"):
                latest = _work_record(folder)
                if latest["status"] == "running":
                    latest = {**latest, "status": "stopped", "message": "The wording edit stopped. The saved paragraph is unchanged."}
                return request_jobs.with_rate_message(latest)
        except BlockingIOError:
            pass
    return request_jobs.with_rate_message(job)


def _profile(store):
    return store.root / "manuscript-methods.json"


def _housing(store):
    path = _profile(store)
    return read_json(path) if path.is_file() else {}


def _software():
    versions = {"Python": ".".join(map(str, sys.version_info[:3]))}
    for package in ("numpy", "scipy", "statsmodels", "matplotlib"):
        try:
            versions[package] = package_version(package)
        except PackageNotFoundError:
            pass
    return versions


def _versions(store, project):
    if project.get("study_type") == study_types.CLINICAL:
        return clinical_design._verified(project)["versions"]
    return experiment_design.state(store, project["id"])["versions"] if project.get("study_type") == study_types.DEFAULT else []


def _runs(project, version):
    catalogue = "clinical_runs" if project.get("study_type") == study_types.CLINICAL else "lab_runs"
    choices = lab_workflow._catalogue(project, catalogue, version) if version else []
    return sorted([choice for choice in choices if choice["data_kind"] in lab_workflow.DATA_KINDS],
                  key=lambda row: (row["data_kind"] == "real", row["created"]), reverse=True)


def state(store, project):
    project = lifecycle.load(store, project["id"])
    versions = _versions(store, project)
    version = versions[-1] if versions else None
    folder = _location(store, project)
    choices = _runs(project, version)
    draft = _current(folder) if version else None
    reviews = {}
    if draft:
        from .agents import claim_gate, panel
        draft["current"] = (draft["fingerprint"] == version["fingerprint"] and draft["review_id"] == project.get("review_id")
                            and _same_evidence_source(draft, journey.evidence_source(store, project))
                            and _has_methods_disclosures(project, draft))
        if not draft["current"]:
            draft["publication_ready"] = False
        sections = claim_gate.status(store, project, draft)
        claim_gate.apply_status(draft, sections)
        _disclosure(draft, all(s["status"] == "accepted" for s in draft["sections"]))
        reviews = {"claims":sections, "panel":panel.status(store,project)}
    job = _job(folder)
    clinical = project.get("study_type") == study_types.CLINICAL
    reason = "" if choices else ("Save an aggregate analysis from the locked chart-review protocol to start writing."
                                 if clinical else "Save an analysis from the locked design to start writing.")
    return {"available": bool(choices), "reason": reason, "writing_reviews":reviews,
            "study_type": project.get("study_type", study_types.DEFAULT), "runs": [
        {key: row[key] for key in ("id", "data_kind", "created")} for row in choices],
            "draft": draft, "housing": {} if clinical else _housing(store),
            "job": job if draft and job and job["draft_id"] == draft["id"] else None,
            "originality_note": text.ORIGINALITY_NOTE}


def _analysis(store, project, choice):
    if project.get("study_type") == study_types.CLINICAL:
        from . import clinical_workflow

        digest, result = clinical_workflow.manuscript_result(store, project, choice)
        source = result.get("source", {})
        if (result.get("data_kind") != choice["data_kind"] or source.get("data_kind") != choice["data_kind"] or
                source.get("dataset_fingerprint") != choice["dataset_fingerprint"] or
                source.get("design_fingerprint") != choice["fingerprint"]):
            raise ValueError("Choose a verified aggregate analysis from this project's locked chart-review protocol.")
        return digest, {**result, "study_type": study_types.CLINICAL}
    path = lab_workflow._path(store, project, choice["data_kind"], "runs", choice["id"])
    raw = path.read_bytes()
    result = json.loads(raw)
    if (result.get("checked") is not True or result.get("data_kind") != choice["data_kind"] or
            result.get("data_kind") not in lab_workflow.DATA_KINDS or result.get("id") != choice["id"] or
            result.get("fingerprint") != choice["fingerprint"] or result.get("design_fingerprint") != choice["fingerprint"]):
        raise ValueError("Choose a verified analysis from this project's locked design.")
    if project.get("demo") and result["data_kind"] != "synthetic":
        raise ValueError("Demo projects support synthetic practice analyses only.")
    return sha256(raw).hexdigest(), result


def _paragraph(value, kind="template", by=AUTHOR, identifier=None):
    return {"id": identifier or uuid4().hex[:16], "text": value, "by": by, "kind": kind}


def _note(kind, title, **metadata):
    return {"kind": kind, "title": title, **metadata}


def _section_sources(key, draft, section):
    notes = []
    if key in {"figures", "results", "methods", "abstract"}:
        title = "Saved aggregate chart-review analysis" if draft.get("study_type") == study_types.CLINICAL else "Saved lab analysis"
        notes.append(_note("analysis", title, id=draft["run_id"]))
    if key in {"methods", "introduction", "abstract"}:
        notes.append(_note("design", f"Locked design version {draft['version']}"))
    if key == "discussion":
        notes.append(_note("review", "Saved study checks and translation evidence"))
    ids = dict.fromkeys(pmid for row in section["paragraphs"] for pmid in text.CITATION.findall(row["text"]))
    records = {row["pmid"]: row for row in draft["source_records"]}
    if key == "references":
        ids = dict.fromkeys(row["pmid"] for row in draft["citations"])
    notes.extend(_note("paper", records[pmid]["title"], pmid=pmid, url=_pubmed_url(pmid)) for pmid in ids)
    return notes


def _pubmed_url(pmid):
    return f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"


def _refresh(draft, records, analysis, source_text):
    sections = draft["sections"]
    ids = dict.fromkeys(pmid for section in sections if section["id"] != "references"
                        for paragraph in section["paragraphs"]
                        for pmid in text.citation_ids(paragraph["text"], records))
    draft["citations"] = [{**{k: records[pmid][k] for k in ("pmid", "title", "author", "date", "journal")},
                           "number": index, "url": _pubmed_url(pmid)} for index, pmid in enumerate(ids, 1)]
    references = _section(draft, "references")
    bibliography = [text.reference_text(records[pmid], draft["citation_style"], index) for index, pmid in enumerate(ids, 1)]
    if not bibliography:
        bibliography = ["No included papers are cited in this draft."]
    if [row["text"] for row in references["paragraphs"]] != bibliography:
        if references["paragraphs"]:
            _archive(references)
        references.update(paragraphs=[_paragraph(value) for value in bibliography], status="draft")
        references.pop("accepted_at", None)
    for section in sections:
        key = section["id"]
        section["sources"] = _section_sources(key, draft, section)
        if key != "references":
            for paragraph in section["paragraphs"]:
                _validate(key, paragraph["text"], records, analysis)
            section["warnings"] = text.originality(section["paragraphs"], {pmid: records[pmid] for pmid in ids}, source_text)
    all_accepted = all(section["status"] == "accepted" for section in sections)
    draft["publication_ready"] = analysis["data_kind"] == "real" and all_accepted and draft["review_verdict"] != "reject"
    _disclosure(draft, all_accepted)


def _writing_tools(draft):
    tools = {}
    for section in draft["sections"]:
        for version in [*section.get("history", ()), section]:
            credits = [(p["by"], p.get("ai_provider"), p.get("model_version"))
                       for p in version["paragraphs"] if p["kind"] in {"ai-edited", "brief"}]
            if version.get("outline_by"):
                credits.append((version["outline_by"], version.get("outline_provider"), version.get("outline_model_version")))
            for credit, provider, model_version in credits:
                if openai_review.is_author(credit):
                    model = credit.split(" (", 1)[0]
                    provider = provider or ("OpenAI" if "(OpenAI API," in credit else None)
                    tools[model, provider, model_version] = {"model": model, "provider": provider, "model_version": model_version}
    return list(tools.values())


def disclosure_details(store, project, draft_id, revision):
    draft = _current(_location(store, project))
    if not draft or draft["id"] != draft_id or draft["revision"] != revision:
        raise ValueError("Reopen disclosure details for the current manuscript revision.")
    return {"tools": _writing_tools(draft)}


def _disclosure(draft, accepted):
    assistance = (" AI writing assistance in hippo was used in preparing this manuscript." if _writing_tools(draft) else
                  " No AI writing assistance in hippo was recorded for this manuscript.")
    review = (" A researcher explicitly accepted each section in this workspace." if accepted else
              " The authors still need to check the draft and approve its sections.")
    provenance = ("hippo generated draft text from the locked chart-review protocol, included literature, and aggregate analyses."
                  if draft.get("study_type") == study_types.CLINICAL else
                  "hippo generated draft text from the saved research records.")
    draft["ai_disclosure"] = (provenance + assistance + review +
                              " The authors are responsible for the manuscript. Check the journal's policy on AI disclosure.")


def _style(value):
    if value not in STYLES:
        raise ValueError("Choose Vancouver or APA references.")
    return value


def _section(draft, key):
    section = next((section for section in draft["sections"] if section["id"] == key), None)
    if section is None:
        raise ValueError("Choose a section of the manuscript.")
    return section


def _safe_text(value, limit=28000):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError("Enter a section of up to 28,000 characters.")
    if any(ord(character) < 32 and character not in "\n\t\r" for character in value):
        raise ValueError("The manuscript contains a control character.")
    return value.replace("\r\n", "\n").replace("\r", "\n").strip()


def _split(value):
    paragraphs = [" ".join(part.split()) for part in re.split(r"\n\s*\n", _safe_text(value)) if part.strip()]
    if len(paragraphs) > MAX_PARAGRAPHS:
        raise ValueError(f"Use at most {MAX_PARAGRAPHS} paragraphs per section.")
    return paragraphs


def _validate(key, value, records, analysis):
    if RICH_LINK.search(value):
        raise ValueError("Manuscript paragraphs use plain text and the project citation form.")
    text.citation_ids(value, records)
    if analysis["data_kind"] != "real" and key in {"figures", "results", "abstract"}:
        if value != {"figures": text.PRACTICE_FIGURES, "results": text.PRACTICE_RESULTS, "abstract": text.PRACTICE_ABSTRACT}[key]:
            raise ValueError("Save and select an analysis of observed measurements before writing these sections.")
    if key in {"results", "abstract"}:
        if analysis.get("study_type") == study_types.CLINICAL:
            clinical_manuscript.check_result_numbers(value, analysis)
        else:
            text.check_result_numbers(value, analysis)
        if text.SIMULATION_WORDS.search(value):
            raise ValueError("Discuss pre-experiment simulation in Methods or Discussion, separate from observed results.")


def _project_text(version, rows):
    if "protocol" in version:
        source = [("the locked chart-review protocol", value) for value in version["protocol"].values()]
    else:
        design = version["design"]
        source = [("the locked design", design.get("question", ""))]
        source.extend(("the locked design", design.get(key, "")) for key in ("randomisation", "blinding", "exclusions", "humane_endpoints"))
    for row in rows:
        source.extend((f"the saved finding from PMID {row['pmid']}", finding.get("quote", ""))
                      for finding in row.get("findings", ()) if finding.get("quote"))
    return source


def _evidence_rows(store, project, records):
    _, rows = design_workflow.current_evidence(store, project)
    return sorted((row for row in rows if row["pmid"] in records and evidence.usable(row)), key=lambda row: row["pmid"])


def _methods_disclosures(project):
    return text.post_data_disclosures(journey_changes.post_data_changes(project))


def _has_methods_disclosures(project, draft):
    present = Counter(row["text"] for row in _section(draft, "methods")["paragraphs"])
    return Counter(_methods_disclosures(project)) <= present


def _same_evidence_source(draft, source):
    fingerprint = (source or {}).get("fingerprint")
    return "journey_source" not in draft or (draft["journey_source"] or {}).get("fingerprint") == fingerprint


def _matched_simulation(store, project, result):
    if result["data_kind"] != "real":
        return None
    forecasts = {item["forecast_id"] for item in result.get("comparisons", ()) if item.get("eligible")}
    if not forecasts:
        return None
    return next((run for run in reversed(journey.simulations(store, project))
                 if run["fingerprint"] == result["design_fingerprint"] and run.get("scenario", {}).get("preregistered")
                 and {p.get("forecast_id") for p in run["predictions"].values()} & forecasts), None)


def _pinned(store, project, draft):
    versions = _versions(store, project)
    version = versions[-1] if versions else None
    if not version or draft["fingerprint"] != version["fingerprint"]:
        raise ValueError("The locked design changed. Start a new draft for the current analysis.")
    if draft["review_id"] != project.get("review_id") or not _same_evidence_source(draft, journey.evidence_source(store, project)):
        raise ValueError("The evidence review changed. Start a new draft against the current review.")
    if not _has_methods_disclosures(project, draft):
        raise ValueError("Study planning changed after real data were analysed. Start a new draft to disclose the changes in Methods.")
    choice = next((row for row in _runs(project, version) if row["id"] == draft["run_id"]), None)
    if not choice:
        raise ValueError("The saved analysis is unavailable.")
    digest, result = _analysis(store, project, choice)
    if digest != draft["analysis_digest"]:
        raise ValueError("The saved analysis changed. Start a new draft from the current record.")
    current = text.sources(store, project)
    records = {}
    for source in draft["source_records"]:
        pmid = source["pmid"]
        if pmid not in current or current[pmid]["digest"] != source["digest"]:
            raise ValueError("An included source changed. Start a new draft against the current review.")
        records[pmid] = current[pmid]
    rows = _evidence_rows(store, project, records)
    if experiment_design._hash(rows) != draft["evidence_digest"]:
        raise ValueError("A saved evidence finding changed. Start a new draft against the current review.")
    return versions, result, records, rows


def _require_revision(draft, revision):
    if not draft or type(revision) is not int or draft["revision"] != revision:
        raise ValueError("The draft changed. Reload before trying again.")


def _stage(store, project, draft):
    stages = project["stages"]
    done = draft["publication_ready"]
    stages["write"] = {"status": "done" if done else "in progress",
                       "summary": "Manuscript sections accepted." if done else "Manuscript draft saved for author review."}
    write_json(lifecycle.project_dir(store, project["id"]) / "project.json", project)


def _persist(store, project, folder, draft):
    draft["updated_at"] = utc_now()
    write_json(folder / (draft["id"] + ".json"), draft)
    _stage(store, project, draft)


def generate(store, project, payload):
    folder = _location(store, project)
    identifier = project["id"]
    style = _style(payload.get("citation_style", "vancouver"))
    with file_lock(folder.parent / "project.lock", blocking=True), file_lock(folder / "state.lock", blocking=True), ExitStack() as locks:
        project = lifecycle.load(store, identifier)
        clinical = project.get("study_type") == study_types.CLINICAL
        if clinical:
            locks.enter_context(file_lock(lifecycle.evidence_dir(store, project) / "evidence.lock", blocking=True))
        versions = _versions(store, project)
        version = versions[-1] if versions else None
        run_id = payload.get("run_id")
        choice = next((row for row in _runs(project, version) if row["id"] == run_id), None)
        if not choice:
            raise ValueError("Choose a saved analysis from the current locked study.")
        evidence_source = journey.evidence_source(store, project)
        previous = _current(folder)
        if previous:
            _require_revision(previous, payload.get("revision"))
            if (previous["run_id"] == run_id and previous["fingerprint"] == version["fingerprint"] and
                    previous["review_id"] == project.get("review_id") and _has_methods_disclosures(project, previous)
                    and _same_evidence_source(previous, evidence_source)
                    and not payload.get("new_draft")):
                return state(store, project)
        if clinical and (blocker := clinical_design.collection_blocker(store, project)):
            raise ValueError(blocker)
        digest, result = _analysis(store, project, choice)
        records = text.sources(store, project)
        rows = _evidence_rows(store, project, records)
        translation = orthology.translate(store, project, result) if records and not clinical else None
        if translation:
            translation = {**translation, "outcomes": [
                {**item, "evidence": [entry for entry in item["evidence"] if entry.get("id") in records]}
                for item in translation["outcomes"]]}
        details = {} if clinical else _housing(store)
        changes = journey_changes.post_data_changes(project)
        if clinical:
            from . import clinical_assets
            software = clinical_assets.software(result["source"]["code_version"])
            paragraphs = clinical_manuscript.draft_text(version, result, records, rows, versions, software,
                                                        post_data_changes=changes)
            title, figures, outlines = project["question"], clinical_manuscript.figure_plan(result), clinical_manuscript.OUTLINES
            review_verdict, publication_note = clinical_manuscript.publication_review(version, result)
            reporting = {"reporting_checklist": "STROBE", "strobe": clinical_manuscript.checklist(version, result),
                         "local_ai_available": False, "remote_release_available": False, "publication_note": publication_note}
            reporting["private_result_placeholders"] = [
                {"label": slot["label"], "marker": slot["marker"]} for slot in clinical_manuscript.protected_results(result)]
        else:
            software = _software()
            paragraphs = text.draft_text(version, result, records, rows, translation, versions, software, details,
                                         post_data_changes=changes, simulation=_matched_simulation(store, project, result))
            title, figures, outlines = version["design"]["title"], text.figure_plan(result), OUTLINES
            reporting = {"arrive": version["design"].get("arrive", [])}
            review_verdict = result.get("reviewer", {}).get("verdict", "reject")
        from . import study_brief

        upstream = version.get("journey_source") or {}
        brief = next((item for item in study_brief.verified_versions(project)
                      if upstream.get("stage") == "frame" and item["fingerprint"] == upstream.get("fingerprint")), None)
        if brief:
            paragraphs["introduction"].extend(text.brief_rationale(brief))
        if RICH_LINK.search(title):
            raise ValueError("Use a plain-text title on the locked design before starting a manuscript.")
        draft = {"id": uuid4().hex[:16], "revision": 1, "title": title, "data_kind": result["data_kind"],
                 "study_type": project.get("study_type", study_types.DEFAULT), **reporting,
                 "version": version["version"], "fingerprint": version["fingerprint"], "run_id": run_id,
                 "review_id": project.get("review_id"), "citation_style": style, "analysis_digest": digest,
                 "journey_source": evidence_source,
                 "evidence_digest": experiment_design._hash(rows),
                 "source_records": [{key: item[key] for key in ("pmid", "title", "digest")} for item in records.values()],
                 "figures": figures, "methods_details": details,
                 "software": software, "review_verdict": review_verdict, "created_at": utc_now(),
                 "sections": [{"id": key, "title": title, "status": "draft", "mode": "outline" if key in outlines else "draft",
                               "outline": outlines.get(key, ()), "paragraphs": [
                                   _paragraph(value["text"], kind="brief", by=value["by"])
                                   if isinstance(value, dict) else _paragraph(value) for value in paragraphs[key]],
                               "sources": [], "warnings": [], "history": [],
                               "read_only": key == "references" or result["data_kind"] != "real" and key in {"figures", "results", "abstract"}}
                              for key, title in text.LAYOUT]}
        _refresh(draft, records, result, _project_text(version, rows))
        if evidence_source:
            journey_history.archive(store, project, expected=evidence_source["fingerprint"])
        _persist(store, project, folder, draft)
        write_json(folder / "current.json", {"id": draft["id"]})
    return state(store, project)


def _archive(section):
    section["history"].append({"at": utc_now(), "status": section["status"], "paragraphs": section["paragraphs"],
                               "outline": section.get("outline", []), "outline_by": section.get("outline_by"),
                               "outline_provider": section.get("outline_provider"),
                               "outline_model_version": section.get("outline_model_version")})


def _replace_paragraphs(section, values):
    previous = defaultdict(deque)
    for row in section["paragraphs"]:
        previous[row["text"]].append(row)
    kept = {value for value in values if value in previous}
    replacements = []
    for index, value in enumerate(values):
        old = section["paragraphs"][index] if index < len(section["paragraphs"]) else None
        if previous[value]:
            replacements.append(previous[value].popleft())
        else:
            identifier = old["id"] if old and old["text"] not in kept else None
            replacements.append(_paragraph(value, "researcher", RESEARCHER, identifier))
    return replacements


def _methods_values(previous, raw):
    if not isinstance(raw, dict) or raw.keys() - text.METHOD_FIELDS.keys():
        raise ValueError("Supply the named reusable Methods fields.")
    updated = dict(previous)
    for key, value in raw.items():
        updated[key] = " ".join(_safe_text(value, 1800).split())
    return updated


def save(store, project, payload):
    folder = _location(store, project)
    with file_lock(folder.parent / "project.lock", blocking=True), file_lock(folder / "state.lock", blocking=True):
        project = lifecycle.load(store, project["id"])
        draft = _current(folder)
        _require_revision(draft, payload.get("revision"))
        versions, analysis, records, rows = _pinned(store, project, draft)
        section = _section(draft, payload.get("section"))
        key = section["id"]
        if "text" in payload and section["read_only"]:
            raise ValueError("This section is generated from the saved study.")
        edited = "text" in payload or "methods_details" in payload
        original = [row["text"] for row in section["paragraphs"]]
        values = _split(payload["text"]) if "text" in payload else list(original)
        if key == "results" and "text" in payload:
            if any(not any(slot["marker"] in paragraph for paragraph in values)
                   for slot in draft.get("private_result_placeholders", ())):
                raise ValueError("Keep the protected result placeholders in the saved draft. Complete them in your private copy.")
        updated_methods = None
        if "methods_details" in payload:
            if key != "methods" or project.get("study_type") == study_types.CLINICAL:
                raise ValueError("Reusable lab details are available in laboratory Methods.")
            previous = draft["methods_details"]
            updated_methods = _methods_values(previous, payload["methods_details"])
            for field, value in updated_methods.items():
                old_value = previous.get(field, "")
                if value != old_value:
                    old_text = text.method_details(field=field, value=old_value)
                    new_text = text.method_details(field=field, value=value)
                    if old_text in values:
                        values[values.index(old_text)] = new_text
                    else:
                        values.append(new_text)
        if (section["id"] == "methods" and draft.get("study_type") == study_types.CLINICAL
                and (receipt := clinical_manuscript.attestation_paragraph(analysis)) and receipt not in values):
            values.append(receipt)
        if key == "methods":
            missing = Counter(_methods_disclosures(project)) - Counter(values)
            values.extend(missing.elements())
        if edited and values != original:
            _archive(section)
            section.update(paragraphs=_replace_paragraphs(section, values), status="draft")
            section.pop("accepted_at", None)
            section.pop("accepted_warnings", None)
        if "citation_style" in payload:
            draft["citation_style"] = _style(payload["citation_style"])
        if updated_methods is not None:
            draft["methods_details"] = updated_methods
        _refresh(draft, records, analysis, _project_text(versions[-1], rows))
        if updated_methods is not None:
            profile = _profile(store)
            with file_lock(profile.with_suffix(".lock"), blocking=True):
                write_json(profile, _methods_values(_housing(store), payload["methods_details"]))
        draft["revision"] += 1
        _persist(store, project, folder, draft)
    return state(store, project)


def accept(store, project, payload):
    from .agents import claim_gate
    folder = _location(store, project)
    with file_lock(folder.parent / "project.lock", blocking=True), file_lock(folder / "state.lock", blocking=True):
        project = lifecycle.load(store, project["id"])
        draft = _current(folder)
        _require_revision(draft, payload.get("revision"))
        versions, analysis, records, rows = _pinned(store, project, draft)
        section = _section(draft, payload.get("section"))
        if not section["paragraphs"]:
            raise ValueError("Write the section before accepting it.")
        project_text = _project_text(versions[-1], rows)
        _refresh(draft, records, analysis, project_text)
        if section["warnings"] and payload.get("acknowledge_originality") is not True:
            raise ValueError("Review or acknowledge the flagged source wording before accepting this section.")
        claim_gate.enforce(store,project,draft,section)
        if section["status"] != "accepted":
            _archive(section)
            section.update(status="accepted", accepted_at=utc_now(), accepted_warnings=section["warnings"])
            draft["revision"] += 1
            _refresh(draft, records, analysis, project_text)
            _persist(store, project, folder, draft)
    return state(store, project)


def _snapshot(store, project, revision=None):
    project = lifecycle.load(store, project["id"])
    draft = _current(_location(store, project))
    if not draft:
        raise ValueError("Start a manuscript draft first.")
    if revision is not None:
        _require_revision(draft, revision)
    versions, analysis, records, rows = _pinned(store, project, draft)
    _refresh(draft, records, analysis, _project_text(versions[-1], rows))
    return draft, analysis


def for_export(store, project, revision=None, *, acknowledge_originality=False):
    from .agents import claim_gate
    draft, analysis = _snapshot(store, project, revision)
    claim_gate.apply_status(draft, claim_gate.status(store, project, draft))
    _disclosure(draft, all(s["status"] == "accepted" for s in draft["sections"]))
    if any(section["warnings"] and section.get("accepted_warnings") != section["warnings"]
           for section in draft["sections"]) and acknowledge_originality is not True:
        raise ValueError("Review or acknowledge flagged wording before exporting this draft.")
    from . import ai_display
    return ai_display.project(draft, identities=ai_display.identities(draft)), analysis


def for_figure(store, project, identifier, revision=None):
    draft, analysis = _snapshot(store, project, revision)
    spec = next((figure for figure in draft["figures"] if figure["id"] == identifier), None)
    if analysis["data_kind"] != "real" or not spec:
        raise FileNotFoundError("Manuscript figure unavailable.")
    return draft, spec, analysis


def render_text(draft, value):
    references = {row["pmid"]: row for row in draft["citations"]}

    def replace_citation(match):
        record = references[match.group(1)]
        if draft["citation_style"] == "apa":
            return f"({record.get('author') or record['title']}, {record.get('date') or 'n.d.'})"
        return f"[{record['number']}]"

    return text.CITATION.sub(replace_citation, value)


def _polish_paragraph(value, send, *, verified_results=None, usage=None):
    prompt = ("Revise only the wording of this manuscript paragraph for clarity. Preserve every quantity, "
              "sign, unit, comparison and [PMID] marker. Add no claims, headings or references. The JSON "
              "output contains a single field named text.")
    # Keep full-precision statistics in EvoLab. Only exact values from the pinned
    # analysis in an EvoLab-generated Results/Abstract paragraph may be substituted.
    # Researcher-entered text always goes through the gateway in its original form.
    quantities = {}
    if verified_results is not None and "EVOLABSTAT" not in value:
        def protect_statistic(match):
            token = match[0]
            if re.search(r"\d{7}", token) and text._normal_number(token) in verified_results:
                marker = f"EVOLABSTAT{len(quantities) + 1}END"
                quantities[marker] = token
                return marker
            return token
        value = text.NUMBER.sub(protect_statistic, value)
        prompt += " Preserve every EVOLABSTAT marker exactly."
    data_class = "lab_aggregate" if verified_results is not None else "user_text"
    content, model = ai_gateway.complete("Edit manuscript paragraph", [{"class": data_class, "text": value}],
                                         schema=SCHEMA, instructions=prompt, send=send, wire="generate", usage=usage)
    if not isinstance(content, dict) or set(content) != {"text"}:
        raise ValueError("The AI model returned a different format.")
    candidate = _safe_text(content["text"], 12000)
    if not candidate or len(_split(candidate)) != 1:
        raise ValueError("The AI model returned more than one paragraph.")
    for marker, number in quantities.items():
        candidate = candidate.replace(marker, number)
    return candidate, model


def _suggest_outline(section, send, *, usage=None):
    source = "\n\n".join(paragraph["text"] for paragraph in section["paragraphs"])
    guide = "\n".join(section["outline"])
    prompt = (f"Suggest a brief writing outline with key points for the {section['title']} section. Write two to six "
              "prompts for the author, using only the saved draft and guide. Preserve references as [PMID number] "
              "where appropriate. Do not introduce a claim, a number or a sample setting. Supply only the JSON "
              "field named outline.")
    parts = [{"class": "user_text", "data": {"guide": guide, "draft": source[:12_000]}}]
    content, model = ai_gateway.complete("Outline manuscript section", parts, schema=OUTLINE_SCHEMA, instructions=prompt,
                                         send=send, wire="generate", usage=usage)
    if not isinstance(content, dict) or set(content) != {"outline"}:
        raise ValueError("The AI model returned a different outline format.")
    points = content["outline"]
    if not isinstance(points, list) or not 2 <= len(points) <= 6:
        raise ValueError("The AI model returned an unsupported number of outline points.")
    points = [" ".join(_safe_text(point, 400).split()) for point in points]
    if not all(points) or len(set(points)) != len(points):
        raise ValueError("The AI model returned blank or repeated outline points.")
    return points, model


def _fixed_content(value):
    plain = text.CITATION.sub("", value).casefold()
    equivalents = {"≤": "<=", "≥": ">=", "≠": "!=", "−": "-"}
    return [equivalents.get(token, token) for token in FACT_TOKENS.findall(plain) if token not in {"a", "an", "the"}]


def _polish_worker(store, project, folder, draft, key, paragraph, owner, send):
    outline = paragraph is None
    job = {"draft_id": draft["id"], "section": key, "paragraph": paragraph["id"] if paragraph else None,
           "mode": "outline" if outline else "paragraph"}
    with owner, request_jobs.queue_ai_calls(folder / "job.json"):
        try:
            usage = {}
            if outline:
                value, model = _suggest_outline(_section(draft, key), send, usage=usage)
            else:
                prior = paragraph["text"]
                verified = None
                if paragraph["kind"] == "template" and key in {"results", "abstract"}:
                    _, analysis, _, _ = _pinned(store, project, draft)
                    verified = text.allowed_result_numbers(analysis)
                value, model = _polish_paragraph(prior, send, verified_results=verified, usage=usage)
                if text.CITATION.findall(value) != text.CITATION.findall(prior) or (
                        text._numbers(text.CITATION.sub("", value)) != text._numbers(text.CITATION.sub("", prior))):
                    raise ValueError("The AI model changed a number or citation.")
                if _fixed_content(value) != _fixed_content(prior):
                    raise ValueError("The AI model changed the reported wording beyond grammar and punctuation.")
            with file_lock(folder.parent / "project.lock", blocking=True), file_lock(folder / "state.lock", blocking=True):
                project = lifecycle.load(store, project["id"])
                latest = _current(folder)
                if latest["id"] != draft["id"] or latest["revision"] != draft["revision"]:
                    raise ValueError("The draft changed while the AI model was editing it.")
                versions, analysis, records, rows = _pinned(store, project, latest)
                section = _section(latest, key)
                by = openai_review.by(model)
                if outline:
                    for point in value:
                        text.citation_ids(point, records)
                        if text._numbers(text.CITATION.sub("", point)):
                            raise ValueError("The suggested outline introduced a number.")
                    _archive(section)
                    section.update(outline=value, outline_by=by, outline_provider=usage.get("provider"),
                                   outline_model_version=usage.get("model_version"))
                else:
                    _validate(key, value, records, analysis)
                if not outline and value != paragraph["text"]:
                    _archive(section)
                    section["paragraphs"] = [{**_paragraph(value, "ai-edited", by, row["id"]),
                                              "ai_provider": usage.get("provider"), "model_version": usage.get("model_version")}
                                             if row["id"] == paragraph["id"] else row for row in section["paragraphs"]]
                    section["status"] = "draft"
                    section.pop("accepted_at", None)
                    section.pop("accepted_warnings", None)
                if outline or value != paragraph["text"]:
                    _refresh(latest, records, analysis, _project_text(versions[-1], rows))
                    latest["revision"] += 1
                    _persist(store, project, folder, latest)
                write_json(folder / "job.json", {**job, "status": "done",
                                                  "message": "The suggested outline is ready to check." if outline else
                                                  "The wording edit is ready to check.", "finished": utc_now()})
        except (OSError, ValueError, TypeError, KeyError) as error:
            write_json(folder / "job.json", {**job, "status": "fallback",
                                              "message": str(error) if isinstance(error, ai_gateway.GatewayRefused) else
                                              "The wording edit could not be verified. The saved draft was kept.",
                                              "finished": utc_now()})


def polish(store, project, payload, *, send=None):
    folder = _location(store, project)
    owner = ExitStack()
    try:
        with file_lock(folder.parent / "project.lock", blocking=True), file_lock(folder / "state.lock", blocking=True):
            project = lifecycle.load(store, project["id"])
            if project.get("study_type") == study_types.CLINICAL:
                raise ValueError("Edit chart-review drafts directly. They use templates and have no model calls.")
            draft = _current(folder)
            _require_revision(draft, payload.get("revision"))
            _pinned(store, project, draft)
            section = _section(draft, payload.get("section"))
            key = section["id"]
            if section["read_only"]:
                raise ValueError("Choose an editable paragraph to polish.")
            mode = payload.get("mode", "paragraph")
            if mode not in ("outline", "paragraph") or mode == "outline" and key not in OUTLINES:
                raise ValueError("Outline suggestions are available for Introduction and Discussion.")
            paragraph = None if mode == "outline" else next(
                (row for row in section["paragraphs"] if row["id"] == payload.get("paragraph_id")), None)
            if mode == "paragraph" and paragraph is None:
                raise ValueError("Save the paragraph before polishing it.")
            if key == "methods" and paragraph["text"] in _methods_disclosures(project):
                raise ValueError("The recorded planning amendment disclosure is kept as written.")
            try:
                owner.enter_context(file_lock(folder / "worker.lock"))
            except BlockingIOError as error:
                raise ValueError("A manuscript edit is already running.") from error
            write_json(folder / "job.json", {"draft_id": draft["id"], "status": "running", "section": key, "mode": mode,
                                              "paragraph": paragraph["id"] if paragraph else None, "started": utc_now(),
                                              "message": "Suggesting an outline with the AI model." if mode == "outline" else
                                              "Polishing wording with the AI model."})
            hosting.start_worker(store, _polish_worker, store, project, folder, draft, key, paragraph, owner, send,
                                 name=f"manuscript-{draft['id']}")
    except BaseException:
        owner.close()
        raise
    return state(store, project)
