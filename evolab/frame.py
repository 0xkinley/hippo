"""The evidence-linked shortlist and the researcher's choice for Frame."""

from . import evidence, full_text_evidence, journey, journey_changes, journey_history, lifecycle, openai_review, study_types
from .storage import file_lock, read_json, utc_now, write_json


MAX_PINS = 5
MAX_SUGGESTED_PINS = 3
RECOMMENDATIONS = 10
LENSES = ("clinical_lab", "public_health")
POPULATION_FIELDS = {"setting": "Setting", "population_scale": "Population scale"}
PRIORITIES = {"explore": 0, "check": 1, "defer": 2}
_ACTIONS = {
    "pin": {"ref"}, "park": {"ref"}, "swap": {"ref", "replace"},
    "idea": {"title", "fields", "note", "replace"}, "note": {"ref", "note"},
    "choose": {"ref", "reason"}, "lens": {"lens"},
}


def folder(store, project):
    return lifecycle.project_dir(store, project["id"]) / "frame"


def _shortlist(store, project):
    path = folder(store, project) / "shortlist.json"
    shortlist = read_json(path) if path.is_file() else {
        "revision": 0, "pins": [], "parked": [], "search_version": project.get("search_version", 1),
        "lens": LENSES[0], "suggested_fingerprint": None,
    }
    for ref, revision in (project.get("frame_parking") or {}).items():
        if revision > shortlist["revision"] and _find(shortlist["pins"], ref):
            _move_to_parked(shortlist, ref)
    return shortlist


def _receipt(source, endpoint):
    abstract = source.get("abstract") or ""
    if isinstance(abstract, list):
        abstract = " ".join(abstract)
    published = " ".join((source["title"] + "\n" + abstract).split())
    valid = [finding for finding in source["findings"] if finding.get("quote") and
             " ".join(finding["quote"].split()) in published]
    finding = next((item for item in valid if evidence._normal(item["endpoint"]) == evidence._normal(endpoint)),
                   valid[0] if valid else None)
    return {"id": source["pmid"], "title": source["title"], "quote": finding["quote"] if finding else ""}


def _eligible(cell):
    review = cell["review"]
    reason = review["reason"].casefold()
    return (not cell["count"] and not cell.get("gap_resolved") and not review.get("visit_alias")
            and "the same publication describes this comparison and reports the outcome" not in reason
            and "this comparison already reports a similarly named outcome" not in reason
            and review.get("priority") in PRIORITIES and bool(review.get("plan_id")))


def _candidates(report, sources):
    candidates = []
    matrix = report["matrix"]
    for row in matrix["rows"]:
        for endpoint, cell in zip(matrix["columns"], row["cells"], strict=True):
            if not _eligible(cell):
                continue
            review = cell["review"]
            compared = {key: row.get(key, "") for key in evidence.CONTEXT}
            compared.update(endpoint=endpoint, derived=bool(row.get("derived")))
            pmids = [pmid for pmid in review["related_pmids"] if pmid in sources]
            if not pmids:
                continue
            supporting = [{"id": pmid, "digest": sources[pmid]["digest"], "findings": sources[pmid]["findings"]}
                          for pmid in pmids]
            cell_digest = journey._hash({"comparison": compared, "supporting": supporting,
                                         "cell": {**cell, "review": {k: v for k, v in review.items() if k != "completed"}}})
            plan_id = review["plan_id"]
            fields = {"population": row["cell_system"] or row["species"], "species": row["species"],
                      "exposure": row["intervention"], "comparison": row["comparator"],
                      "outcomes": endpoint, "time_frame": row["time_point"]}
            candidates.append({"ref": journey._hash([plan_id, cell_digest]), "plan_id": plan_id,
                               "cell_digest": cell_digest, "comparison": compared, "fields": fields,
                               "title": endpoint, "source": "evidence", "priority": review["priority"],
                               "reason": review["reason"], "receipts": [_receipt(sources[pmid], endpoint) for pmid in pmids],
                               "note": "", "pinned_by": None, "status": "current"})
    return sorted(candidates, key=lambda item: (PRIORITIES[item["priority"]], not item["comparison"]["derived"],
                                                 -len(item["receipts"]), item["title"].casefold(), item["ref"]))


def _evidence_snapshot(store, project):
    search = journey._active_search(project)
    return journey._evidence(store, project, search, journey._question(project, search))


def _view(store, project):
    snapshot = _evidence_snapshot(store, project)
    if not snapshot:
        return None, []
    _, evidence_folder, rows, manifest = snapshot
    return snapshot, _candidates(journey_history._report(evidence_folder, manifest), evidence.eligible_publications(rows))


