"""Shared, typed agent tool contracts and bounded JSON schema builders."""
from dataclasses import dataclass
from typing import Callable

from .. import data_policy


@dataclass(frozen=True)
class ToolContext:
    store: object
    project: dict
    receipts: tuple = ()
    propose: Callable | None = None
    call_subagent: Callable | None = None
    extract: Callable | None = None
    evidence: dict | None = None
    run_id: str | None = None


@dataclass(frozen=True)
class ToolResult:
    data_class: str
    value: dict


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_schema: dict
    output_schema: dict
    data_classes: tuple
    side_effects: str
    cost_hint_usd: float
    latency_hint_s: float
    handler: Callable
    normalize_arguments: Callable | None = None

    def __post_init__(self):
        if self.side_effects != ("proposal" if self.name == "propose" else "none"):
            raise ValueError("Only propose may change project content.")
        if not self.data_classes or not all(data_policy.may_send_to_ai(c) for c in self.data_classes):
            raise ValueError("A tool may return only gateway-approved data classes.")


def obj(properties, *, required=None):
    return {"type": "object", "additionalProperties": False, "properties": properties,
            "required": list(properties) if required is None else required}


def array(items, size=20, minimum=0):
    return {"type": "array", "items": items, "maxItems": size, "minItems": minimum}


def text(limit=500, minimum=0):
    return {"type": "string", "maxLength": limit, "minLength": minimum}


def choice(*options):
    return {"type": "string", "enum": list(options)}


def _tool(name, summary, inputs, outputs, fn, classes, latency, *, cost=0.0, side_effects="none", optional=(),
          normalize_arguments=None):
    def handle(ctx, args):
        result = fn(ctx, args)
        if len(classes) == 1:
            result = (classes[0], result)
        category, value = result
        if category not in classes or not data_policy.may_send_to_ai(category):
            raise ValueError("This tool returned an unexpected data class.")
        return ToolResult(category, value)
    return Tool(name, summary, obj(inputs, required=[k for k in inputs if k not in optional]), outputs,
                classes, side_effects, cost, latency, handle, normalize_arguments)


PUBLIC, USER = ("public",), ("user_text",)
AGGREGATES = ("lab_aggregate", "patient_aggregate")
NUMBER = {"type": "number"}
NULL_NUMBER = {"anyOf": [{"type": ["number", "null"]}, {"type": "string", "pattern": r"^-?\d\.\d{4}e[+-]\d+$"}]}
ID = {"type": "string", "pattern": "^[0-9a-f]{16}$", "maxLength": 16}
PMID = {"type": "string", "pattern": "^[1-9][0-9]{0,8}$", "maxLength": 9}
ARTICLE = {"type": "string", "pattern": "^(PMC)?[1-9][0-9]{0,8}$", "maxLength": 12}
SECTION = {"type": ["string", "null"], "maxLength": 200}
FREE_OBJECT = {"type": "object"}
QUERY = text(400, 2)
RECEIPTS = array(text(24, 2), 20, 1)
