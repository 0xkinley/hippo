"""Researcher checkmarks for the reading plans in a project's evidence matrix."""

import hashlib
import json

from .evidence import CONTEXT
from .storage import file_lock, read_json, write_json


def _read(folder):
    path = folder / "opportunity-plans.json"
    return read_json(path) if path.is_file() else {}


def attach(folder, matrix):
    """Identify a plan by its comparison, steps and sources so edits cannot move checkmarks."""
    saved = _read(folder)
    plans = {}
    for row in matrix["rows"]:
        context = [row.get(field, "") for field in CONTEXT]
        for endpoint, cell in zip(matrix["columns"], row["cells"], strict=True):
            review = cell["review"]
            if review["priority"] not in {"explore", "check", "defer"}:
                continue
            key = [context, row.get("derived", False), endpoint, review.get("_plan_priority", review["priority"]),
                   review["steps"], sorted(review["related_pmids"])]
            plan_id = hashlib.sha256(json.dumps(key, ensure_ascii=False).encode()).hexdigest()
            review.update(plan_id=plan_id, completed=saved.get(plan_id, []))
            plans[plan_id] = review
    return plans


def set_step(folder, plans, payload):
    plan_id, step, checked = (payload.get(key) for key in ("plan_id", "step", "checked"))
    if not isinstance(plan_id, str) or plan_id not in plans:
        raise ValueError("This reading plan has changed. Reload the evidence matrix to see its current steps.")
    if type(step) is not int or not 0 <= step < len(plans[plan_id]["steps"]) or type(checked) is not bool:
        raise ValueError("Select a step from the current reading plan.")
    with file_lock(folder / "opportunity-plans.lock", blocking=True):
        saved = _read(folder)
        steps = set(saved.get(plan_id, []))
        if checked:
            steps.add(step)
        else:
            steps.discard(step)
        completed = sorted(steps)
        if completed:
            saved[plan_id] = completed
        else:
            saved.pop(plan_id, None)
        write_json(folder / "opportunity-plans.json", saved)
    return {"plan_id": plan_id, "completed": completed}
