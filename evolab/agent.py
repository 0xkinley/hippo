"""The research agent: after every result, decide the next experiment.

Tools the agent can call:
  run_experiment(parent, change)  - apply one allowed change to an experiment it has already seen
  finish(reason)                  - stop searching and hand the best experiment to the verifier

Each step offers only the moves that are valid and untried, and the provider's structured output
restricts the answer to that menu.

There is deliberately no tool for the final exam. The agent only ever sees practice
(validation) scores; the verifier opens the sealed test rows after the agent finishes.
Every proposal is validated. A rejected or failed proposal is recorded in the trace and the
step falls back to EvoLab's rule search, so a weak model can't stall or corrupt a study.
"""

import json

from . import ai_gateway

MIN_EXPERIMENTS_BEFORE_FINISH = 3
MAX_FAILURES = 3
def schema(moves):
    """Structured output restricted to the moves that are actually available."""
    return {
        "type": "object",
        "properties": {
            "thought": {"type": "string"},
            "move": {"type": "string", "enum": [*moves, "finish"]},
            "why": {"type": "string"},
        },
        "required": ["thought", "move", "why"],
    }


def decide(context, send=None):
    """Ask the model for the next action. Returns (proposal, raw_text) or raises ValueError/OSError."""
    summary = {"metric": context["metric"], "baseline": round(context["baseline"], 4),
               "practice_scores": {row["id"]: round(row["score"], 4) for row in context["results"]},
               "moves": context["moves"], "changes": dict(context["changes"]), "remaining": context["left"],
               "prior_findings": context["memory"]}
    parts = [{"class": "user_text", "text": context["question"]}, {"class": "lab_aggregate", "data": summary}]
    try:
        data, _ = ai_gateway.complete("Select prediction experiment", parts, schema=schema(context["moves"]),
                                      instructions="Moves you can make are listed in the data. Pick one using practice scores, or finish.",
                                      send=send, wire="chat", timeout=min(60, max(5, context["seconds_left"])))
    except ai_gateway.InvalidAIOutput as error:
        if error.path == ("move",):
            raise ValueError("The selected move is not an experiment on the permitted menu.") from error
        raise
    if not isinstance(data, dict):
        raise ValueError("The agent did not return a JSON object.")
    proposal = {key: str(data.get(key, "")).strip() for key in ("thought", "move", "why")}
    move = proposal["move"]
    if move == "finish":
        proposal.update(action="finish", parent="", change="")
    else:
        parent, _, change = move.partition("+")
        proposal.update(action="run_experiment", parent=parent, change=change)
    return proposal, json.dumps(data)


def check(proposal, known, allowed, tried_configs, make_config, experiments_run):
    """Return (config, reason). config is None when the proposal is rejected or is a valid finish."""
    action = proposal["action"]
    if action == "finish":
        if experiments_run < MIN_EXPERIMENTS_BEFORE_FINISH:
            return None, f"It asked to finish after {experiments_run} experiment(s); at least {MIN_EXPERIMENTS_BEFORE_FINISH} are required."
        return None, None
    if action != "run_experiment":
        return None, f"Unknown action '{action}'."
    if proposal["parent"] not in known:
        return None, f"'{proposal['parent']}' is not an experiment it has seen."
    if proposal["change"] not in allowed:
        return None, f"'{proposal['change']}' is not an allowed change."
    config = make_config(proposal["parent"], proposal["change"])
    if json.dumps(config, sort_keys=True) in tried_configs:
        return None, "That configuration was already tried."
    return config, None


CODE_SCHEMA = {
    "type": "object",
    "properties": {"name": {"type": "string"}, "idea": {"type": "string"}, "code": {"type": "string"}},
    "required": ["name", "idea", "code"],
}


def write_feature(context, send=None):
    from .feature_sandbox import NUMPY_FUNCTIONS

    instructions = ("Propose one new feature for a prediction study. Define make_features(X, columns) using only "
                    "row-independent arithmetic on named columns of X. Return np.column_stack of one to three columns. "
                    "Use no imports, loops or additional functions. Allowed NumPy functions: " +
                    ", ".join(sorted(NUMPY_FUNCTIONS)))
    summary = {"outcome": context["target"], "missing_by_predictor": {
        col["name"]: round(col["missing"], 3) for col in context["stats"]}, "previous_feature_count": len(context["existing"])}
    parts = [{"class": "user_text", "text": context["question"]}, {"class": "lab_aggregate", "data": summary}]
    data, _ = ai_gateway.complete("Suggest prediction feature", parts, schema=CODE_SCHEMA, send=send, wire="chat",
                                  instructions=instructions, timeout=min(90, max(5, context["seconds_left"])))
    return {"name": str(data.get("name", "")).strip()[:40] or "AI feature", "idea": str(data.get("idea", "")).strip()[:240],
            "code": str(data.get("code", "")).strip()}
