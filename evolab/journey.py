"""The saved outputs that connect a project's stages and their provenance."""

from collections import defaultdict
from hashlib import sha256
import json
import re

from . import lifecycle, study_types
from .brief_design import BRIEF_TO_DESIGN as BRIEF_TO_DESIGN
from .storage import VIRTUAL_MOUSE_STAMP, read_json


_MISSING = {
    "ask": "Confirm your question and PubMed search terms in Ask.",
    "know": "Finish the literature search, screening and evidence extraction.",
    "frame": "Lock a study brief before handing it to Design.",
    "design": "Lock the design or chart-review protocol before continuing.",
    "simulate": "Save a simulation run for the locked design.",
    "analyse": "Save an analysis against the current locked study.",
    "write": "Accept all manuscript sections before exporting.",
}
_NEXT = {
    "ask": ("know", "Go ahead: search the evidence"),
    "know": ("frame", "Go ahead: frame a study from these gaps"),
    "frame": ("design", "Go ahead: design this study"),
    "design": ("simulate", "Go ahead: simulate outcomes"),
    "simulate": ("analyse", "Go ahead: analyse your data"),
    "analyse": ("write", "Go ahead: write it up"),
    "write": (None, "Export"),
}


def _read(path, default=None):
    try:
        return read_json(path)
    except FileNotFoundError:
        return default


def _hash(payload):
    from .experiment_design import _hash as canonical_hash

    return canonical_hash(payload)


def _artifact(stage, version, fingerprint, *, based_on=(), by, created, title, summary, **details):
    return {"stage": stage, "version": version, "fingerprint": fingerprint, "based_on": list(based_on),
            "by": by, "created": created, "title": title, "summary": summary, "href": stage, **details}


def design_versions(project):
    """Return the verified locked versions, without consulting or changing any draft."""
    from . import clinical_design, experiment_design

    try:
        saved = clinical_design._verified(project) if _clinical(project) else experiment_design._verified(project)
        return saved["versions"]
    except (KeyError, TypeError, ValueError):
        return []  # An unreadable lock must never create a handoff.


def _clinical(project):
    return project.get("study_type") == study_types.CLINICAL


def _active_search(project):
    return {"version": project.get("search_version", 1), "review_id": project.get("review_id"),
            "confirmed_at": project.get("confirmed_at"), "by": project.get("question_by"),
            "fields": project.get("question_structured"), "query": project.get("query")}


def _question(project, search):
    if not (search.get("confirmed_at") and search.get("fields") and search.get("query")):
        return None
    payload = {key: search.get(key) for key in ("version", "review_id", "fields", "query")}
    payload["question"] = project["question"]
    return _artifact("ask", search["version"], _hash(payload), by=search.get("by") or "Unverified author",
                     created=search["confirmed_at"], title="Confirmed question", summary=project["question"],
                     id=search["review_id"], reason=search.get("reason", ""))


