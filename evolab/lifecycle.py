"""A question, its confirmed search, and the research pieces that belong together."""

import re
from uuid import uuid4

from . import openai_review, review_plan
from .storage import file_lock, read_json, utc_now, write_json

STAGES = ("ask", "know", "design", "simulate", "analyse", "write")
STATUSES = ("not started", "in progress", "done", "needs attention")
FIELDS = ("population", "exposure", "comparison", "outcomes", "time_frame", "species", "strain", "sex")
ASK_SEND = None
FIELD_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {key: {"type": "string", "maxLength": 300} for key in FIELDS},
    "required": list(FIELDS),
}


def text_field(value, label, maximum, minimum=0):
    if not isinstance(value, str) or not minimum <= len(value.strip()) <= maximum:
        raise ValueError(f"{label} must be text between {minimum} and {maximum} characters.")
    return " ".join(value.split())


def project_dir(store, identifier):
    if not isinstance(identifier, str) or not re.fullmatch(r"[a-f0-9]{12}", identifier):
        raise ValueError("Invalid research project ID.")
    return store.root / "research" / identifier


def load(store, identifier):
    return read_json(project_dir(store, identifier) / "project.json")


def projects(store):
    entries = (read_json(p) for p in (store.root / "research").glob("*/project.json"))
    return sorted(entries, key=lambda p: (p["created"], p["id"]), reverse=True)


def create(store, question):
    question = text_field(question, "Your research question", 500, 5)
    identifier = uuid4().hex[:12]
    stages = {stage: {"status": "not started", "summary": ""} for stage in STAGES}
    stages["ask"] = {"status": "in progress", "summary": "Review the question and confirm the search terms."}
    project = {"id": identifier, "question": question, "created": utc_now(), "stages": stages,
               "pieces": [], "question_draft": None, "question_structured": None, "confirmed_at": None,
               "query": "", "question_by": "", "review_id": None}
    write_json(project_dir(store, identifier) / "project.json", project)
    return project


def update_stage(store, identifier, stage, payload, *, manual=False):
    if stage not in STAGES or payload.get("status") not in STATUSES:
        raise ValueError("Choose a valid stage and status.")
    summary = text_field(payload.get("summary", ""), "Stage summary", 1000)
    folder = project_dir(store, identifier)
    with file_lock(folder / "project.lock", blocking=True):
        project = load(store, identifier)
        if manual and stage in ("design", "simulate"):
            if payload["status"] == "done" or project.get("experiment_design"):
                raise ValueError("Use the Design or Simulate stage to update its verified work.")
        if manual and stage in ("ask", "know"):
            owned = project.get("confirmed_at") if stage == "ask" else (folder / "know-job.json").is_file()
            if owned or payload["status"] == "done":
                raise ValueError("Confirm Ask or run Know to update this stage and its evidence.")
        project["stages"][stage] = {"status": payload["status"], "summary": summary}
        if manual:
            project["stages"][stage]["by"] = "Researcher note (unverified)"
        write_json(folder / "project.json", project)
        return project


def validate_fields(data):
    if not isinstance(data, dict) or set(data) != set(FIELDS):
        raise ValueError("Supply all eight question fields. Leave unspecified details blank.")
    fields = {key: text_field(data[key], key.replace("_", " ").capitalize(), 300) for key in FIELDS}
    if not any(fields[key] for key in ("population", "exposure", "outcomes", "species")):
        raise ValueError("Enter a population, exposure or outcome to search for.")
    return fields


# Questions are prose. A bibliographic search uses the concepts on either side of the relationship.
FILLER = re.compile(
    r"\b(?:what|how|whether|does|do|did|can|could|would|will|may|might|is|are|was|were|has|have|had|"
    r"protect(?:s|ed)?(?:\s+against)?|worsen(?:s|ed)?|improve(?:s|d)?|affect(?:s|ed)?|"
    r"increase(?:s|d)?|decrease(?:s|d)?|reduce(?:s|d)?|impact(?:s|ed)?|associated\s+with|"
    r"effect(?:s)?\s+of|influence(?:s|d)?|induced|compared\s+(?:with|to)|"
    r"the|a|an|on|of|in|among|with|by|for|against)\b", re.I
)


