"""Bounded study-brief alternatives based on the selected Frame opportunity."""

from dataclasses import replace
import re
from string import ascii_uppercase

from .. import datasources, frame, know_job, openai_review, study_brief, study_types
from . import novelty, runtime, validation
from .contracts import USER, _tool, array, choice, obj, text


INPUT = "brief_writer_context"
GOAL = "Draft distinct study briefs for the selected research opportunity."
ALIASES = tuple(ascii_uppercase[:20])
THREE_SLOTS = ("first", "second", "third")
HYPOTHESES = {
    "higher": "The primary outcome is expected to be higher in the exposed group than in the comparison group.",
    "lower": "The primary outcome is expected to be lower in the exposed group than in the comparison group.",
    "different": "The primary outcome is expected to differ between the exposed and comparison groups.",
    "no_material_difference": "The primary outcome is expected to be similar in the exposed and comparison groups.",
    "associated": "Exposure is expected to be associated with the primary outcome.",
}
PUBLIC_DATA = re.compile(r"\b(?:public(?:ly (?:available|accessible))?|open(?: access)?) (?:datasets?|data sets?|data)\b",
                         re.IGNORECASE)
QUESTION_FIELDS = (*dict.fromkeys(
    key for kind in (study_types.DEFAULT, study_types.CLINICAL)
    for key in study_types.get(kind)["question_fields"]), *frame.POPULATION_FIELDS)
QUESTION = obj({key: text(500) for key in QUESTION_FIELDS})
SOURCE = obj({"alias": choice(*ALIASES), "quote": text(1800, 1)})
DATASET = obj({"id": {"type": "integer", "minimum": 1}, "name": text(120, 1), "about": text(500, 1)})
VARIANT = obj({
    "title": text(120, 1), "question": QUESTION, "hypothesis": text(700, 1),
    "primary_outcome": obj({key: text(500, 1) for key in study_brief.PRIMARY_FIELDS}),
    "secondary_outcomes": array(text(350, 1), 5), "route": choice(*study_brief.ROUTES),
    "what_it_can_show": text(800, 1), "prior_refs": array(choice(*ALIASES), 8),
    "known_pitfalls": array(obj({"reason": text(500, 1), "refs": array(choice(*ALIASES), 4, 1)}), 8),
    "data_or_resources_needed": array(text(350, 1), 8), "approvals": array(text(350, 1), 8),
    "why_this_brief": text(700, 1),
})
THREE_VARIANT = obj({
    **{key: schema for key, schema in VARIANT["properties"].items() if key != "question"},
    "hypothesis": choice(*HYPOTHESES),
})


def _publications(context):
    distinct = {}
    for item in context["receipts"]:
        if item.get("source") and 0 < len(item.get("quote") or "") <= 1800:
            distinct.setdefault((item["source"], item["quote"]), item)
    return dict(zip(ALIASES, distinct.values()))


def _datasets(store, project):
    saved = know_job.resources(store, project["id"], project=project)["openml"]
    matches = [datasources.BY_ID[item["id"]] for item in saved if item.get("id") in datasources.BY_ID]
    return [{key: row[key] for key in DATASET["properties"]} for row in matches[:3]]


def _context_fields(project, item):
    fields = item.get("fields") or item.get("comparison") or {}
    question = project.get("question_structured") or {}
    fields = {**question, **{key: fields[key] for key in QUESTION_FIELDS if fields.get(key)}}
    comparison = item.get("comparison") or {}
    for key, other in (("exposure", "intervention"), ("comparison", "comparator"), ("outcomes", "endpoint")):
        if comparison.get(other):
            fields[key] = comparison[other]
    return {key: fields.get(key, "") for key in QUESTION_FIELDS}


def _inputs(ctx, _args):
    launch = runtime.load_run(ctx.store, ctx.project["id"], ctx.run_id)["launch"]
    context = study_brief.working_context(ctx.store, ctx.project)
    if not context or context["based_on"] != launch["brief_binding"]:
        raise ValueError("The selected gap changed. Review Frame and try again.")
    item = context["opportunity"]
    kind = ctx.project["study_type"]
    checks = context.get("check") or {}
    return {"study_type": kind, "lens": context["lens"], "project_question": ctx.project["question"], "opportunity": item["title"],
            "fields": _context_fields(ctx.project, item),
            "available_routes": list(study_brief.AVAILABLE[kind]), "verdict": checks.get("verdict", ""),
            "datasets": launch["brief_catalog"],
            "sources": [{"alias": alias, "quote": row["quote"]}
                        for alias, row in _publications(context).items()]}


def tool_definition():
    return _tool(INPUT, "Read the chosen gap, saved question fields, and exact sources already in Frame.",
                 {}, obj({"study_type": text(50, 1), "lens": choice(*frame.LENSES),
                          "project_question": text(500, 1), "opportunity": text(1000, 1),
                          "fields": QUESTION, "available_routes": array(choice(*study_brief.ROUTES), 6, 1),
                          "verdict": text(40), "sources": array(SOURCE, len(ALIASES)),
                          "datasets": array(DATASET, 3)}), _inputs, USER, .2)


