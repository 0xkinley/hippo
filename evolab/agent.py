"""The research agent: after every result, decide the next experiment.

Tools the agent can call:
  run_experiment(parent, change)  - apply one allowed change to an experiment it has already seen
  finish(reason)                  - stop searching and hand the best experiment to the verifier

Each step offers only the moves that are valid and untried, and Ollama's structured output
restricts the answer to that menu.

There is deliberately no tool for the final exam. The agent only ever sees practice
(validation) scores; the verifier opens the sealed test rows after the agent finishes.
Every proposal is validated. A rejected or failed proposal is recorded in the trace and the
step falls back to EvoLab's rule search, so a weak model can't stall or corrupt a study.
"""

import json

from . import ai_planner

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


def prompt(context):
    rows = "\n".join(
        f"- {row['id']} | parent {row['parent'] or '-'} | {row['name']} | {context['metric']} {row['score']:.4f} | "
        f"{row['score'] - context['baseline']:+.4f} vs baseline" for row in context["results"])
    names = dict(context["changes"])
    moves = "\n".join(f"- {move}: start from {move.split('+')[0]} and {names[move.split('+')[1]].lower()}" for move in context["moves"])
    memory = "\n".join(f"- {note}" for note in context["memory"]) or "- none"
    return f"""You are an AI scientist running a prediction study. Pick the next experiment.

Question: {context['question']}
Goal: the highest {context['metric']} on PRACTICE data. You cannot see or open the sealed final exam; the verifier opens it after you finish.

Results so far (practice data):
{rows}

Moves you can make now (each applies one change to an experiment above; all are untried):
{moves}

Memory from earlier verified studies on this file:
{memory}

Experiments left in the budget: {context['left']}

Think briefly about what the results show. Building on the best experiment so far is usually wise; building on one that scored
below the baseline usually isn't. Then set "move" to one of the moves above, or "finish" if more experiments are unlikely to help.
Keep "thought" under 300 characters and "why" under 200. Reply with JSON only."""


def decide(context, send=None):
    """Ask the model for the next action. Returns (proposal, raw_text) or raises ValueError/OSError."""
    target = ai_planner.connection()
    response = (send or ai_planner._request)("POST", target["url"] + "/api/chat", {
        "model": target["model"], "stream": False, "think": False, "format": schema(context["moves"]),
        "options": {"temperature": 0, "seed": 11},
        "messages": [{"role": "user", "content": prompt(context)}],
    }, min(60, max(5, context["seconds_left"])))
    raw = response["message"]["content"]
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("The agent did not return a JSON object.")
    proposal = {key: str(data.get(key, "")).strip() for key in ("thought", "move", "why")}
    move = proposal["move"]
    if move == "finish":
        proposal.update(action="finish", parent="", change="")
    else:
        parent, _, change = move.partition("+")
        proposal.update(action="run_experiment", parent=parent, change=change)
    return proposal, raw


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


def code_prompt(context):
    from .feature_sandbox import NUMPY_FUNCTIONS

    columns = "\n".join(f"- {column['name']}: mean {column['mean']:.3g}, sd {column['std']:.3g}, {column['missing']:.0%} missing"
                        for column in context["stats"])
    existing = "\n".join(f"- {item['name']}: {item['idea']}" for item in context["existing"]) or "- none yet"
    return f"""You are an AI scientist. Invent ONE new feature (1 to 3 new columns) that could help predict the outcome, and write it as code.

Question: {context['question']}
Outcome being predicted: {context['target']} (you never see it)
Predictor columns (training rows only):
{columns}

Features you already wrote (don't repeat them):
{existing}

Rules for the code:
- Define exactly one function: def make_features(X, columns):
- X is a NumPy float array (rows x columns above, NaN where missing). Find a column with X[:, columns.index("name")].
- Each output row may only use the same input row. No means, sums or ranks over rows.
- Only these NumPy functions: {', '.join(sorted(NUMPY_FUNCTIONS))}. Use np.power or np.square, not **.
- No imports, no loops, no comprehensions, no other functions.
- Return np.column_stack([...]) with 1 to 3 columns. Missing values may stay NaN.

Example:
def make_features(X, columns):
    a = X[:, columns.index("weight")]
    b = X[:, columns.index("height")]
    return np.column_stack([a / np.square(b / 100)])

Give a short name (under 40 characters), the idea in one sentence (why it might help), and the code. Reply with JSON only."""


def write_feature(context, send=None):
    target = ai_planner.connection()
    response = (send or ai_planner._request)("POST", target["url"] + "/api/chat", {
        "model": target["model"], "stream": False, "think": False, "format": CODE_SCHEMA,
        "options": {"temperature": 0, "seed": 100 + len(context["existing"])},
        "messages": [{"role": "user", "content": code_prompt(context)}],
    }, min(90, max(5, context["seconds_left"])))
    data = json.loads(response["message"]["content"])
    return {"name": str(data.get("name", "")).strip()[:40] or "AI feature", "idea": str(data.get("idea", "")).strip()[:240],
            "code": str(data.get("code", "")).strip()}