def _status(pin, available, identities, ready):
    if pin["source"] == "researcher":
        return "researcher"
    if not ready:
        return "waiting"
    if pin["ref"] in available:
        return "current"
    comparison = pin["comparison"]
    if full_text_evidence._identity(comparison, comparison["endpoint"]) in identities:
        return "changed"
    return "missing"


def _revision(project, shortlist):
    return max(shortlist["revision"], (project.get("frame_selection") or {}).get("revision", 0))


def _inputs_fingerprint(project, item, evidence_fingerprint, lens):
    return journey._hash({"opportunity": item["ref"], "source": evidence_fingerprint, "lens": lens,
                          "study_type": project["study_type"],
                          "confirmed_question": project.get("question_structured"),
                          "search_version": project.get("search_version", 1)})


def _project_state(project, shortlist, snapshot, candidates):
    fingerprint = snapshot[0]["fingerprint"] if snapshot else None
    refs = {item["ref"] for item in candidates}
    identities = {full_text_evidence._identity(item["comparison"], item["title"]) for item in candidates}

    def show(items):
        results = []
        for item in items:
            status = _status(item, refs, identities, bool(snapshot))
            inputs = (_inputs_fingerprint(project, item, fingerprint, shortlist["lens"])
                      if status in ("current", "researcher") else None)
            results.append({**item, "status": status, "inputs_fingerprint": inputs})
        return results

    pins = show(shortlist["pins"])
    selected = (project.get("frame_selection") or {}).get("ref")
    if not any(item["ref"] == selected and item["status"] in ("current", "researcher") for item in pins):
        selected = None
    return {"revision": _revision(project, shortlist), "search_version": project.get("search_version", 1),
            "evidence_fingerprint": fingerprint, "ready": bool(snapshot), "lens": shortlist["lens"],
            "coverage": snapshot[0].get("coverage") if snapshot else None,
            "recommendations": candidates[:RECOMMENDATIONS], "total": len(candidates), "pins": pins,
            "parked": show(shortlist["parked"]), "selection": selected,
            "suggested": bool(fingerprint and shortlist["suggested_fingerprint"] == fingerprint)}


def state(store, project, *, plan_id=None):
    snapshot, candidates = _view(store, project)
    state = _project_state(project, _shortlist(store, project), snapshot, candidates)
    if plan_id is not None:
        state["focused"] = next((item for item in candidates if item["plan_id"] == plan_id), None)
    return state


def has_shortlist(store, project):
    shortlist = _shortlist(store, project)
    return bool(shortlist["pins"] or shortlist["parked"])


def _require_revision(project, shortlist, revision):
    if type(revision) is not int or revision != _revision(project, shortlist):
        raise ValueError("The shortlist changed. Reload Frame before making this change.")


def _find(items, ref):
    return next((item for item in items if item["ref"] == ref), None)


def _move_to_parked(shortlist, ref):
    pin = _find(shortlist["pins"], ref)
    if not pin:
        raise ValueError("Choose an item from the current shortlist.")
    shortlist["pins"].remove(pin)
    shortlist["parked"].append(pin)


def _add(shortlist, item, replace=None):
    if _find(shortlist["pins"], item["ref"]):
        raise ValueError("This item is already on the shortlist.")
    if replace is not None:
        _move_to_parked(shortlist, replace)
    if len(shortlist["pins"]) >= MAX_PINS:
        raise ValueError("Your shortlist is full (5). Swap one out to add this item.")
    prior = _find(shortlist["parked"], item["ref"])
    if prior:
        shortlist["parked"].remove(prior)
    shortlist["pins"].append(prior or item)


def _idea(project, payload, lens):
    title = lifecycle.text_field(payload.get("title"), "Your research idea", 500, 5)
    fields = payload.get("fields", {})
    available = study_types.for_project(project)["question_fields"]
    if lens == "public_health":
        available = {**available, **POPULATION_FIELDS}
    if not isinstance(fields, dict) or set(fields) - available.keys():
        raise ValueError("Use the question fields for this type of study.")
    fields = {key: lifecycle.text_field(value, available[key], 300) for key, value in fields.items()}
    note = lifecycle.text_field(payload.get("note", ""), "Shortlist note", 1000)
    ref = journey._hash(["researcher idea", evidence._normal(title),
                         {key: evidence._normal(value) for key, value in fields.items() if value}])
    return {"ref": ref, "plan_id": None, "cell_digest": None, "title": title, "fields": fields,
            "source": "researcher", "reason": "Researcher idea from outside the evidence map.",
            "note": note, "receipts": [], "pinned_by": "researcher"}


