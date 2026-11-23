"""Draft a local literature search protocol without reading or combining patient datasets."""

import hashlib
import json
import re

from .storage import read_json, write_json


def draft(store, payload, *, research_project=None):
    question = str(payload.get("question") or "").strip()
    if not 5 <= len(question) <= 500:
        raise ValueError("Enter a research question between 5 and 500 characters.")
    # Preserve the user's concepts. Bibliographic databases can expand ordinary terms.
    topic = re.sub(r"^(?:what (?:is|does) (?:the )?(?:published |current |clinical )?evidence "
                   r"(?:say |show )?(?:of|for|on|about)|(?:a )?(?:systematic |literature )?review of)\s+",
                   "", question.rstrip("?."), flags=re.I)
    terms = re.sub(r"\s+(?:in|among)\s+", " AND ", topic, count=1, flags=re.I)
    terms = str(payload.get("terms") or terms).strip()
    if not 1 <= len(terms) <= 1000:
        raise ValueError("Use between 1 and 1,000 characters for the search terms.")
    plan = {"question": question, "terms": terms, "type": "Literature review protocol",
            "steps": [
                ["Define eligibility", "Specify the population, intervention or exposure, comparison and outcomes of interest. Keep studies of a measured exposure separate from studies that assign a treatment."],
                ["Search and screen", "Record the database, search terms and date. Remove duplicates, screen titles and abstracts, then record why each full text was included or excluded."],
                ["Compare the evidence", "For each eligible paper, record its citation, design, sample size, comparison, outcome, effect estimate, uncertainty and main sources of bias. Summarize comparable studies together and identify gaps."]]}
    if research_project:
        # Projects may share a question while screening and checking evidence independently.
        plan["research_project"] = research_project
    identifier = hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()
    if "datasets" in payload:
        from .source_fit import assess
        sources = assess(store, payload["datasets"], question)
        ids = [s["id"] for s in sources["sources"]]
        previous = store.root / "review-plans" / identifier / "sources.json"
        if ids != (read_json(previous) if previous.is_file() else []):
            plan["protocol_id"] = identifier
            plan["datasets"] = ids
            identifier = hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()
    plan["id"] = identifier
    write_json(store.root / "review-plans" / f"{identifier}.json", plan)
    return plan


def load(store, identifier):
    if not re.fullmatch("[a-f0-9]{64}", identifier):
        raise ValueError("This review plan link is invalid.")
    return read_json(store.root / "review-plans" / f"{identifier}.json")


def managed_by_know(store, plan):
    owner = plan.get("research_project")
    if not owner:
        return False
    from . import lifecycle
    review_id = lifecycle.load(store, owner).get("review_id")
    return bool(review_id and review_id in (plan["id"], plan.get("protocol_id")))
