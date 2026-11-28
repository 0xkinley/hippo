"""Bounded, receipt-backed selections from the current Know recommendations."""

from string import ascii_uppercase

from .. import frame, openai_review
from . import runtime
from .contracts import PUBLIC, _tool, array, choice, obj, text


SLOTS = ascii_uppercase[:10]
GOAL = "Suggest a few promising comparisons from this project's evidence map."
TOOL = "frame_shortlist_candidates"


def _options(state):
    excluded = {item["ref"] for item in (*state["pins"], *state["parked"])}
    return dict(zip(SLOTS, (item for item in state["recommendations"] if item["ref"] not in excluded)))


def _candidates(ctx, _args):
    launch = runtime.load_run(ctx.store, ctx.project["id"], ctx.run_id)["launch"]
    state = frame.state(ctx.store, ctx.project)
    if state["revision"] != launch["revision"] or state["evidence_fingerprint"] != launch["evidence_fingerprint"]:
        raise ValueError("The shortlist or evidence changed. Open Frame and try again.")
    items = []
    for slot, item in _options(state).items():
        sources = [{"source": "PMID " + receipt["id"] if receipt["id"].isdecimal() else receipt["id"], "quote": receipt["quote"]}
                   for receipt in item["receipts"] if receipt["quote"]]
        if sources:
            items.append({"option": slot, "title": item["title"], "reason": item["reason"], "sources": sources[:3]})
    return {"items": items}


def tool_definition():
    source = obj({"source": text(32, 1), "quote": text(2000, 1)})
    candidate = obj({"option": choice(*SLOTS), "title": text(1000, 1), "reason": text(2000, 1), "sources": array(source, 3, 1)})
    return _tool(TOOL, "Read comparisons and their source passages from the saved evidence map.", {},
                 obj({"items": array(candidate, 10)}), _candidates, PUBLIC, .1)


def _validate(output, receipts):
    receipt = receipts.get(output["receipts"][0])
    if not receipt or receipt["tool"] != TOOL:
        raise ValueError("Use the receipt for the saved evidence map.")
    available = {item["option"] for item in receipt["value"]["items"]}
    chosen = output["options"]
    if len(set(chosen)) != len(chosen) or not set(chosen) <= available:
        raise ValueError("Select distinct options from the cited receipt.")


SPEC = runtime.AgentSpec(
    name="frame_shortlist", version="1", tools=(TOOL,), max_steps=4, max_tool_calls=2, max_usd=.08, timeout_s=50,
    instructions=("Call frame_shortlist_candidates to read the saved comparisons. Pick up to three comparisons "
                  "that are distinct and have useful source passages. Cite the receipt ID. Use only the returned "
                  "option letters. Select fewer when the available context is weak. Return no scientific prose."),
    output_schema=obj({"receipts": array(text(24, 1), 1, 1), "options": array(choice(*SLOTS), 3)}), validate_output=_validate,
)


def run(store, project, state, *, user, transport, launch):
    launch = {**launch, "revision": state["revision"], "evidence_fingerprint": state["evidence_fingerprint"]}
    context = {"page": "frame", "trigger": "frame_suggest"}
    started = runtime.initialise_run(SPEC, GOAL, context, store=store, project=project["id"], user=user, launch=launch)
    record = runtime.run_agent(SPEC, GOAL, context, store=store, project=project["id"], user=user,
                               transport=transport, run_id=started["id"])
    if record["status"] != "done" or not record.get("output") or not record.get("model"):
        return None
    by = openai_review.by(record["model"])
    options = _options(state)
    return [{"ref": options[slot]["ref"], "by": by} for slot in record["output"]["options"]]
