"""Typed capabilities for EvoLab agents. A spec receives only its explicitly named tools."""

from dataclasses import dataclass
from types import MappingProxyType
from typing import Callable

from .. import data_policy
from . import literature, proposals, research


@dataclass(frozen=True)
class ToolContext:
    store: object
    project: dict
    receipts: tuple = ()
    propose: Callable | None = None
    call_subagent: Callable | None = None
    extract: Callable | None = None
    evidence: dict | None = None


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


def checked_arguments(tool, args):
    """Give typed publication IDs a specific field when inspecting args and replaying past calls."""
    category = "public" if tool.data_classes == PUBLIC else "user_text"
    data = dict(args)
    for field in {"read_full_text": ("pmid_or_pmcid",), "extract_fields": ("source",)}.get(tool.name, ()):
        reference = data.pop(field)
        data["pmcid" if reference.startswith("PMC") else "pmid"] = reference
    return {"class": category, "data": data}


def _propose(ctx, args):
    if ctx.propose is None or not args["receipts"] or any(r not in ctx.receipts for r in args["receipts"]):
        raise ValueError("Choose supporting receipts from this run.")
    return proposals.tool_result(ctx.propose(args["kind"], args["payload"], args["receipts"]))


def _child(ctx, args):
    if ctx.call_subagent is None:
        raise ValueError("Delegation is available only to the orchestrator.")
    return ctx.call_subagent(args["name"], args["goal"])


def _tool(name, summary, inputs, outputs, fn, classes, latency, *, cost=0.0, side_effects="none", optional=()):
    def handle(ctx, args):
        result = fn(ctx, args)
        if len(classes) == 1:
            result = (classes[0], result)
        category, value = result
        if category not in classes or not data_policy.may_send_to_ai(category):
            raise ValueError("This tool returned an unexpected data class.")
        return ToolResult(category, value)
    return Tool(name, summary, obj(inputs, required=[k for k in inputs if k not in optional]), outputs,
                classes, side_effects, cost, latency, handle)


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
FIELDS = obj({k: text(300) for k in research.COMPARISON_FIELDS})
CELL = obj({"location": text(), "text": text(512)})
EXTRACT_OUTPUT = obj({"fields": array(obj({"field": text(80, 1), "value": text(250, 1), "quote": text(1000, 1),
                                           "location": text(300, 1)}), 12)})
RECEIPTS = array(text(24, 2), 20, 1)
NOTE = obj({"text": text(1000, 1)})
PROJECT = obj({"section": text(20), "question": text(), "study_type": text(), "fields": FREE_OBJECT,
               "status": text(), "steps": array(obj({"title": text(), "status": text()})),
               "analyses": array(obj({"id": ID, "data_kind": text()}))}, required=["section"])
LAB = obj({"data_kind": text(), "available_outcomes": {"type": "integer"}, "outcomes": array(obj({
    "outcome": text(), "effect_unit": text(), "plot_unit": text(), "available_summaries": {"type": "integer"}, "available_tests": {"type": "integer"},
    "summaries": array(obj({"group": text(), "time_point": text(), "n": {"type": "integer"},
                            "mean": NULL_NUMBER, "sd": NULL_NUMBER}), 16),
    "tests": array(obj({"label": text(), "role": text(), "test": text(), "p": NULL_NUMBER, "p_adjusted": NULL_NUMBER, "effect": NULL_NUMBER,
                        "interval": {"type": ["array", "null"], "items": NULL_NUMBER, "maxItems": 2}}), 16)
}), 16)})
CLINICAL = obj({"data_kind": text(), "incidence": FREE_OBJECT, "comparison": FREE_OBJECT})
PROPOSAL = obj({"id": ID, "kind": choice("review_note"), "status": choice("pending"), "text": text(1000), "receipts": RECEIPTS})