def _evidence(store, project, search, question):
    from . import evidence, full_text_evidence, know_job, screening

    if not question or not search.get("review_id"):
        return None
    snapshot = {**project, "search_version": search["version"], "review_id": search["review_id"]}
    folder = lifecycle.evidence_dir(store, snapshot)
    saved = know_job._read_job(folder)
    if (saved["status"] not in ("done", "needs attention")
            or saved.get("review_id", search["review_id"]) != search["review_id"]):
        return None
    state = know_job._details(store, snapshot, folder, saved)
    review = store.root / "review-plans" / search["review_id"]
    coverage = state.get("coverage")
    if state["status"] != "done" and not coverage:
        return None
    snapshot_index = _read(review / "pubmed.json", {})
    if "records" not in snapshot_index:
        return None
    accepted = know_job.included_sources(store, snapshot) if snapshot_index["records"] else []
    included = {row["pmid"]: row["digest"] for row in accepted}
    rows = sorted(evidence.current_rows(folder, included), key=lambda row: row["pmid"])
    citations = [row for row in full_text_evidence._load(folder) if included.get(row["pmid"]) == row["digest"]]
    # Researcher reading-plan checkmarks do not alter the map or its findings.
    payload = {"question": question["fingerprint"], "included": included, "rows": rows, "full_text": citations,
               "sources": _read(folder / "know-sources.json", {}),
               "exceptions": [row["pmid"] for row in accepted if row.get("producer") == screening.RESEARCHER_PRODUCER]}
    details = {}
    summary = state.get("message", "Literature search, screening and extraction completed.")
    if coverage:
        verified = {row["pmid"] for row in rows if evidence.usable(row)}
        if len(verified) != coverage["verified"] or len(included) != coverage["included"]:
            return None
        # Keep PubMed record metadata for retraction and preprint checks, but no unverified extraction fields.
        metadata = ("pmid", "digest", "publication_types", "publication_updates", "publication_flags", "lab")
        rows = [row if row["pmid"] in verified else
                {**{key: row[key] for key in metadata if key in row}, "status": "needs attention", "by": "unverified"}
                for row in rows]
        citations = [row for row in citations if row["pmid"] in verified]
        payload.update(rows=rows, full_text=citations, unverified=sorted(included.keys() - verified))
        details["coverage"] = coverage
        summary = f"Evidence verified for {coverage['verified']} of {coverage['included']} included papers."
        if coverage["verified"] < coverage["included"]:
            summary += " The remaining papers are listed in Know for review."
        if unavailable := coverage.get("unavailable_sources"):
            payload["unavailable_sources"] = unavailable
            summary += f" Know could not reach {', '.join(unavailable)}."
    timestamps = [saved.get("updated"), snapshot_index.get("searched_at"), search.get("confirmed_at")]
    timestamps.extend(row.get("checked_at") for row in rows)
    timestamps.extend(row.get("updated", row.get("created")) for row in citations)
    source = _artifact("know", search["version"], _hash(payload), based_on=[question["fingerprint"]],
                       by="hippo evidence map", created=max(filter(None, timestamps)), title="Evidence map",
                       summary=summary, id=search["review_id"], **details)
    return source, folder, rows, payload


def design_source(store, project):
    """Record this exact source in new locks during the existing Design workflow."""
    search = _active_search(project)
    question = _question(project, search)
    known = _evidence(store, project, search, question)
    return known[0] if known else question if _clinical(project) else None


def brief_source(store, project, fingerprint=None):
    """Project the verified current brief as an exact Design input."""
    from . import study_brief

    return _brief_artifact(study_brief.locked(store, project, fingerprint))


def evidence_source(store, project):
    """Return the current complete map or a verified subset with explicit coverage."""
    search = _active_search(project)
    known = _evidence(store, project, search, _question(project, search))
    return known[0] if known else None


def _search_outputs(store, project, history):
    from . import journey_history

    history["know"].extend(journey_history.artifacts(store, project))
    reviews = []
    searches = [*project.get("search_history", []), _active_search(project)]
    for search in searches:
        question = _question(project, search)
        if question:
            history["ask"].append(question)
            known = _evidence(store, project, search, question)
            if known:
                history["know"][:] = [item for item in history["know"] if item["fingerprint"] != known[0]["fingerprint"]]
                history["know"].append(known[0])
                reviews.append(known[:3])
    history["know"].sort(key=lambda item: (item["version"], item["created"]))
    return reviews


def _record_source(history, source):
    stage = source.get("stage")
    if stage in ("ask", "know") and not any(
            item["fingerprint"] == source["fingerprint"] for item in history[stage]):
        history[stage].insert(0, dict(source))


def _brief_artifact(version):
    basis = version["based_on"]
    if isinstance(basis, dict):
        basis = [basis["evidence_fingerprint"]]
    return _artifact("frame", version["n"], version["fingerprint"], by=version["by"],
                     created=version["locked_at"], title="Locked study brief",
                     summary=version["brief"]["title"], based_on=basis, reason=version.get("reason", ""))


def _briefs(project, history):
    from . import study_brief

    evidence = {artifact["fingerprint"] for artifact in history["know"]}
    for version in study_brief.verified_versions(project):
        artifact = _brief_artifact(version)
        if evidence.intersection(artifact["based_on"]):
            history["frame"].append(artifact)


