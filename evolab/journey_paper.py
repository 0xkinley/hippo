"""Read-only paper previews from the journey's saved sources."""

from . import clinical_manuscript, journey, journey_changes, journey_history, manuscript, manuscript_text, study_types


PARTS = {
    "ask": "Title and research question",
    "know": "Background and introduction",
    "frame": "Rationale, objectives and hypothesis",
    "design": "Methods",
    "simulate": "Expected results and power justification",
    "analyse": "Results, figures and tables",
    "write": "Discussion, limitations and abstract",
}
SECTION_TITLES = dict(manuscript_text.LAYOUT)


def meter(project, connection):
    parts = []
    lab = study_types.for_project(project)["simulate"]
    for stage, title in PARTS.items():
        if stage == "simulate" and not lab:
            continue
        artifact = connection["artifacts"].get(stage)
        stale = connection["staleness"][stage]["stale"]
        state = "stale" if stale else "ready" if artifact else "empty"
        parts.append({"stage": stage, "title": title, "state": state})
    return {"parts": parts, "ready": sum(part["state"] == "ready" for part in parts), "total": len(parts)}


def _sections(sections, reason="", *, by=manuscript.AUTHOR):
    output = []
    for key, paragraphs in sections:
        if paragraphs:
            parts = [part if isinstance(part, dict) else {"text": part, "by": by} for part in paragraphs]
            output.append({"title": SECTION_TITLES.get(key, key), "paragraphs": parts})
    return {"sections": output, "reason": reason}


def _analysis(store, project, versions, artifact):
    if artifact:
        for version in reversed(versions):
            choice = next((row for row in manuscript._runs(project, version) if row["id"] == artifact["id"]), None)
            if choice:
                _, result = manuscript._analysis(store, project, choice)
                return version, result
    return None, None


def _preview_know(store, project, artifact):
    data = journey_history.manuscript_rows(store, project, artifact["fingerprint"])
    if not data:
        return _sections((), "The evidence review for this version is unavailable.")
    rows, included = data
    paragraphs = manuscript_text.introduction(list(manuscript_text._paper_findings(rows, included)))
    return _sections((("introduction", paragraphs),),
                     "" if paragraphs else "The review has no included findings for the introduction yet.")


def preview(store, project, stage):
    if stage not in PARTS:
        raise ValueError("Choose a part of your paper to preview.")
    artifacts = journey.artifacts(store, project)
    artifact = artifacts.get(stage)
    if not artifact:
        return _sections((), "This part is waiting for its saved source.")
    if stage == "ask":
        return _sections((("Research question", [project["question"]]),), by="Researcher")
    if stage == "know":
        return _preview_know(store, project, artifact)
    if stage == "frame":
        from . import study_brief

        brief = next((version for version in study_brief.verified_versions(project)
                      if version["fingerprint"] == artifact["fingerprint"]), None)
        return (_sections(((PARTS["frame"], manuscript_text.brief_rationale(brief)),)) if brief
                else _sections((), "The saved brief is unavailable."))
    if stage == "write":
        draft = manuscript._current(manuscript._location(store, project))
        if not draft or draft["id"] != artifact["id"]:
            return _sections((), "The manuscript draft is unavailable.")
        return _sections((item["id"], [{"text": p["text"], "by": p.get("by") or "Unverified author"}
                                       for p in item["paragraphs"]]) for item in draft["sections"]
                         if item["id"] in {"discussion", "abstract"})

    clinical = project["study_type"] == study_types.CLINICAL
    versions = journey.design_versions(project)
    version, result = _analysis(store, project, versions, artifacts.get("analyse"))
    if stage == "simulate":
        if clinical:
            return _sections((), "Published comparison rates appear in the chart-review discussion when they are used.")
        run = next((record for record in journey.simulations(store, project) if record["id"] == artifact["id"]), {})
        methods = manuscript_text.simulation_methods(run)
        discussion = []
        if result and version["fingerprint"] in artifact["based_on"]:
            usable = {item["forecast_id"] for item in run.get("predictions", {}).values() if item.get("forecast_id")}
            discussion = manuscript_text.simulation_discussion(result, usable)
        return _sections((("methods", methods), ("discussion", discussion)),
                         "" if methods or discussion else "The saved simulation has no supported power estimate or observed comparison for the paper.")

    if stage == "design":
        locked = next((item for item in versions if item["fingerprint"] == artifact["fingerprint"]), None)
        if not locked:
            return _sections((), "The locked design is unavailable.")
        result = result if version == locked else None
        changes = journey_changes.post_data_changes(project)
        if clinical:
            software = {}
            if result:
                from . import clinical_assets

                software = clinical_assets.software(result["source"]["code_version"])
            paragraphs = clinical_manuscript.methods(locked, versions, software, result, post_data_changes=changes)
        else:
            paragraphs = manuscript_text._methods(locked, result, versions, manuscript._software(),
                                                  manuscript._housing(store), post_data_changes=changes,
                                                  simulation=manuscript._matched_simulation(store, project, result) if result else None)
        return _sections((("methods", paragraphs),))

    if not result:
        return _sections((), "The saved analysis is unavailable.")
    if clinical:
        paragraphs = clinical_manuscript.draft_text(version, result, {}, [], versions, {})
    else:
        paragraphs = manuscript_text.draft_text(version, result, {}, [], None, versions, {}, {})
    return _sections((key, paragraphs[key]) for key in ("results", "figures"))
