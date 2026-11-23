"""Screen a saved PubMed search with the local AI and draft a cited summary.

Every decision records who made it. The local model reads each title and abstract against the
eligibility criteria and returns include / exclude / needs full text, the study design and
whether it is a human, animal or lab study. Papers without an abstract can't be included on the
title alone. The summary is drafted only from included papers, and any citation that isn't one
of those papers is dropped. Everything here is a draft for a person to check.
"""

import json

from . import ai_planner, review_plan
from .storage import file_lock, read_json, utc_now, write_json

STATUSES = ["included", "excluded", "uncertain"]
DESIGNS = ["randomized trial", "observational study", "case series or report", "animal study", "lab or cell study",
           "review or meta-analysis", "guideline or commentary", "other"]
POPULATIONS = ["human", "animal", "both", "lab only", "unclear"]
DEFAULT_CRITERIA = ("Include original studies (human, animal or lab) whose results directly address the question. "
                    "Exclude reviews, commentaries, guidelines and studies on a different topic. "
                    "Mark as needing the full text when the abstract doesn't say enough to decide.")


def _ask(prompt, schema, send=None, timeout=90):
    target = ai_planner.connection()
    response = (send or ai_planner._request)("POST", target["url"] + "/api/chat", {
        "model": target["model"], "stream": False, "think": False, "format": schema,
        "options": {"temperature": 0, "seed": 21}, "messages": [{"role": "user", "content": prompt}]}, timeout)
    return json.loads(response["message"]["content"]), target["model"]


def screen_record(question, criteria, record, send=None):
    schema = {"type": "object", "properties": {
        "status": {"type": "string", "enum": STATUSES}, "reason": {"type": "string"},
        "design": {"type": "string", "enum": DESIGNS}, "population": {"type": "string", "enum": POPULATIONS}},
        "required": ["status", "reason", "design", "population"]}
    abstract = " ".join(record.get("abstract") or [])[:3000]
    prompt = (f"You screen papers for a literature review. Decide using only what is written below.\n\n"
              f"Question: {question}\nEligibility: {criteria}\n\nTitle: {record['title']}\n"
              f"Publication types: {', '.join(record.get('types') or []) or 'not listed'}\n"
              f"Abstract: {abstract or 'NO ABSTRACT AVAILABLE'}\n\n"
              "Be strict. Include only if the paper itself tests the main thing the question asks about (for example the "
              "drug or exposure named in the question) and reports results on the question's outcome. If the paper studies a "
              "different treatment and mentions the question's subject only as a comparison, positive control or background, "
              "or studies a different outcome, mark it excluded and say so.\n"
              "Return status (included, excluded or uncertain), a one-sentence reason a scientist can check, "
              "the study design and the population (human, animal, both, lab only or unclear). Reply with JSON only.")
    data, model = _ask(prompt, schema, send)
    status = data.get("status") if data.get("status") in STATUSES else "uncertain"
    reason = str(data.get("reason", "")).strip()[:300] or "No reason given."
    if status == "included" and not abstract:
        status, reason = "uncertain", "No abstract, so it can't be included on the title alone. " + reason
    return {"status": status, "reason": reason, "design": data.get("design") if data.get("design") in DESIGNS else "other",
            "population": data.get("population") if data.get("population") in POPULATIONS else "unclear",
            "by": f"{model} (local AI, check before relying)", "screened_at": utc_now(), "digest": record["digest"]}


def synthesize(question, included, send=None):
    if not included:
        return [], [], None
    listing = "\n\n".join(f"[{r['pmid']}] {r['title']} ({r.get('author', '')} {r.get('date', '')}; {r['design']}; {r['population']})\n"
                          f"{' '.join(r.get('abstract') or [])[:1200]}" for r in included[:25])
    schema = {"type": "object", "properties": {
        "points": {"type": "array", "items": {"type": "object", "properties": {
            "title": {"type": "string"}, "text": {"type": "string"}, "pmids": {"type": "array", "items": {"type": "string"}}},
            "required": ["title", "text", "pmids"]}},
        "gaps": {"type": "array", "items": {"type": "string"}}}, "required": ["points", "gaps"]}
    prompt = (f"Question: {question}\n\nThese are the papers included in a literature review, with their PubMed IDs:\n\n{listing}\n\n"
              "Write up to 4 short findings a researcher can check. Each finding: a plain title, 2-3 sentences, and the PubMed IDs "
              "that support it (only IDs from the list). Say how strong the evidence is (study type, size) and keep human, "
              "animal and lab evidence apart. Then list up to 3 gaps: what no included study answers. Reply with JSON only.")
    data, model = _ask(prompt, schema, send, timeout=180)
    allowed = {r["pmid"] for r in included}
    points = []
    for point in data.get("points", [])[:4]:
        pmids = [str(p) for p in point.get("pmids", []) if str(p) in allowed]
        if pmids and str(point.get("title", "")).strip():
            points.append({"title": str(point["title"]).strip()[:120], "text": str(point.get("text", "")).strip()[:900], "pmids": pmids})
    gaps = [str(item).strip()[:300] for item in data.get("gaps", []) if str(item).strip()][:3]
    return points, gaps, model


def run(store, identifier, send=None):
    """Screen every unscreened record, then redraft the summary. Returns nothing; read the review view."""
    plan = review_plan.load(store, identifier)
    folder = store.root / "review-plans" / plan.get("protocol_id", identifier)
    search_path = folder / "pubmed.json"
    if not search_path.is_file():
        raise ValueError("Run the PubMed search first.")
    with file_lock(folder / "screening.lock", blocking=True):
        search = read_json(search_path)
        path = folder / "screening.json"
        screening = read_json(path) if path.is_file() else {}
        if screening.get("query") not in (None, search["query"]):
            screening = {}
        screening.setdefault("query", search["query"])
        screening.setdefault("criteria", DEFAULT_CRITERIA)
        screening.setdefault("method", "Titles and abstracts screened one at a time by EvoLab's local AI against the criteria above, "
                                       "then a summary drafted only from included papers. AI decisions are drafts for a person to check.")
        decisions = screening.setdefault("decisions", {})
        for record in search["records"]:
            if decisions.get(record["pmid"], {}).get("digest") == record["digest"]:
                continue
            decisions[record["pmid"]] = screen_record(plan["question"], screening["criteria"], record, send)
            write_json(path, screening)
        records = {r["pmid"]: r for r in search["records"]}
        included = [{**records[pmid], **decision} for pmid, decision in decisions.items()
                    if decision["status"] == "included" and pmid in records]
        points, gaps, model = synthesize(plan["question"], included, send)
        screening.update(summary=points or [{"title": "No included papers to summarise", "text": "None of the records met the criteria. "
                         "Try broader search terms or check the papers marked as needing the full text.", "pmids": []}],
                         gaps=gaps, summary_by=(f"{model} (local AI draft from {len(included)} included abstracts, check before citing)"
                                                if model else "EvoLab"), summarized_at=utc_now())
        write_json(path, screening)
