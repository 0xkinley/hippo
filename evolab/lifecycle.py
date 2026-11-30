"""A question, its confirmed search, and the research pieces that belong together."""

import re
from uuid import uuid4

from . import openai_review, review_plan, search_concepts, study_types
from .public_errors import validation_message
from .text_fields import text_field
from .storage import file_lock, read_json, utc_now, write_json

STAGES = tuple(study_types.get(study_types.DEFAULT)["stages"])
STATUSES = ("not started", "in progress", "done", "needs attention")
FIELDS = tuple(study_types.get(study_types.DEFAULT)["question_fields"])
ASK_SEND = None
FIELD_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {key: {"type": "string", "maxLength": 300} for key in FIELDS},
    "required": list(FIELDS),
}


def project_dir(store, identifier):
    if not isinstance(identifier, str) or not re.fullmatch(r"[a-f0-9]{12}", identifier):
        raise ValueError("Invalid research project ID.")
    return store.root / "research" / identifier


def evidence_dir(store, project):
    """Existing projects retain their first search at the original path."""
    folder = project_dir(store, project["id"])
    version = project.get("search_version", 1)
    return folder if version == 1 else folder / "know-versions" / str(version)


def _load_project(path):
    project = read_json(path)
    project.setdefault("study_type", study_types.DEFAULT)
    if "frame" not in project["stages"]:
        from . import journey

        legacy = not (project.get("study_brief") or {}).get("versions") and bool(journey.design_versions(project))
        project["stages"]["frame"] = {"status": "done" if legacy else "not started",
                                      "summary": "Designed before Frame existed" if legacy else ""}
    return project


def load(store, identifier):
    return _load_project(project_dir(store, identifier) / "project.json")


def projects(store):
    entries = (_load_project(p) for p in (store.root / "research").glob("*/project.json"))
    return sorted(entries, key=lambda p: (p["created"], p["id"]), reverse=True)


def create(store, question, study_type=study_types.DEFAULT):
    question = text_field(question, "Your research question", 500, 5)
    config = study_types.get(study_type)
    identifier = uuid4().hex[:12]
    stages = {stage: {"status": "not started", "summary": ""} for stage in config["stages"]}
    stages["ask"] = {"status": "in progress", "summary": "Review the question and confirm the search terms."}
    project = {"id": identifier, "question": question, "created": utc_now(), "stages": stages, "study_type": study_type,
               "pieces": [], "question_draft": None, "question_structured": None, "confirmed_at": None,
               "query": "", "question_by": "", "review_id": None}
    write_json(project_dir(store, identifier) / "project.json", project)
    return project


def present(store, project):
    from . import frame, journey, journey_changes, journey_paper, know_operations

    flow = study_types.project_flow(project)
    connection = journey.present(store, project)
    connection["paper"] = journey_paper.meter(project, connection)
    connection["guard"] = journey_changes.guard(project)
    stages = {stage: project["stages"][stage] for stage in flow["stages"]}
    if know_operations.started(evidence_dir(store, project)):
        state = know_operations.evidence_status(store, project)
        stages["know"] = {"status": "done" if state["status"] == "done" else "in progress", "summary": state["message"]}
    if stages["frame"]["status"] == "not started" and frame.has_shortlist(store, project):
        stages["frame"] = {"status": "in progress", "summary": "Review your shortlist and choose an idea to frame."}
    for stage, state in connection["staleness"].items():
        if state["stale"]:
            stages[stage] = {**stages[stage], "status": "needs attention", "summary": state["because"]}
    data = {**project, "stages": stages, "study_flow": flow, "journey": connection,
            "know_discovery_enabled": know_operations.enabled(store, project)}
    if fields := project.get("question_structured"):
        corrected = _split_exposures(project, fields)
        if corrected != fields:
            data["ask_correction"] = {"fields": corrected, "query": build_query(corrected, project)}
    return data


def update_stage(store, identifier, stage, payload, *, manual=False):
    from . import know_operations

    if stage not in STAGES or payload.get("status") not in STATUSES:
        raise ValueError("Choose a valid stage and status.")
    summary = text_field(payload.get("summary", ""), "Stage summary", 1000)
    folder = project_dir(store, identifier)
    with file_lock(folder / "project.lock", blocking=True):
        project = load(store, identifier)
        config = study_types.for_project(project)
        if (stage == "design" and not config["design_available"]) or (stage == "simulate" and not config["simulate"]):
            raise ValueError("This stage is unavailable for your study type.")
        if manual and stage == "analyse":
            raise ValueError("Use Analyse to update the analysis stage.")
        if manual and stage == "write":
            raise ValueError("Review and accept the manuscript sections in Write.")
        if manual and stage == "frame":
            raise ValueError("Use a study brief to update Frame.")
        if manual and stage == "design" and project["study_type"] == study_types.CLINICAL:
            raise ValueError("Use the chart-review protocol to update Design.")
        if manual and stage in ("design", "simulate"):
            if payload["status"] == "done" or project.get("experiment_design"):
                raise ValueError("Use the Design or Simulate stage to update its verified work.")
        if manual and stage in ("ask", "know"):
            know_folder = evidence_dir(store, project)
            owned = (project.get("confirmed_at") if stage == "ask" else
                     know_operations.started(know_folder) or (know_folder / "know-job.json").is_file())
            if owned or payload["status"] == "done":
                raise ValueError("Confirm Ask or run Know to update this stage and its evidence.")
        project["stages"][stage] = {"status": payload["status"], "summary": summary}
        if manual:
            project["stages"][stage]["by"] = "Researcher note (unverified)"
        write_json(folder / "project.json", project)
        return project