_TOOLS = (
    _tool("get_project", "Read an approved project section. Overview contains the research question and study type.",
          {"section": choice("overview", "question", "ask", "design", "protocol", "run_kit", "results")},
          PROJECT, research.get_project, USER + AGGREGATES, 0.05),
    _tool("call_subagent", "Delegate to an available specialist and inspect its final findings and receipt references.",
          {"name": choice("project_summariser"), "goal": text(500, 1)},
          obj({"name": text(), "run_id": ID, "status": text(), "output": {"type": ["object", "null"]}}),
          _child, USER, 8, cost=.05),
    _tool("propose", "Create a pending review note with supporting receipt IDs. The researcher can apply or dismiss it.",
          {"kind": choice("review_note"), "payload": NOTE, "receipts": RECEIPTS},
          PROPOSAL, _propose, USER, 0.1, side_effects="proposal"),
    _tool("pubmed_search", "Search public PubMed citations using approved keywords and optional fixed filters.",
          {"query": QUERY, "filters": array(choice(*literature.FILTERS), 3), "max": {"type": "integer", "minimum": 1, "maximum": 20}},
          obj({"papers": array(obj({"pmid": PMID, "title": text(2000), "year": text(4), "journal": text()}))}),
          literature.pubmed_search, PUBLIC, 2),
    _tool("europepmc_search", "Search Europe PMC metadata with an explicit preprint switch.",
          {"query": QUERY, "include_preprints": {"type": "boolean"}},
          obj({"papers": array(obj({"source": text(), "reference": text(), "pmcid": text(12), "title": text(2000), "preprint": {"type": "boolean"}}), 10)}),
          literature.europepmc_search, PUBLIC, 2),
    _tool("trials_search", "Search ClinicalTrials.gov for matching registered trials with posted results.", {"query": QUERY},
          obj({"trials": array(obj({"nct_id": text(), "title": text(2000), "status": text(), "phase": text(),
                                   "conditions": array(text()), "enrolled": {"type": ["integer", "null"]}}), 8)}),
          literature.trials_search, PUBLIC, 2),
    _tool("read_abstract", "Read an abstract by PubMed ID.", {"pmid": PMID},
          obj({"pmid": PMID, "title": text(2000), "text": text(16000), "location": text()}), literature.read_abstract, PUBLIC, 1),
    _tool("read_full_text", "Read open-access article sections and labelled table cells. Use an empty section for the start.",
          {"pmid_or_pmcid": ARTICLE, "section": SECTION},
          obj({"source": ARTICLE, "sections": array(obj({"location": text(200), "text": text(3000), "cells": array(CELL)}), 4)}),
          literature.read_full_text, PUBLIC, 2, optional=("section",)),
    _tool("extract_fields", "Extract verbatim values and their exact quotes and locations from a public article.",
          {"source": ARTICLE, "section": SECTION, "fields": array(choice(*research.COMPARISON_FIELDS, "mean", "sd", "se", "unit"), 12, 1)},
          EXTRACT_OUTPUT, literature.extract_fields, PUBLIC, 5, cost=.02, optional=("section",)),
    _tool("compare_design", "Compare explicitly reported design fields; empty inputs are unknown.",
          {"design": FIELDS, "study_record": FIELDS},
          obj({"fields": array(obj({"field": text(), "planned": text(), "reported": text(), "match": choice("match", "mismatch", "unknown")}))}),
          research.compare_design, USER, .02),
    _tool("power", "Calculate n from a two-group mean difference and SD, group means and SDs, or two event proportions (empty SD).",
          {"design": choice("two_group", "one_way", "factorial_2x2", "two_proportions"),
           "effect": {"anyOf": [NUMBER, array(NUMBER, 12, 2)]}, "sd": {"anyOf": [NUMBER, array(NUMBER, 12)]}, "alpha": NUMBER, "power": NUMBER},
          obj({"n_per_group": {"type": ["integer","null"]}, "assumptions": text(1500), "inputs": FREE_OBJECT, "method": text(1500)}),
          research.plan_power, USER, .5),
    _tool("virtual_mouse_forecast", "Read a simulated prediction for the primary outcome in the current locked design.",
          {"locked_design": {"type": "integer", "minimum": 1}},
          obj({"outcome": text(), "arm": text(), "day": NUMBER, "support": text(), "reason": text(1500),
               "effect": NULL_NUMBER, "interval": {"type": ["array","null"], "items": NULL_NUMBER, "maxItems": 2},
               "held_out_mae": NULL_NUMBER, "fitted_model_note": text(1500)}), research.forecast, USER, 2),
    _tool("run_locked_analysis", "Compute the locked lab plan and return only aggregate statistics; patient analysis runs in the browser.",
          {"dataset_id": ID}, LAB, research.run_locked, ("lab_aggregate",), 2),
    _tool("get_analysis", "Read a saved lab aggregate or a revalidated protected clinical result.", {"id": ID},
          {"oneOf": [LAB, CLINICAL]}, research.get_analysis, AGGREGATES, .2),
)

REGISTRY = MappingProxyType({tool.name: tool for tool in _TOOLS})
# These capabilities require new science and a benchmark in a later session.
# Unimplemented identifiers must not be advertised in a provider tool list.
PLANNED = MappingProxyType({"alternative_analysis": "7.4", "assumption_checks": "7.4",
                            "cost_lookup": "7.3", "feasibility_inputs": "7.3"})