def _current_plan(store, project, folder, rows, design):
    from . import design_workflow, experiment_design

    matrix = design_workflow.design_context(lifecycle.project_dir(store, project["id"]), rows, full_text_folder=folder)
    plan_id = design.get("plan_id")
    try:
        _, refs = experiment_design._gap(matrix, plan_id, rows)
    except ValueError:
        return False
    return (not any(cell.get("gap_resolved") and cell["review"].get("plan_id") == plan_id
                    for row in matrix["rows"] for cell in row["cells"])
            and all(source["pmid"] in refs and source["digest"] == refs[source["pmid"]]["digest"]
                    for source in design.get("source_records", [])))


def _legacy_source(store, project, version, history, reviews):
    if _clinical(project):
        stage = "know" if version.get("know_status") == "done" else "ask"
        return next((item for item in reversed(history[stage]) if item["id"] == version.get("review_id")), None)
    design = version["design"]
    if design.get("plan_id"):
        for item, folder, rows in reversed(reviews):
            if item.get("created") and item["created"] > version["locked_at"]:
                continue
            if _current_plan(store, project, folder, rows, design):
                return item
    return None


def _designs(store, project, history, reviews, versions):
    for version in versions:
        source = version.get("journey_source")
        if source:
            _record_source(history, source)
        basis = version.get("journey_based_on")
        if basis is None:
            source = _legacy_source(store, project, version, history, reviews)
            basis = [source["fingerprint"]] if source else []
        design = version.get("design", {})
        history["design"].append(_artifact(
            "design", version["version"], version["fingerprint"], based_on=basis,
            by=version.get("by", design.get("by", "Unverified author")), created=version["locked_at"],
            title="Locked chart-review protocol" if _clinical(project) else "Locked design",
            summary=design.get("title") or project["question"], reason=version.get("reason", "")))


def simulations(store, project):
    """Return the saved simulation runs in creation order, with their original design fingerprints."""
    folder = lifecycle.project_dir(store, project["id"]) / "simulations"
    runs = []
    for path in folder.glob("*.json"):
        run = _read(path)
        if run and run.get("id") == path.stem and run.get("data_kind") == VIRTUAL_MOUSE_STAMP:
            runs.append(run)
    return sorted(runs, key=lambda run: (run["created"], run["id"]))


def _simulations(store, project, history, versions):
    if _clinical(project):
        from . import clinical_rates

        saved = project.get("clinical_rate_matches", {})
        if not saved:
            return
        catalog = {row["id"]: row for row in clinical_rates.catalog(store, project)}
        for version in versions:
            fingerprint = version["fingerprint"]
            matches = saved.get(fingerprint, {})
            if matches:
                active = [key for key in matches if key in catalog]
                history["simulate"].append(_artifact(
                    "simulate", version["version"], _hash([fingerprint, matches]), based_on=[fingerprint],
                    by="Checked by researcher", created=max(match["reviewed_at"] for match in matches.values()),
                    title="Published rates for comparison", summary="Published rates checked against the protocol.",
                    data_kind="published", sources_current=len(active) == len(matches)))
        return
    finger = {version["fingerprint"] for version in versions}
    for number, run in enumerate(simulations(store, project), 1):
        if run["fingerprint"] in finger:
            history["simulate"].append(_artifact(
                "simulate", number, _hash(run), based_on=[run["fingerprint"]], by="hippo virtual mouse",
                created=run["created"], title="Saved simulation", summary=run["endpoint"], id=run["id"],
                data_kind="simulated", label=VIRTUAL_MOUSE_STAMP, review_id=run.get("review_id")))


def _analysis(store, project, history, versions):
    from . import clinical_workflow, lab_workflow

    clinical = _clinical(project)
    fingerprints = {version["fingerprint"] for version in versions}
    runs = project.get("clinical_runs" if clinical else "lab_runs", [])
    for number, run in enumerate(runs, 1):
        identifier, kind, design = (run.get(key) for key in ("id", "data_kind", "fingerprint"))
        if kind not in lab_workflow.DATA_KINDS or design not in fingerprints:
            continue
        if project.get("demo") and kind != "synthetic":
            continue
        try:
            if clinical:
                saved = read_json(clinical_workflow._run_path(store, project, identifier))
                digest = _hash(saved)
                result = saved["package"]
                valid = digest == run.get("digest") and result.get("protocol_fingerprint") == design
                valid = valid and (kind != "real" or bool(saved.get("attestation")))
            else:
                raw = lab_workflow._path(store, project, kind, "runs", identifier).read_bytes()
                result = json.loads(raw)
                digest = sha256(raw).hexdigest()
                valid = (result.get("checked") is True and result.get("id") == identifier
                         and result.get("fingerprint") == design and result.get("design_fingerprint") == design)
            if not valid or result.get("data_kind") != kind:
                continue
            history["analyse"].append(_artifact(
                "analyse", number, _hash(result), based_on=[design], by="hippo analysis",
                created=run["created"], title="Saved analysis", id=identifier, digest=digest, data_kind=kind,
                summary="Analysis of observed measurements." if kind == "real" else "Analysis of synthetic practice data."))
        except (FileNotFoundError, KeyError, ValueError):
            continue