def _write(store, project, shortlist):
    shortlist["revision"] = _revision(project, shortlist) + 1
    shortlist["search_version"] = project.get("search_version", 1)
    write_json(folder(store, project) / "shortlist.json", shortlist)


def _choose(store, project, shortlist, snapshot, candidates, payload):
    ref = payload.get("ref")
    current = _project_state(project, shortlist, snapshot, candidates)
    pin = _find(current["pins"], ref)
    if not pin or pin["status"] not in ("current", "researcher"):
        raise ValueError("Choose a current item from your shortlist.")
    previous = project.get("frame_selection") or {}
    if previous.get("ref") == ref:
        return
    _protect_selection(project, previous.get("ref"))
    reason = lifecycle.text_field(payload.get("reason", ""), "Reason for the change", 1000)
    post_data = journey_changes.require_reason(project, reason)
    project["frame_selection"] = {"ref": ref, "revision": current["revision"] + 1, "reason": reason,
                                  "at": utc_now(), "by": "Researcher"}
    project["stages"]["frame"] = {"status": "in progress", "summary": "Draft a study brief for the chosen comparison."}
    if post_data:
        journey_changes._record(project, "choose_frame", "frame", reason, previous.get("ref") or ref,
                                current["evidence_fingerprint"], post_data=True, result_fingerprint=ref)
    write_json(lifecycle.project_dir(store, project["id"]) / "project.json", project)


def _protect_selection(project, ref):
    if not ref or ref != (project.get("frame_selection") or {}).get("ref"):
        return
    brief = project.get("study_brief") or {}
    if brief.get("draft") or brief.get("variants") or brief.get("versions"):
        raise ValueError("Use Change the gap this study answers to move this choice to Parked.")


def park_selection(store, project, reason):
    """Park the choice in the same project write that archives its brief draft."""
    previous = project["frame_selection"]
    revision = _revision(project, _shortlist(store, project)) + 1
    project.setdefault("frame_parking", {})[previous["ref"]] = revision
    project.setdefault("frame_selection_history", []).append(previous)
    project["frame_selection"] = {"ref": None, "revision": revision, "reason": reason,
                                  "at": utc_now(), "by": "Researcher"}


def apply(store, project_id, payload):
    if not isinstance(payload, dict):
        raise ValueError("Choose a supported shortlist action.")
    action = payload.get("action")
    if not isinstance(action, str) or action not in _ACTIONS or set(payload) - _ACTIONS[action] - {"action", "revision"}:
        raise ValueError("Choose a supported shortlist action.")
    project_folder = lifecycle.project_dir(store, project_id)
    with file_lock(project_folder / "project.lock", blocking=True):
        project = lifecycle.load(store, project_id)
        shortlist = _shortlist(store, project)
        _require_revision(project, shortlist, payload.get("revision"))
        snapshot, candidates = _view(store, project)
        ref = payload.get("ref")
        if action == "choose":
            _choose(store, project, shortlist, snapshot, candidates, payload)
            return _project_state(project, shortlist, snapshot, candidates)
        if action in ("swap", "idea"):
            _protect_selection(project, payload.get("replace"))
        elif action == "park":
            _protect_selection(project, ref)
        if action in ("pin", "swap"):
            item = _find(candidates, ref) or _find(shortlist["parked"], ref)
            if not item:
                raise ValueError("Choose an opportunity from the saved evidence map or parked list.")
            if action == "swap" and not _find(shortlist["pins"], payload.get("replace")):
                raise ValueError("Choose a shortlisted item to swap out.")
            _add(shortlist, {**item, "pinned_by": "researcher"}, payload.get("replace"))
        elif action == "park":
            _move_to_parked(shortlist, ref)
        elif action == "idea":
            _add(shortlist, _idea(project, payload, shortlist["lens"]), payload.get("replace"))
        elif action == "note":
            item = _find(shortlist["pins"], ref) or _find(shortlist["parked"], ref)
            if not item:
                raise ValueError("Choose an item from your shortlist or parked items.")
            item["note"] = lifecycle.text_field(payload.get("note", ""), "Shortlist note", 1000)
        elif action == "lens":
            lens = payload.get("lens")
            if lens not in LENSES:
                raise ValueError("Choose a supported Frame lens.")
            if lens == shortlist["lens"]:
                return _project_state(project, shortlist, snapshot, candidates)
            shortlist["lens"] = lens
        _write(store, project, shortlist)
        return _project_state(project, shortlist, snapshot, candidates)