def _materialize(output, kind, publications, datasets, lens, question_source, *, exact_three=False):
    fields = study_types.get(kind)["question_fields"]
    variants = []
    options = output["variants"]
    if exact_three:
        options = [options[slot] for slot in THREE_SLOTS]
    for option in options:
        prior = option["prior_refs"]
        if len(set(prior)) != len(prior) or any(ref not in publications for ref in prior):
            raise ValueError("Choose distinct prior evidence aliases from the source list.")
        brief = {key: value for key, value in option.items() if key not in ("prior_refs", "known_pitfalls")}
        if exact_three:
            brief["question"] = {key: question_source[key] for key in fields}
            brief["question"]["outcomes"] = brief["primary_outcome"]["name"]
            brief["hypothesis"] = HYPOTHESES[option["hypothesis"]]
        else:
            brief["question"] = {key: option["question"][key] for key in fields}
        if lens == "public_health":
            brief["question"].update({key: question_source[key] for key in frame.POPULATION_FIELDS if question_source.get(key)})
        brief["prior_evidence"] = [{key: publications[ref][key] for key in ("source", "quote")} for ref in prior]
        if brief["route"] == "public_data":
            if not datasets:
                raise ValueError("Choose a different route when the saved catalog has no public dataset to evaluate.")
            brief["data_or_resources_needed"] = [*brief["data_or_resources_needed"],
                *(f"Check variable and population fit in OpenML #{item['id']} · {item['name']}." for item in datasets)]
        brief["known_pitfalls"] = []
        for item in option["known_pitfalls"]:
            if any(ref not in publications for ref in item["refs"]):
                raise ValueError("Choose source aliases for the known pitfalls.")
            brief["known_pitfalls"].append({"reason": item["reason"],
                                            "receipts": [publications[ref]["id"] for ref in item["refs"]]})
        # The model cannot enter a meaningful difference, feasibility estimate or risk acknowledgement.
        variants.append(brief)
    return variants


def _validate(output, receipts, *, exact_three=False):
    receipt = receipts.get(output["receipts"][0])
    if not receipt or receipt["tool"] != INPUT:
        raise ValueError("Cite the receipt returned by brief_writer_context.")
    value = receipt["value"]
    publications = {row["alias"]: {**row, "id": row["alias"], "source": "Source " + row["alias"]}
                    for row in value["sources"]}
    variants = _materialize(output, value["study_type"], publications, value["datasets"], value["lens"],
                            value["fields"], exact_three=exact_three)
    for slot, brief in zip(THREE_SLOTS, variants):
        if validation._numbers(brief["hypothesis"]):
            raise ValueError(f"{slot} hypothesis: use a qualitative prediction and record timing in primary_outcome.timing.")
    if exact_three:
        approaches = set()
        for slot, brief in zip(THREE_SLOTS, variants):
            if brief["route"] not in value["available_routes"]:
                raise ValueError(f"{slot} route: choose one of the available study routes in the context receipt.")
            if brief["route"] == "user_data" and any(PUBLIC_DATA.search(text) for text in (
                    brief["title"], brief["primary_outcome"]["measurement"], *brief["data_or_resources_needed"])):
                raise ValueError(f"{slot} route: user_data requires researcher-provided data. "
                                 "Use public_data only when there is a saved catalog match.")
            outcome = novelty._canonical("outcome", brief["primary_outcome"]["name"])
            approach = (brief["route"], frozenset(study_brief._concept(outcome)))
            if approach in approaches:
                raise ValueError(f"{slot} proposal: change the route or choose a substantively different primary outcome.")
            approaches.add(approach)
    study_brief.validate_suggestions({"study_type": value["study_type"]}, variants, list(publications.values()))


def _prepare(receipts):
    if any(item["tool"] == INPUT for item in receipts.values()):
        return []
    return [{"name": INPUT, "arguments": {"step_note": "Read the selected comparison and its saved publications."}}]


def _bind_receipt(output, receipts):
    source = next((item["id"] for item in receipts.values() if item["tool"] == INPUT), None)
    if source:
        output["receipts"] = [source]
    return output


def _synthesis_schema(schema, receipts):
    context = next((item["value"] for item in receipts.values() if item["tool"] == INPUT), None)
    if context and not context["datasets"]:
        schema["properties"]["variants"]["items"]["properties"]["route"] = choice(
            *(route for route in study_brief.ROUTES if route != "public_data"))
    return schema


def _three_synthesis_schema(schema, receipts):
    context = next((item["value"] for item in receipts.values() if item["tool"] == INPUT), None)
    if context:
        routes = [route for route in context["available_routes"] if route != "public_data" or context["datasets"]]
        for slot in schema["properties"]["variants"]["properties"].values():
            slot["properties"]["route"] = choice(*routes)
    return schema


