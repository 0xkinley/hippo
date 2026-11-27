"""Pending agent proposals. Only a separately authenticated human decision applies a note."""

import re
from contextlib import nullcontext

from .. import ai_display, ai_gateway, lifecycle, project_agent
from ..storage import file_lock, read_json, utc_now, write_json
from . import validation


def tool_result(card):
    return {k: card[k] for k in ("id", "kind", "status", "text", "receipts")}


def _folder(store, project_id):
    folder = lifecycle.project_dir(store, project_id) / "agents" / "proposals"
    if folder.resolve() != folder:
        raise FileNotFoundError("Agent proposals")
    return folder


def _path(store, project_id, proposal_id):
    if not isinstance(proposal_id, str) or not re.fullmatch(r"[a-f0-9]{16}", proposal_id):
        raise ValueError("Choose a valid project proposal.")
    path = _folder(store, project_id) / (proposal_id + ".json")
    if path.is_symlink() or (path.is_file() and path.stat().st_nlink != 1):
        raise FileNotFoundError("Agent proposal")
    return path


def save_proposal(store, project_id, kind, payload, receipts, *, run_id):
    from .runtime import _new_id, load_run, run_path
    lifecycle.load(store, project_id)
    keys = {"review_note": {"text"}, "ethics_text": {"field", "text"}}
    if kind not in keys or not isinstance(payload, dict) or set(payload) != keys[kind]:
        raise ValueError("Choose a valid proposal kind and its corresponding fields.")
    text = lifecycle.text_field(payload["text"], "Proposed text", 1000, 1)
    if (not re.fullmatch(r"[a-f0-9]{16}", run_id) or not isinstance(receipts, list)
            or not 1 <= len(receipts) <= 20 or not all(isinstance(r, str) and re.fullmatch(r"r[1-9][0-9]*", r) for r in receipts)):
        raise ValueError("Choose receipts from this run.")
    if validation.directive(text):
        raise ValueError("A source instruction cannot become a review note.")
    run = load_run(store, project_id, run_id) if run_path(store, project_id, run_id).is_file() else {}
    is_ethics = kind == "ethics_text"
    if is_ethics != (run.get("name") == "ethics_officer"):
        raise ValueError("The Ethics officer can only propose missing wording from its checklist.")
    card = {"id": _new_id(), "kind": kind, "payload": {**payload, "text": text}, "text": text, "run_id": run_id,
            "status": "pending", "receipts": list(dict.fromkeys(receipts)), "created": utc_now()}
    if is_ethics:
        checked = [r["value"] for r in run["receipts"] if r["tool"] == "ethics_checklist" and r["id"] in receipts]
        if len(checked) != 1 or not any(d["field"] == payload["field"] and text in d["options"] for d in checked[0]["drafts"]):
            raise ValueError("Choose missing wording offered by the cited ethics checklist.")
        card.update(study_revision=checked[0]["revision"], study_state=checked[0]["state"])
    ai_gateway.check_agent_data([{"class": "user_text", "data": tool_result(card)}])
    # A repaired turn can re-request a proposal whose response was interrupted.
    with file_lock(_folder(store, project_id) / "create.lock", blocking=True) if is_ethics else nullcontext():
        if is_ethics:
            for previous in list_proposals(store, project_id):
                if previous["run_id"] == run_id and previous["payload"].get("field") == payload["field"]:
                    return previous
        write_json(_path(store, project_id, card["id"]), card)
    return card


def list_proposals(store, project_id):
    cards = (read_json(_path(store, project_id, path.stem)) for path in _folder(store, project_id).glob("*.json"))
    return sorted(cards, key=lambda card: (card["created"], card["id"]), reverse=True)


def display(store, project_id, card, *, entry=None):
    """Use the originating agent's identity for its proposal and any approved notebook note."""
    from . import runtime
    try:
        run = runtime.load_run(store, project_id, card["run_id"])
    except FileNotFoundError:
        run = {}
    return ai_display.project(card if entry is None else entry, identities=runtime.model_identities(run))


def display_note(store, project_id, entry):
    reference = re.fullmatch(r"agent-proposal:([a-f0-9]{16})", entry.get("id", ""))
    if reference:
        try:
            card = read_json(_path(store, project_id, reference[1]))
        except FileNotFoundError:
            pass
        else:
            return display(store, project_id, card, entry=entry)
    return ai_display.project(entry)


def decide(store, project_id, proposal_id, decision):
    project = lifecycle.load(store, project_id)
    if decision not in ("apply", "dismiss"):
        raise ValueError("Choose a project proposal and a valid decision.")
    path = _path(store, project_id, proposal_id)
    status = {"apply": "applied", "dismiss": "dismissed"}[decision]
    with file_lock(path.with_suffix(".lock"), blocking=True):
        card = read_json(path)
        if card["status"] == status:
            return card
        if card["status"] not in ("pending", "applying") or (card["status"] == "applying" and decision != "apply"):
            raise ValueError("This proposal already has a different decision.")
        if decision == "apply":
            # Record intent before touching the notebook. The stable entry ID makes
            # retry safe if either write fails or the process exits between writes.
            is_ethics = card["kind"] == "ethics_text"
            study_lock = lifecycle.project_dir(store, project_id) / "project.lock"
            with file_lock(study_lock, blocking=True) if is_ethics else nullcontext():
                if card["status"] == "pending":
                    if is_ethics:
                        from .ethics import checklist
                        current = checklist(lifecycle.load(store, project_id), locked=card["study_state"] == "locked")
                        if current["revision"] != card["study_revision"] or current["state"] != card["study_state"]:
                            raise ValueError("The study changed. Review the current ethics checklist before adding a draft.")
                    card["status"] = "applying"
                    write_json(path, card)
                action = "Added an Ethics officer draft to the notebook" if is_ethics else "Applied an AI agent review note"
                note = ("Draft for researcher completion. " if is_ethics else "") + card["text"]
                project_agent._record(store, project, action, "Researcher decision", note, entry_id="agent-proposal:" + proposal_id)
        card.update(status=status, decided=utc_now())
        write_json(path, card)
        return card