def apply_suggestions(store, project_id, suggestions, *, revision, evidence_fingerprint):
    """Save grounded, bounded AI proposals without moving anything the researcher parked."""
    if not isinstance(suggestions, list) or len(suggestions) > MAX_SUGGESTED_PINS:
        raise ValueError("Hippo can suggest up to three opportunities.")
    project_folder = lifecycle.project_dir(store, project_id)
    with file_lock(project_folder / "project.lock", blocking=True):
        project = lifecycle.load(store, project_id)
        shortlist = _shortlist(store, project)
        _require_revision(project, shortlist, revision)
        snapshot, candidates = _view(store, project)
        current = _project_state(project, shortlist, snapshot, candidates)
        if not current["ready"] or current["evidence_fingerprint"] != evidence_fingerprint:
            raise ValueError("The evidence map changed. Reopen Frame for current suggestions.")
        if current["suggested"]:
            return current
        selected = []
        for suggestion in suggestions:
            if (not isinstance(suggestion, dict) or set(suggestion) != {"ref", "by"} or
                    not openai_review.is_author(suggestion["by"]) or _find(selected, suggestion["ref"])):
                raise ValueError("Hippo returned an invalid shortlist suggestion.")
            item = _find(current["recommendations"], suggestion["ref"])
            if not item or not any(source["quote"] for source in item["receipts"]):
                raise ValueError("Hippo suggested an opportunity without supporting evidence.")
            selected.append({**item, "pinned_by": suggestion["by"]})
        suggestions_used = sum(openai_review.is_author(item["pinned_by"]) for item in shortlist["pins"])
        remaining = min(MAX_SUGGESTED_PINS - suggestions_used, MAX_PINS - len(shortlist["pins"]))
        for item in selected:
            if remaining > 0 and not any(_find(shortlist[key], item["ref"]) for key in ("pins", "parked")):
                _add(shortlist, item)
                remaining -= 1
        shortlist["suggested_fingerprint"] = evidence_fingerprint
        _write(store, project, shortlist)
        return _project_state(project, shortlist, snapshot, candidates)


def _matches_idea(fields, comparison):
    if not fields.get("exposure") or not fields.get("outcomes"):
        return False
    names = {"exposure": "intervention", "comparison": "comparator", "outcomes": "endpoint", "time_frame": "time_point",
             "species": "species", "strain": "strain", "sex": "sex"}
    return all(evidence._normal(value) == evidence._normal(comparison.get(names[key], ""))
               for key, value in fields.items() if value and key in names)


def _idea_receipts(idea, rows):
    result = []
    for pmid, row in rows.items():
        abstract = row.get("abstract", "")
        if isinstance(abstract, list):
            abstract = " ".join(abstract)
        public_text = evidence._normal(row["title"] + "\n" + abstract)
        for finding in row["findings"]:
            quote = finding.get("quote", "")
            if quote and _matches_idea(idea["fields"], {**row, **finding}) and evidence._normal(quote) in public_text:
                result.append({"id": pmid, "title": row["title"], "quote": quote})
                break
    return result


def context(store, project, ref, *, lens=None):
    """Bind a background check to one pinned item, source map and lens."""
    snapshot, candidates = _view(store, project)
    shortlist = _shortlist(store, project)
    if lens is not None:
        if lens not in LENSES:
            raise ValueError("Choose a supported Frame lens.")
        shortlist["lens"] = lens
    current = _project_state(project, shortlist, snapshot, candidates)
    opportunity = _find(current["pins"], ref)
    if not opportunity or opportunity["status"] not in ("current", "researcher"):
        raise ValueError("Pin a current opportunity or add your own idea before starting a check.")
    rows = evidence.eligible_publications(snapshot[2]) if snapshot else {}
    full_text = []
    if snapshot:
        stored = [{**receipt, "title": rows[receipt["pmid"]]["title"]}
                  for receipt in snapshot[3]["full_text"] if receipt["pmid"] in rows]
        if opportunity["source"] == "evidence":
            comparison = opportunity["comparison"]
            identity = full_text_evidence._identity(comparison, comparison["endpoint"])
            full_text = [receipt for receipt in stored if
                         full_text_evidence._identity(receipt["comparison"], receipt["comparison"]["endpoint"]) == identity]
        else:
            fields = opportunity["fields"]
            full_text = [receipt for receipt in stored if _matches_idea(fields, {**rows[receipt["pmid"]], **receipt["comparison"]})]
            opportunity = {**opportunity, "receipts": _idea_receipts(opportunity, rows)}
    return {"opportunity": opportunity, "rows": list(rows.values()), "full_text": full_text,
            "evidence_fingerprint": current["evidence_fingerprint"],
            "inputs_fingerprint": opportunity["inputs_fingerprint"], "lens": current["lens"]}