def _manuscripts(store, project, history, reviews):
    from . import manuscript
    from .evidence import usable

    folder = manuscript._location(store, project)
    active = _read(folder / "current.json", {}).get("id")
    drafts = []
    for path in folder.glob("*.json"):
        if re.fullmatch(r"[a-f0-9]{16}", path.stem):
            draft = _read(path)
            if draft and draft.get("id") == path.stem:
                drafts.append(draft)
    for version, draft in enumerate(sorted(drafts, key=lambda item: (item["created_at"], item["id"])), 1):
        analysis = next((item for item in history["analyse"] if item["id"] == draft["run_id"]
                         and item["digest"] == draft["analysis_digest"]), None)
        based_on = [draft["fingerprint"]]
        if analysis:
            based_on.append(analysis["fingerprint"])
        known = draft.get("journey_source")
        if not known:
            pmids = {source["pmid"] for source in draft["source_records"]}
            known = next((item for item, _, rows in reviews if item["id"] == draft.get("review_id") and
                          _hash([row for row in rows if row["pmid"] in pmids and usable(row)]) == draft["evidence_digest"]), None)
        if known:
            _record_source(history, known)
            based_on.append(known["fingerprint"])
        history["write"].append(_artifact(
            "write", version, _hash(draft), based_on=based_on, by="hippo manuscript with researcher review",
            created=draft.get("updated_at", draft["created_at"]), title="Manuscript", summary=draft["title"],
            id=draft["id"], data_kind=draft.get("data_kind"), run_id=draft["run_id"], review_id=draft.get("review_id"),
            evidence_digest=draft["evidence_digest"],
            accepts=bool(draft["sections"]) and all(section["status"] == "accepted" for section in draft["sections"]),
            revision=draft["revision"], current=active == draft["id"], analysis_available=analysis is not None))


def _select_current(project, history, reviews):
    current = {stage: outputs[-1] for stage, outputs in history.items() if outputs}
    if reviews and reviews[-1][0]["id"] == project.get("review_id"):
        current["know"] = reviews[-1][0]
    if current.get("write") and not current["write"]["current"]:
        current["write"] = next((item for item in history["write"] if item["current"]), current["write"])
    if runs := history.get("analyse"):
        fingerprint = current["design"]["fingerprint"]
        current["analyse"] = max(runs, key=lambda item: (fingerprint in item["based_on"], item["data_kind"] == "real",
                                                         item["created"], item["version"]))
    if project.get("last_simulation") and history.get("simulate") and not _clinical(project):
        current["simulate"] = next((item for item in history["simulate"] if item["id"] == project["last_simulation"]["id"]),
                                   current["simulate"])
    return current


def _changed(source_stage, old, new, *, because=None, old_fingerprint=None):
    def label(artifact):
        return f"{artifact['title']} v{artifact['version']} · {artifact['summary']}" if artifact else "No current output"

    return {"stale": True, "because": because or "This output started from an earlier version.",
            "upstream_stage": source_stage, "old": label(old) if old else "Earlier source",
            "new": label(new), "old_fingerprint": old["fingerprint"] if old else old_fingerprint,
            "new_fingerprint": new["fingerprint"] if new else None}