SPEC = runtime.AgentSpec(
    name="brief_writer", version="2", model_tier="strong", synthesis_tier="strong", tools=(INPUT,),
    max_steps=5, max_tool_calls=2, max_parallel=1, max_usd=.20, timeout_s=75,
    prepare_on_start=True, prepare_synthesis=_prepare, synthesize_when=lambda receipts, _: bool(receipts),
    canonical_output=_bind_receipt, synthesis_schema=_synthesis_schema,
    instructions=(
        "The brief_writer_context receipt includes the selected comparison. Return three genuinely different, "
        "falsifiable proposals when evidence and routes support them, or two if only two are defensible. "
        "Vary route or primary outcome first. If two suitable routes exist, use a different primary outcome "
        "such as a separate aspect of the same condition for the third alternative. Keep the selected exposure "
        "and comparison. Use short titles of at most twelve words. "
        "Describe association or causation in terms of the proposed design. Use the saved question fields; keep "
        "unknown species, strain or sex blank. In the public health lens use PECO and preserve any specified "
        "setting and population scale. Keep unknown context blank. Consider population burden, equity, expected "
        "policy relevance and availability of surveillance or registry data as questions to check. "
        "Hypotheses are qualitative. Use either 'the selected group' or a nonnumeric name in the hypothesis "
        "instead of numbered terms or abbreviations, even when they describe the population. Never invent effect sizes, sample "
        "sizes, budgets, dataset names or approvals. Cite exact saved evidence by alias only and use aliases for "
        "pitfalls only when the passage supports them. Leave known_pitfalls empty when there is no supporting "
        "passage; never include an entry with an empty refs list. Use at most three prior_refs per brief. "
        "Avoid numbers and spelled-out quantities in draft prose. Use exact timing from the selected question "
        "only in question.time_frame or primary_outcome.timing. Identify "
        "what resources would be needed. A resource requirement is not a claim that it has been secured. "
        "Use the public_data route only if the input lists saved catalog matches. Describe what you would verify "
        "in those datasets before choosing one. Offer a short reason for each alternative and cite the input receipt."
    ),
    output_schema=obj({"receipts": array(text(24, 1), 1, 1), "variants": array(VARIANT, 3, 2)}),
    validate_output=_validate,
)

THREE_SPEC = replace(
    SPEC, version="3", synthesis_schema=_three_synthesis_schema,
    output_schema=obj({"receipts": SPEC.output_schema["properties"]["receipts"],
                       "variants": obj(dict.fromkeys(THREE_SLOTS, THREE_VARIANT))}),
    validate_output=lambda output, receipts: _validate(output, receipts, exact_three=True),
    instructions=(
        "Use only the selected Frame comparison and its saved sources and catalog matches. Fill all three "
        "required proposal slots. Keep the saved population, exposure and comparator, which Hippo copies into "
        "the briefs. Keep the first proposal close to the saved outcome via a supported route. In the other "
        "slots, use a genuinely different primary outcome or supported route. Rephrasing or retiming the same "
        "outcome on the same route does not count. For lab projects consider an animal experiment. For clinical "
        "projects consider a chart review. For the public health lens use a saved public dataset when it fits, "
        "and identify what needs checking before use. Public datasets belong only under the public_data route. "
        "If the catalog is empty, use different outcomes on the same feasible route or propose a distinct "
        "design using data the researcher could supply. Treat private data access and approvals as requirements. "
        "For each proposal select the qualitative hypothesis direction for its primary outcome. Keep precise "
        "assessment timing only in primary_outcome.timing and use the saved timing verbatim if known. "
        "Use short titles of at most twelve words and brief individual field values. Omit optional secondary "
        "outcomes and pitfalls unless specific and supported. Avoid digits and spelled-out quantities in prose. "
        "Never invent effect sizes, sample sizes, budgets, citations, dataset names or approvals. "
        "Use up to three saved evidence aliases for each proposal where relevant. Leave both prior_refs and "
        "known_pitfalls empty if no excerpts are supplied. State what the design can show without making "
        "causal claims from observational data. Catalog entries describe available variables and do not establish "
        "associations. Describe measurements and access as plans to verify and do not assume results in advance."
    ),
)


def run(store, project, context, *, user, transport, launch, target_count=None):
    exact_three = target_count == len(THREE_SLOTS)
    spec = THREE_SPEC if exact_three else SPEC
    datasets = _datasets(store, project)
    started = runtime.initialise_run(spec, GOAL, {"page": "frame", "trigger": "frame_brief"},
                                     store=store, project=project["id"], user=user,
                                     launch={**launch, "brief_binding": context["based_on"], "brief_catalog": datasets})
    record = runtime.run_agent(spec, GOAL, {"page": "frame", "trigger": "frame_brief"},
                               store=store, project=project["id"], user=user,
                               transport=transport, run_id=started["id"])
    if record["status"] != "done" or not record.get("output") or not record.get("model"):
        return None
    variants = _materialize(record["output"], project["study_type"], _publications(context), datasets, context["lens"],
                            _context_fields(project, context["opportunity"]), exact_three=exact_three)
    challenge = context.get("challenge") or {}
    issues = challenge.get("issues", [])
    risks = [{"reason": item["reason"], "severity": item["severity"],
              "receipts": [study_brief.report_receipt_id("challenge", challenge, ref)
                           for ref in item["receipts"]]} for item in issues[:3]]
    for brief in variants:
        brief["risks"] = risks
    return variants, openai_review.by(record["model"])
