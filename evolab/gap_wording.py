"""Word a computed empty cell without letting a language model supply scientific facts."""

import hashlib
import json

from . import openai_review
from .storage import file_lock, read_json, write_json

TEMPLATES = (
    "In the findings extracted from the reviewed abstracts, there is no entry for {endpoint} under {comparison} {context}.",
    "For {comparison} {context}, the extracted findings from the reviewed abstracts have no entry for {endpoint}.",
)
COMBINATION = "For the combination {comparison} {context}, this map has no finding on {endpoint} in the reviewed abstracts."
RULE_BY = "hippo evidence map (rule-based wording)"
PRODUCER = "hippo gap wording"


def _options(gap):
    if not isinstance(gap, dict):
        raise ValueError("Select an empty comparison from the evidence map.")
    fields = {key: gap.get(key, "") for key in ("endpoint", "intervention", "comparator", "time_point", "species", "cell_system")}
    if any(not isinstance(value, str) for value in fields.values()) or not fields["endpoint"].strip():
        raise ValueError("The selected gap needs a measured endpoint and text comparison fields.")
    arm = fields["intervention"] or "an unreported intervention"
    comparison = arm + (" versus " + fields["comparator"] if fields["comparator"] else " (comparator unreported)")
    context = [fields["species"] or "species unreported"]
    if fields["cell_system"]:
        context.append(fields["cell_system"])
    context.append(fields["time_point"] or "time point unreported")
    templates = (*TEMPLATES, COMBINATION) if gap.get("derived") else TEMPLATES
    return {template: template.format(endpoint=fields["endpoint"], comparison=comparison,
                                      context="(" + ", ".join(context) + ")") for template in templates}


def phrase(row, send=None):
    """Choose a constrained phrasing. Fill the placeholders locally from the selected matrix row."""
    options = _options(row)
    schema = {"type": "object", "properties": {"sentence": {"type": "string", "enum": list(options)}},
              "required": ["sentence"], "additionalProperties": False}
    prompt = ("Select the clearest plain-language sentence for a researcher reading an empty cell in an evidence map. "
              "Keep every placeholder literal. The application fills the scientific fields from the computed map. "
              "The claim must be limited to findings extracted from this project's reviewed abstracts. "
              + ("The row describes a computed combination of interventions." if row.get("derived")
                 else "The intervention row has reports on other endpoints."))
    try:
        data, model = openai_review.ask([{"class": "public", "data": {"combination": bool(row.get("derived"))}}],
                                        schema, send, purpose="Phrase evidence gap", instructions=prompt)
        if set(data) != {"sentence"} or not isinstance(data["sentence"], str) or data["sentence"] not in options:
            raise ValueError("The response did not select a permitted phrasing.")
        return {"text": options[data["sentence"]], "by": openai_review.by(model)}
    except (OSError, KeyError, TypeError, ValueError):
        return {"text": options[TEMPLATES[0]], "by": RULE_BY}


def cached_phrase(folder, gap, send=None):
    options = _options(gap)
    canonical = json.dumps(gap, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    digest = hashlib.sha256(canonical.encode()).hexdigest()
    path = folder / "gap-wording" / f"{digest}.json"
    with file_lock(path.with_suffix(".lock"), blocking=True):
        if path.is_file():
            try:
                saved = read_json(path)
            except ValueError:
                saved = None
            if (isinstance(saved, dict) and saved.get("producer") in (PRODUCER, "EvoLab gap wording") and saved.get("gap") == gap
                    and openai_review.is_author(saved.get("by")) and saved.get("text") in options.values()):
                return {"text": saved["text"], "by": saved["by"]}
        result = phrase(gap, send)
        write_json(path, {**result, "producer": PRODUCER, "gap": gap})
        return result