def validate_fields(data, project=None):
    if not isinstance(data, dict) or set(data) != set(FIELDS):
        raise ValueError("Supply all eight question fields. Leave unspecified details blank.")
    allowed = study_types.for_project(project or {})["question_fields"]
    fields = {key: text_field(data[key], key.replace("_", " ").capitalize(), 300) for key in FIELDS}
    for key in FIELDS:
        if key not in allowed:
            fields[key] = ""
    if not any(fields[key] for key in ("population", "exposure", "outcomes", "species")):
        raise ValueError("Enter a population, exposure or outcome to search for.")
    return fields


def build_query(data, project=None):
    fields = validate_fields(data, project)
    query = search_concepts.pubmed_query(
        (fields[key] for key in ("exposure", "outcomes", "species", "population")), group_each=True, keywords=True,
    )
    if not query:
        raise ValueError("Enter at least one searchable concept or edit the question fields.")
    return text_field(query, "PubMed query", 1000, 1)


def _split_exposures(project, fields):
    agent, outcome = search_concepts.induced_outcome(project["question"], fields["outcomes"])
    if not agent:
        return fields
    exposures = fields["exposure"]
    if not re.search(r"(?<!\w)" + re.escape(agent) + r"(?!\w)", exposures, re.I):
        exposures = ", ".join(filter(None, (exposures, agent)))
    if len(exposures) > 300:
        return fields
    return {**fields, "exposure":exposures, "outcomes":outcome}


def propose(store, identifier, *, refresh=False):
    if type(refresh) is not bool:
        raise ValueError("Choose whether to request a new AI suggestion.")
    project = load(store, identifier)
    previous = project.get("question_draft")
    if previous and not previous.get("reason") and (not refresh or project["confirmed_at"]):
        return previous
    prompt = (
        "Extract only concepts explicitly stated in this research question. Use short searchable noun phrases. "
        "Keep the population or experimental model, the exposure or intervention, the comparison, the measured "
        "outcomes, and the time frame separate. Put species, strain and sex in their own fields, without "
        "duplicating them in population. Preserve modifiers that define each exposure. Include all agents or "
        "conditions explicitly named as exposures, even when one modifies another or appears in a phrase "
        "such as an agent-induced outcome. Put the agent in exposure and the observed condition in outcomes. "
        "Write OR between explicit alternatives in any field. Use commas between ideas the question requires "
        "together. Keep a named comparator in comparison, even if you also mention multiple exposures. "
        "Keep outcomes at the level of detail stated in the question and reuse the question's own wording. "
        "Do not infer a comparator, measurement, duration, strain or sex. Use an empty string for every "
        "unspecified field. Return all eight required strings as JSON. Leave fields outside this study's list blank.\n"
        + "Applicable fields: " + ", ".join(study_types.for_project(project)["question_fields"]) + "."
    )
    try:
        raw, model = openai_review.ask([{"class": "user_text", "text": project["question"]}], FIELD_SCHEMA, ASK_SEND,
                                      purpose="Structure research question", instructions=prompt)
        fields, omitted = search_concepts.draft_fields(project["question"], validate_fields(raw, project))
        fields = _split_exposures(project, fields)
        query = build_query(fields, project)
        draft = {"fields": fields, "query": query, "by": openai_review.by(model), "reason": ""}
        notes = []
        if ambiguous := search_concepts.unresolved_concepts(fields):
            terms = ", ".join(f"“{term}”" for term in ambiguous)
            draft["ambiguities"] = ambiguous
            notes.append(f"Clarify {terms} in the question fields if you mean a particular kind.")
        if omitted:
            names = ", ".join(field.replace("_", " ") for field in omitted)
            notes.append(f"Some details suggested by AI were absent from the question and were left out ({names}).")
        if notes:
            draft["notice"] = " ".join(notes)
    except (OSError, ValueError, KeyError, TypeError) as error:
        # No inferred assignments when a structured model answer is unavailable.
        fields = dict.fromkeys(FIELDS, "")
        keywords = search_concepts.pubmed_query((project["question"],), group_each=True, question=True, keywords=True)
        message = validation_message(error, "AI could not structure the question.")
        draft = {"fields": fields, "query": keywords if len(keywords) <= 1000 else "", "by": "hippo editable form",
                 "reason": message + " Retry or fill in the concepts before confirming."}
    folder = project_dir(store, identifier)
    with file_lock(folder / "project.lock", blocking=True):
        project = load(store, identifier)
        current = project.get("question_draft")
        if project["confirmed_at"] or current != previous:
            return current or draft
        if not draft["reason"] or not previous or previous.get("reason"):
            project["question_draft"] = draft
            write_json(folder / "project.json", project)
        return draft


