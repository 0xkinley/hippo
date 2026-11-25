"""Generate a prediction plan from the requested question and safe column metadata."""

from . import ai_gateway
from .public_errors import validation_message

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


def status():
    return ai_gateway.status()


PLAN_INSTRUCTIONS = (
    "Plan a prediction study using only the supplied metadata. Restate the research question. Flag columns whose "
    "names suggest a measurement taken after the outcome. Rank the allowed interventions for a logistic-regression "
    "baseline, accounting for the leakage check and earlier results. Give up to four data-specific caveats."
)


def validate(data, context):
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
    profile = {"target": context["target"], "class_counts": list(context["counts"].values()),
               "columns": {col["name"]: {"type": col["kind"], "missing": col["missing"]} for col in context["columns"]},
               "leakage_auroc": {item["column"]: item["auroc"] for item in context["leakage"]},
               "prior_findings": context["memory"], "allowed_ideas": context["ideas"]}
    parts = [{"class": "user_text", "text": context["question"]}, {"class": "lab_aggregate", "data": profile}]
    try:
        data, model = ai_gateway.complete("Plan prediction study", parts, schema=SCHEMA, send=send,
                                          wire="chat", timeout=TIMEOUT, instructions=PLAN_INSTRUCTIONS)
        result = validate(data, context)
    except (OSError, ValueError, KeyError, TypeError) as error:
        message = validation_message(error, "AI planning is unavailable.")
        return {"used": False, "reason": message + " EvoLab used the rule-based plan."}
    return {"used": True, "model": model, **result}