def build_query(data):
    fields = validate_fields(data)
    groups = []
    species_names = ({"mouse", "mice", "murine", "mus musculus"},
                     {"rat", "rats", "rattus norvegicus"}, {"human", "humans", "homo sapiens"})
    for key in ("exposure", "outcomes", "population", "species"):
        if key == "population" and any({fields[key].casefold(), fields["species"].casefold()} <= names
                                       for names in species_names):
            continue
        value = FILLER.sub(" ", fields[key].replace("-induced", " "))
        # Keep multi-word concepts together, and preserve explicit alternatives.
        for group in re.split(r"\s+and\s+|[,;]", value, flags=re.I):
            terms = [" ".join(re.findall(r"[\w][\w.'/-]*", term)).strip(" ./-")
                     for term in re.split(r"\bor\b", group, flags=re.I)]
            concept = " OR ".join(dict.fromkeys(t for t in terms if t))
            if concept and concept.casefold() not in [g.casefold() for g in groups]:
                groups.append(concept)
    if not groups:
        raise ValueError("Enter at least one searchable concept or edit the question fields.")
    return " AND ".join(f"({group})" for group in groups)


def propose(store, identifier):
    project = load(store, identifier)
    if project.get("question_draft") and not project["question_draft"].get("reason"):
        return project["question_draft"]
    prompt = (
        "Extract only concepts explicitly stated in this research question. Use short searchable noun phrases. "
        "Keep the population or experimental model, the exposure or intervention, the comparison, the measured "
        "outcomes, and the time frame separate. Put species, strain and sex in their own fields, without "
        "duplicating them in population. Preserve modifiers that define an exposure. If an outcome is induced "
        "by an agent, retain that agent. Do not infer a comparator, endpoint, duration, strain or sex. Use an "
        "empty string for every unspecified field. Return the eight requested strings as JSON.\nQuestion: "
        + project["question"]
    )
    try:
        raw, model = openai_review.ask(prompt, FIELD_SCHEMA, ASK_SEND)
        fields = validate_fields(raw)
        query = build_query(fields)
        draft = {"fields": fields, "query": query, "by": openai_review.by(model), "reason": ""}
    except (OSError, ValueError, KeyError, TypeError) as error:
        # No inferred assignments when a structured model answer is unavailable.
        fields = dict.fromkeys(FIELDS, "")
        keywords = " ".join(FILLER.sub(" ", project["question"].rstrip("?.")).split())
        draft = {"fields": fields, "query": keywords, "by": "EvoLab editable form",
                 "reason": f"OpenAI could not structure the question. Retry or fill in the concepts before confirming. {error}"}
    folder = project_dir(store, identifier)
    with file_lock(folder / "project.lock", blocking=True):
        project = load(store, identifier)
        if not project["confirmed_at"] and (not project.get("question_draft") or project["question_draft"].get("reason")):
            project["question_draft"] = draft
            write_json(folder / "project.json", project)
        return project["question_draft"] or draft


def confirm(store, identifier, payload):
    fields = validate_fields(payload.get("fields"))
    query = text_field(payload.get("query"), "PubMed query", 1000, 1)
    folder = project_dir(store, identifier)
    with file_lock(folder / "project.lock", blocking=True):
        project = load(store, identifier)
        if project["question_structured"] == fields and project["query"] == query:
            return project
        if (folder / "know-job.json").exists():
            raise ValueError("The evidence search already uses this question. Create a new project to change its terms.")
        plan = review_plan.draft(store, {"question": project["question"], "terms": query}, research_project=identifier)
        draft = project.get("question_draft") or {}
        by = draft.get("by", "")
        project.update(question_structured=fields, query=query, confirmed_at=utc_now(),
                       question_by=("Drafted by " + by + " · checked by researcher")
                       if openai_review.is_author(by) else "checked by researcher",
                       review_id=plan["id"])
        project["stages"]["ask"] = {"status": "done", "summary": "Structured question and PubMed terms confirmed."}
        _attach(project, {"kind": "review", "id": plan["id"], "title": plan["question"]})
        write_json(folder / "project.json", project)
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