def confirm(store, identifier, payload):
    folder = project_dir(store, identifier)
    with file_lock(folder / "project.lock", blocking=True):
        project = load(store, identifier)
        return save_search(store, project, payload)


def save_search(store, project, payload, *, rerun=False):
    """Save confirmed terms under the project lock and, for a new version, the prior worker lock."""
    from . import know_operations

    fields = validate_fields(payload.get("fields"), project)
    query = text_field(payload.get("query"), "PubMed query", 1000, 1)
    unchanged = project["question_structured"] == fields and project["query"] == query
    previous = evidence_dir(store, project)
    started = know_operations.started(previous) or (previous / "know-job.json").is_file()
    version = project.get("search_version", 1)
    history = list(project.get("search_history", []))
    if rerun:
        expected = payload.get("review_id")
        if expected != project["review_id"]:
            if unchanged and history and expected == history[-1]["review_id"]:
                return project
            raise ValueError("Your search terms changed in another view. Reopen Ask and review the active version.")
        if not expected or not started:
            raise ValueError("Run the first search from Know before creating another version.")
    elif unchanged:
        return project
    elif payload.get("review_id", project["review_id"]) != project["review_id"]:
        raise ValueError("Your search terms changed in another view. Reopen Ask and review the active version.")
    elif started:
        raise ValueError("This search already uses its saved terms. Choose Re-run search with these terms to create another version.")

    new_version = bool(project["confirmed_at"])
    if new_version:
        historical = {"version": version, "review_id": project["review_id"], "query": project["query"],
                      "fields": project["question_structured"], "confirmed_at": project["confirmed_at"],
                      "by": project["question_by"], "status": project["stages"]["know"]["status"]}
        if know_operations.started(previous):
            historical["discovery"] = True
            historical["status"] = know_operations.evidence_status(store, project)["status"]
        history.append(historical)
        version += 1

    plan = review_plan.draft(store, {"question": project["question"], "terms": query}, research_project=project["id"],
                             search_version=version if version > 1 else None)
    by = (project.get("question_draft") or {}).get("by", "")
    project.update(question_structured=fields, query=query, confirmed_at=utc_now(), review_id=plan["id"],
                   question_by=("Drafted by " + by + " · checked by researcher")
                   if openai_review.is_author(by) else "checked by researcher")
    project["stages"]["ask"] = {"status": "done", "summary": "Structured question and PubMed terms confirmed."}
    if new_version:
        project.update(search_version=version, search_history=history)
        project["stages"]["know"] = {"status": "not started", "summary": "Ready to search with the confirmed terms."}
        if project["stages"]["simulate"]["status"] == "done":
            project["stages"]["simulate"] = {"status": "needs attention", "summary": "Recheck the simulation against the new search."}
    _attach(project, {"kind": "review", "id": plan["id"], "title": plan["question"]})
    write_json(project_dir(store, project["id"]) / "project.json", project)
    return project


def _attach(project, piece):
    if not any((p["kind"], p["id"]) == (piece["kind"], piece["id"]) for p in project["pieces"]):
        project["pieces"].append(piece)


def resolve_piece(store, kind, piece_id):
    if not isinstance(piece_id, str):
        raise ValueError("Choose a saved piece of research.")
    if kind == "review":
        title = review_plan.load(store, piece_id)["question"]
    elif kind == "study":
        title = store.load(piece_id)["title"]
    elif kind == "dataset" and re.fullmatch(r"[a-f0-9]{12}", piece_id):
        meta = read_json(store.root / "research-data" / f"{piece_id}.json")
        title = (meta.get("source") or {}).get("name") or meta["filename"]
    else:
        raise ValueError("Choose a saved review, study or dataset.")
    return {"kind": kind, "id": piece_id, "title": title}


def add_pieces(store, identifier, references):
    pieces = [resolve_piece(store, kind, pid) for kind, pid in references]
    folder = project_dir(store, identifier)
    with file_lock(folder / "project.lock", blocking=True):
        project = load(store, identifier)
        for piece in pieces:
            _attach(project, piece)
        write_json(folder / "project.json", project)
        return project


def add_piece(store, identifier, kind, piece_id):
    return add_pieces(store, identifier, [(kind, piece_id)])
