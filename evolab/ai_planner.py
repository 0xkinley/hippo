"""Local AI planner for bring-your-own-data studies.

The model reads the question, the column profile (names, types, missing share, one
example value each), the outcome counts, the statistical leakage flags, and what earlier
verified studies on the same file learned. It can only:

- name columns it thinks were recorded after the outcome (the user decides whether to drop them),
- order the fixed list of allowed ideas and say why for this data,
- list caveats.

Everything it returns is validated against the allowed ideas and real column names. Any
failure falls back to the rule-based plan, and the reason is recorded in the plan.
The model runs through Ollama on this computer; nothing is sent elsewhere.
"""

import json
import os
import urllib.error
import urllib.request

from .evoscientist import DEFAULT_MODEL, DEFAULT_URL, local_connection

TIMEOUT = 120
SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "timing_risks": {"type": "array", "items": {
            "type": "object", "properties": {"column": {"type": "string"}, "reason": {"type": "string"}},
            "required": ["column", "reason"]}},
        "idea_order": {"type": "array", "items": {"type": "object", "properties": {
            "id": {"type": "string"}, "why": {"type": "string"}}, "required": ["id", "why"]}},
        "caveats": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["summary", "timing_risks", "idea_order", "caveats"],
}


def connection():
    return local_connection(os.environ.get("EVOLAB_PLANNER_MODEL", DEFAULT_MODEL), os.environ.get("EVOLAB_OLLAMA_URL", DEFAULT_URL))


def status(send=None):
    """Whether the configured local model is available."""
    target = connection()
    try:
        tags = (send or _request)("GET", target["url"] + "/api/tags", None, 3)
    except (OSError, ValueError) as error:
        return {"available": False, "model": target["model"], "reason": f"Ollama isn't reachable at {target['url']} ({error})."}
    names = {model.get("name") for model in tags.get("models", [])}
    if target["model"] not in names:
        return {"available": False, "model": target["model"], "reason": f"Run `ollama pull {target['model']}` first."}
    return {"available": True, "model": target["model"], "reason": None}


def _request(method, url, body, timeout):
    request = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(), method=method,
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read())
    except urllib.error.URLError as error:
        raise OSError(str(getattr(error, "reason", error))) from None


def prompt(context):
    columns = "\n".join(
        f"- {column['name']} ({column['kind']}, {round(column['missing'] * 100)}% missing, e.g. {column['example']!r})"
        for column in context["columns"])
    ideas = "\n".join(f"- {idea['id']}: {idea['name']}" for idea in context["ideas"])
    memory = "\n".join(f"- {note}" for note in context["memory"]) or "- none"
    leaks = "\n".join(f"- {item['column']} alone reaches AUROC {item['auroc']:.2f}" for item in context["leakage"]) or "- none"
    return f"""You are the planning step of a careful research assistant. Plan a prediction study. Do not invent data.

Research question: {context['question']}
Outcome column: {context['target']} with counts {json.dumps(context['counts'])}
Columns available as predictors:
{columns}

Statistical leakage check (columns that alone almost perfectly predict the outcome):
{leaks}

What earlier verified studies on this same file found:
{memory}

Allowed ideas (each changes one thing about a logistic-regression baseline):
{ideas}

Return JSON with:
- summary: the question restated in one or two plain sentences a non-expert understands.
- timing_risks: predictor columns that were probably recorded AFTER the outcome, or are derived from it, with a short reason. Only use exact column names from the list. Empty if none.
- idea_order: every allowed idea id, most promising first for THIS data, each with a short data-specific reason. Put ideas that earlier studies found harmful last.
- caveats: up to 4 short warnings about this data (bias, confounding, what missing values may mean).
"""


def validate(raw, context):
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("The model did not return a JSON object.")
    names = {column["name"] for column in context["columns"]}
    allowed = [idea["id"] for idea in context["ideas"]]
    risks, seen = [], set()
    for item in data.get("timing_risks") or []:
        column = str(item.get("column", "")).strip() if isinstance(item, dict) else ""
        if column in names and column not in seen:
            seen.add(column)
            risks.append({"column": column, "reason": str(item.get("reason", "")).strip()[:240]})
    order, notes = [], {}
    for item in data.get("idea_order") or []:
        identifier = str(item.get("id", "")).strip() if isinstance(item, dict) else ""
        if identifier in allowed and identifier not in order:
            order.append(identifier)
            notes[identifier] = str(item.get("why", "")).strip()[:240]
    if len(order) < max(1, len(allowed) // 2):
        raise ValueError("The model's idea order didn't use the allowed ideas.")
    order += [identifier for identifier in allowed if identifier not in order]
    summary = str(data.get("summary", "")).strip()[:500]
    if not summary:
        raise ValueError("The model returned an empty summary.")
    caveats = [str(item).strip()[:240] for item in (data.get("caveats") or []) if str(item).strip()][:4]
    return {"summary": summary, "timing_risks": risks[:6], "order": order, "notes": notes, "caveats": caveats}


def plan(context, send=None):
    """Return the validated AI plan, or a record explaining why the rule-based plan is used."""
    target = connection()
    text = prompt(context)
    try:
        response = (send or _request)("POST", target["url"] + "/api/chat", {
            "model": target["model"], "stream": False, "think": False, "format": SCHEMA,
            "options": {"temperature": 0, "seed": 7},
            "messages": [{"role": "user", "content": text}],
        }, TIMEOUT)
        raw = response["message"]["content"]
        result = validate(raw, context)
    except (OSError, ValueError, KeyError, TypeError) as error:
        return {"used": False, "model": target["model"], "reason": f"AI planner unavailable, using the rule-based plan: {error}"}
    return {"used": True, "model": target["model"], "prompt": text, "response": raw, **result}
