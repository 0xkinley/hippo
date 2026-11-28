"""Local published event counts and researcher-checked comparison matches."""

from . import clinical_design, clinical_power, clinical_schema, experiment_design, lifecycle, study_types, trial_results
from .public_errors import PublicValidationError
from .storage import file_lock, utc_now, write_json


def _count(value):
    text = str(value)
    if len(text) <= 16 and text.isascii() and text.isdecimal():
        number = int(text)
        return number if number <= clinical_power.MAX_TOTAL else None
    return None


def catalog(store, project):
    if project.get("study_type") != study_types.CLINICAL:
        raise ValueError("Open a study from patient records to review published rates.")
    rows = []
    for paper in clinical_power.sources(store, project, include_boundaries=True):
        for passage in paper["passages"]:
            for events, total in sorted(clinical_power._count_pairs(passage, include_boundaries=True)):
                rows.append({"pmid": paper["pmid"], "title": paper["title"], "digest": paper["digest"],
                             "url": f'https://pubmed.ncbi.nlm.nih.gov/{paper["pmid"]}/', "passage": passage,
                             "events": events, "total": total, "by": "Published abstract"})
    if review_id := project.get("review_id"):
        for trial in trial_results.saved(store, review_id):
            for row in trial["rows"]:
                if (not row["distinct_arms"] or row["stat"] != "NUMBER" or row["spread"]
                        or row["unit"].casefold() != "participants" or not row["time"]):
                    continue
                for arm, value in zip(trial["arms"], row["values"], strict=True):
                    events, total = _count(value.get("value")), _count(value.get("participants"))
                    if events is not None and total and events <= total:
                        outcome = " · ".join(filter(None, (row["title"], row["category"])))
                        rows.append({"nct_id": trial["id"], "title": trial["title"], "url": trial["url"],
                                     "passage": f'{outcome} · {arm} · {row["time"]}', "events": events, "total": total,
                                     "by": "ClinicalTrials.gov posted results", "arm": arm,
                                     "outcome": outcome, "window": row["time"]})
    unique = {experiment_design._hash(row): row for row in rows}
    return [{**row, "id": identifier, "rate": row["events"] / row["total"]} for identifier, row in unique.items()]


def _locked(project):
    versions = clinical_design._verified(project)["versions"]
    return versions[-1] if versions else None


def _matches(project, locked, rates):
    if not locked:
        return []
    active = {row["id"]: row for row in rates}
    saved = project.get("clinical_rate_matches", {}).get(locked["fingerprint"], {})
    matches = [{**active[key], **context} for key, context in saved.items() if key in active]
    for name, ref in (locked.get("power") or {}).get("refs", {}).items():
        if ref.get("kind") != "know":
            continue
        keys = ("pmid", "digest", "passage", "events", "total")
        rate = next((row for row in rates if all(row.get(key) == ref[key] for key in keys)), None)
        if rate and rate["id"] not in saved:
            matches.append({**rate, "group": "exposed" if name == "a" else "comparison",
                            "population": ref["applicability"], "outcome": locked["protocol"]["outcome"],
                            "window": locked["protocol"]["outcome_window"], "verified_match": False,
                            "caveats": ["Used for sample-size planning. Check the population, outcome and follow-up before comparing."]})
    return matches


def state(store, project):
    locked = _locked(project)
    rates = catalog(store, project)
    protocol = None
    if locked:
        fields = locked["protocol"]
        protocol = {key: fields[key] for key in ("exposure", "comparison", "outcome", "outcome_window")}
        protocol["group_labels"] = clinical_schema.group_labels(fields)
    return {"rates": rates, "matches": _matches(project, locked, rates),
            "fingerprint": locked["fingerprint"] if locked else None, "protocol": protocol,
            "protocol_notice": clinical_design.collection_blocker(store, project) if locked else ""}


def save_match(store, project_id, payload):
    folder = lifecycle.project_dir(store, project_id)
    with (file_lock(folder / "project.lock", blocking=True),
          file_lock(lifecycle.evidence_dir(store, lifecycle.load(store, project_id)) / "evidence.lock", blocking=True)):
        project = lifecycle.load(store, project_id)
        locked = _locked(project)
        if not locked or payload.get("fingerprint") != locked["fingerprint"]:
            raise ValueError("Open Expected results with the current locked protocol.")
        if blocker := clinical_design.collection_blocker(store, project):
            raise PublicValidationError(blocker)
        rates = catalog(store, project)
        identifier = payload.get("rate_id")
        if not any(rate["id"] == identifier for rate in rates):
            raise ValueError("Choose a count from the current published rates.")
        matches = project.setdefault("clinical_rate_matches", {}).setdefault(locked["fingerprint"], {})
        if payload.get("remove") is True:
            matches.pop(identifier, None)
        else:
            group = payload.get("group")
            if group not in ("exposed", "comparison") or payload.get("checked") is not True:
                raise ValueError("Choose the matching group and confirm that you checked this source.")
            context = {name: lifecycle.text_field(payload.get(name), label, 400, 1) for name, label in (
                ("population", "Published population"), ("outcome", "Published outcome"), ("window", "Published follow-up window"))}
            caveats = lifecycle.text_field(payload.get("caveats", ""), "Differences from your study", 400)
            matches[identifier] = {**context, "group": group, "verified_match": True,
                                   "caveats": [caveats] if caveats else [], "reviewed_at": utc_now()}
        write_json(folder / "project.json", project)
    return state(store, project)