def _staleness(store, project, history, current, reviews, versions):
    index = {item["fingerprint"]: item for outputs in history.values() for item in outputs}
    stale = {}
    for stage in study_types.for_project(project)["stages"]:
        status = {"stale": False, "because": "", "upstream_stage": None, "old": None, "new": None,
                  "old_fingerprint": None, "new_fingerprint": None}
        artifact = current.get(stage)
        if artifact:
            for key in artifact["based_on"]:
                old = index.get(key)
                ancestor = old["stage"] if old else {"design": "know", "frame": "know", "write": "analyse"}.get(stage, "design")
                if not old and stage == "design" and (versions[-1].get("journey_source") or {}).get("stage") == "frame":
                    ancestor = "frame"
                new = current.get(ancestor)
                if not new or key != new["fingerprint"]:
                    status = _changed(ancestor, old, new, old_fingerprint=key)
                    break
                upstream_change = stale.get(ancestor, {})
                if upstream_change.get("stale") and upstream_change.get("decision", {}).get("action") != "keep":
                    status = upstream_change.copy()
                    status.pop("decision", None)
                    break

            if stage == "know" and not status["stale"] and not any(known is artifact for known, _, _ in reviews):
                status = _changed("ask", current.get("ask"), current.get("ask"),
                                  because="Finish checking the updated evidence before using this map again.")
            if stage == "frame" and not status["stale"]:
                from . import study_brief

                version = study_brief.verified_versions(project)[-1]
                if isinstance(version.get("based_on"), dict):
                    try:
                        study_brief.locked(store, project, artifact["fingerprint"])
                    except ValueError:
                        status = _changed("frame", artifact, None,
                                          because="Review and lock the current study brief before handing it to Design.")
            if stage == "design" and not status["stale"] and versions and not _clinical(project):
                plan = versions[-1]["design"]
                know = current.get("know")
                review = next(((folder, rows) for item, folder, rows in reversed(reviews) if item == know), None)
                if plan.get("plan_id") and not plan.get("brief_fingerprint") and (
                        not review or not _current_plan(store, project, *review, plan)):
                    status = _changed("know", None, know, because="The evidence comparison used for this design changed.")
            if stage == "design" and not status["stale"] and _clinical(project):
                from . import clinical_power

                power = versions[-1].get("power")
                if power and not clinical_power.sources_current(power, clinical_power.sources(store, project)):
                    status = _changed("know", None, current.get("know"),
                                      because="A published rate used to plan the sample size changed or is no longer included.")
            if (stage == "design" and _clinical(project) and not versions[-1].get("brief_fingerprint") and
                    current.get("frame") and not stale["frame"]["stale"]):
                earlier = next((index[key] for key in artifact["based_on"] if key in index), None)
                status = _changed("frame", earlier, current["frame"],
                                  because="The chart-review protocol was locked before this study brief.")
            if stage == "simulate" and not status["stale"]:
                if _clinical(project) and not artifact["sources_current"]:
                    status = _changed("know", None, current.get("know"), because="A matched published rate is no longer in the evidence review.")
                elif not _clinical(project):
                    from . import design_workflow

                    last_run = design_workflow.simulation_state(store, project)["last_run"]
                    if last_run and last_run["id"] == artifact["id"] and last_run["sources_changed"]:
                        old = next((item for item in reversed(history["know"]) if item["id"] == artifact["review_id"]), None)
                        status = _changed("know", old, current.get("know"), because="This simulation used earlier evidence or calibration.")
            if stage == "write" and not status["stale"]:
                if not artifact["analysis_available"]:
                    status = _changed("analyse", None, current.get("analyse"), because="The analysis used in this draft is unavailable.")
                elif artifact["review_id"] != project.get("review_id"):
                    status = _changed("know", None, current.get("know"), because="This draft used an earlier evidence search.")
                elif not _manuscript_current(store, project, artifact):
                    status = _changed("know", None, current.get("know"),
                                      because="The findings or recorded changes used for this manuscript have changed.")

            if status["stale"]:
                decision = next((entry for entry in reversed(project.get("journey_decisions", []))
                                 if entry["stage"] == stage and entry["fingerprint"] == artifact["fingerprint"]
                                 and entry["upstream_fingerprint"] == status["new_fingerprint"]), None)
                if decision:
                    status["decision"] = decision
        stale[stage] = status
    return stale


def _manuscript_current(store, project, artifact):
    from . import manuscript

    draft = manuscript._current(manuscript._location(store, project))
    if not draft or draft["id"] != artifact["id"]:
        return False
    try:
        manuscript._pinned(store, project, draft)
    except (FileNotFoundError, ValueError):
        return False
    return True


