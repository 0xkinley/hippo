"""Researcher-facing AI attribution. Raw provenance remains in the workspace."""
from functools import lru_cache
import json
import re

DRAFT = "Drafted by AI · check before relying"

# These are the historical signatures written by the gateway and screening workflow.
_ID = r"[\w.:/-]+"
_CREDIT = re.compile(rf"(?<![\w/])(?:Drafted by )?(?P<model>{_ID}) \((?:AI|OpenAI API), check before relying\)", re.I)
_SUMMARY = re.compile(rf"{_ID} \(AI draft from titles and available abstracts for (\d+ of \d+ included papers), check before citing\)", re.I)
_PLANNER = re.compile(rf"{_ID} via the AI gateway, checked by (?:hippo|EvoLab)['’]s rules", re.I)
_FEATURE = re.compile(rf"AI-written by {_ID}(?=; passed:)", re.I)
_GENERATOR = re.compile(rf"with {_ID} via Ollama\b|(?<=selected the numerical kernel implementations )with {_ID}(?= in )", re.I)
_METER = re.compile(rf"(?<=metered in a separate replay using ){_ID}(?=\. )", re.I)
_CONFIG = re.compile(r"\b(?:azure_endpoint|dev_ollama|(?:EVOLAB_)?(?:AZURE_OPENAI|OPENAI|OLLAMA)_[a-z0-9_]+)\b", re.I)
_NAMES = re.compile(
    r"(?<![\w])(?:(?:(?:chat)?gpt[-‐‑][\w.:/-]+|claude(?:[-‐‑][\w.:/-]+)?|"
    r"gemini(?:[-‐‑][\w.:/-]+)?|(?:meta[- ])?llama(?:[0-9.:_-][\w.:/-]*)?|"
    r"qwen[\w.:/-]*|(?:anthropic|mistral)(?:-[\w.:/-]+)?|deepseek(?:-[\w.:/-]+)?|"
    r"o[134](?:-(?:mini|pro|preview|20\d\d)[\w.-]*)?)|"
    r"(?:Microsoft )?Azure(?:[ _-]OpenAI)?|OpenAI(?: API)?|(?:Amazon |AWS )?Bedrock|Ollama)(?!\w)", re.I)
_META = {"ai_provider", "outline_provider", "outline_model_version", "model_tier", "model_version", "provider_version",
         "requested_model", "model_id", "ai_model"}
_AI_PARENTS = {"ai", "evoscientist", "planner_status", "hypothesis_generation", "code_generation", "model_usage", "shared_generation"}

# User-entered science and source quotations can legitimately discuss a provider
# (or a llama). They are evidence, not hippo attribution. They must round-trip.
_VERBATIM = {"question", "query", "title", "abstract", "quote", "filename", "pmid", "doi",
             "endpoint", "strain", "species", "cell_system", "intervention", "comparator", "research_question",
             "population", "exposure", "outcomes", "id", "fingerprint", "sha256", "email"}


@lru_cache(maxsize=128)
def _aliases(names):
    return re.compile(r"(?<![\w/-])(?:" + "|".join(re.escape(n) for n in names) + r")(?![\w/-])", re.I)


def text(value, *, identities=()):
    """Display app-generated text, including signatures in records from older releases."""
    if not isinstance(value, str) or not value:
        return value
    value = _CONFIG.sub("AI service configuration", value)
    value = _CREDIT.sub(DRAFT, value)
    value = _SUMMARY.sub(lambda m: f"{DRAFT} ({m[1]})", value)
    value = _PLANNER.sub(DRAFT, value)
    value = _FEATURE.sub(DRAFT, value)
    value = _GENERATOR.sub("with AI assistance", value)
    value = _METER.sub("AI assistance", value)
    # Match a snapshot suffix with its model, keeping punctuation at sentence boundaries.
    value = _NAMES.sub(lambda m: "AI" + m[0][len(m[0].rstrip(".")):], value)
    names = tuple(sorted({n for n in identities if isinstance(n, str) and n}, key=lambda n: (-len(n), n)))
    return _aliases(names).sub("AI", value) if names else value


def _ai_record(record, field):
    provider = record.get("provider")
    model = record.get("model")
    return (field in _AI_PARENTS or "model_tier" in record or "input_tokens" in record
            or "used" in record or "available" in record and "reason" in record
            or record.get("mode") == "agent" or "model_calls" in record
            or isinstance(provider, str) and _NAMES.fullmatch(provider)
            or isinstance(model, str) and _NAMES.fullmatch(model) and "species" not in record)


def identities(value):
    """Get exact deployment aliases from machine-labelled provenance within one source."""
    found = set()

    def collect(item, field):
        if isinstance(item, dict):
            if _ai_record(item, field) and isinstance(item.get("model"), str):
                found.add(item["model"])
            for key, child in item.items():
                collect(child, key)
        elif isinstance(item, (list, tuple)):
            for child in item:
                collect(child, field)
        elif isinstance(item, str) and (field == "by" or str(field).endswith("_by")):
            if credit := _CREDIT.fullmatch(item):
                found.add(credit["model"])
            elif _SUMMARY.fullmatch(item):
                found.add(item.split(" ", 1)[0])

    collect(value, "")
    return frozenset(found - {""})


def project(value, *, identities=()):
    """Return a fresh display projection without affecting storage or signatures."""
    def visit(item, field="", names=identities):
        if isinstance(item, dict):
            model = item.get("model")
            ai_record = _ai_record(item, field)
            if ai_record and isinstance(model, str) and model:
                names = (*names, model)
            result = {}
            for key, child in item.items():
                if key in _META or (ai_record and key in {"provider", "model"}) or (field == "evoscientist" and key == "url"):
                    continue
                if isinstance(child, str) and (key in _VERBATIM or key == "model" and not ai_record or
                        key == "text" and item.get("kind") in {"researcher", "user", "user-written"}):
                    result[key] = child
                elif key == "abstract" and isinstance(child, list) and all(isinstance(s, str) for s in child):
                    result[key] = list(child)
                else:
                    result[key] = visit(child, key, names)
            return result
        if isinstance(item, (list, tuple)):
            return [visit(child, field, names) for child in item]
        if isinstance(item, str):
            if isinstance(field, str) and (field == "by" or field.endswith("_by")) and (item in names or _NAMES.fullmatch(item)):
                return DRAFT
            if field in {"result_summary", "arguments", "summary"} and item.lstrip().startswith(("{", "[")):
                try:
                    structured = json.loads(item)
                except (ValueError, RecursionError):
                    pass  # Some feed summaries are truncated for display.
                else:
                    mapped = visit(structured, field, names)
                    if mapped != structured:
                        return json.dumps(mapped, ensure_ascii=False, separators=(", ", ": "))
            return text(item, identities=names)
        return item
    return visit(value)