def _handoffs(project, current, stale):
    clinical = _clinical(project)
    results = {}
    for stage, (next_stage, next_label) in _NEXT.items():
        artifact = current.get(stage)
        missing = [] if artifact else [_MISSING[stage]]
        if stage == "design" and clinical:
            next_stage, next_label = "analyse", "Go ahead: collect data"
        optional_rates = stage == "simulate" and clinical
        if stage == "know" and artifact and artifact.get("coverage"):
            next_label = "Go ahead: frame with verified papers"
        if optional_rates:
            missing = [] if current.get("design") else [_MISSING["design"]]
            if stale["design"]["stale"] and stale["design"].get("decision", {}).get("action") != "keep":
                missing.append(stale["design"]["because"])
        if stage == "write" and artifact and not artifact["accepts"]:
            missing = [_MISSING[stage]]
        if not optional_rates and stale[stage]["stale"] and stale[stage].get("decision", {}).get("action") != "keep":
            missing.append(stale[stage]["because"])
        href = next_stage
        if stage == "analyse" and artifact:
            href = "write/" + artifact["id"]
        if stage == "write":
            href = "write#exports"
        results[stage] = {"ready": not missing, "missing": missing, "next_stage": next_stage,
                          "next_label": next_label, "href": href}
    return results


def _started_from(project, current, history):
    previous = {"know": "ask", "frame": "know", "design": "know", "simulate": "design",
                "analyse": "design", "write": "analyse"}
    index = {item["fingerprint"]: item for outputs in history.values() for item in outputs}
    sources = {"ask": []}
    for stage, upstream in previous.items():
        item = current.get(stage)
        if item:
            sources[stage] = [index[key] for key in item["based_on"] if key in index]
        else:
            source = current.get(upstream)
            if stage == "design":
                source = current.get("frame") or source or (current.get("ask") if _clinical(project) else None)
            sources[stage] = [source] if source else []
    return sources


def _link_history(project, current, stale, history):
    downstream = defaultdict(list)
    for stage, outputs in history.items():
        for artifact in outputs:
            archived = artifact is not current.get(stage)
            if stage == "know" and (archived or artifact["id"] != project.get("review_id") or stale[stage]["stale"]):
                artifact["href"] = f"history/know/{artifact['fingerprint']}"
            elif stage == "frame":
                artifact["href"] = f"frame/brief/{artifact['fingerprint']}"
            elif stage == "analyse" and _clinical(project):
                artifact["href"] = f"analyse/{artifact['id']}"
            elif archived or stage in ("simulate", "analyse", "write") and stale[stage]["stale"]:
                if stage == "ask":
                    artifact["href"] = f"ask/{artifact['version']}"
                else:
                    artifact["href"] = f"history/{stage}/{artifact['fingerprint']}"
            for fingerprint in artifact["based_on"]:
                downstream[fingerprint].append(artifact)
    return {stage: [{**item, "downstream": [{key: child[key] for key in ("stage", "version", "title", "fingerprint", "href")}
                                           for child in downstream[item["fingerprint"]]]}
                    for item in reversed(outputs)] for stage, outputs in history.items()}


def present(store, project):
    """Project a consistent view without creating, replacing or approving artifacts."""
    stages = study_types.for_project(project)["stages"]
    history = {stage: [] for stage in stages}
    reviews = _search_outputs(store, project, history)
    _briefs(project, history)
    versions = design_versions(project)
    _designs(store, project, history, reviews, versions)
    _simulations(store, project, history, versions)
    _analysis(store, project, history, versions)
    _manuscripts(store, project, history, reviews)
    current = _select_current(project, history, reviews)
    stale = _staleness(store, project, history, current, reviews, versions)
    linked = _link_history(project, current, stale, history)
    return {"artifacts": current, "handoffs": _handoffs(project, current, stale), "staleness": stale,
            "started_from": _started_from(project, current, history), "history": linked}


def artifacts(store, project):
    return present(store, project)["artifacts"]


def handoff(store, project, stage):
    return present(store, project)["handoffs"][stage]


def staleness(store, project):
    return present(store, project)["staleness"]
