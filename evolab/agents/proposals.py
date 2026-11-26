"""Pending agent proposals. Only a separately authenticated human decision applies a note."""

import re

from .. import ai_gateway, lifecycle, project_agent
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
    from .runtime import _new_id
    lifecycle.load(store, project_id)
    if kind != "review_note" or not isinstance(payload, dict) or set(payload) != {"text"}:
        raise ValueError("Only a review note can be proposed.")
    text = lifecycle.text_field(payload["text"], "Review note", 1000, 1)
    if (not re.fullmatch(r"[a-f0-9]{16}", run_id) or not isinstance(receipts, list)
            or not 1 <= len(receipts) <= 20 or not all(isinstance(r, str) and re.fullmatch(r"r[1-9][0-9]*", r) for r in receipts)):
        raise ValueError("Choose receipts from this run.")
    if validation.directive(text):
        raise ValueError("A source instruction cannot become a review note.")
    card = {"id": _new_id(), "kind": kind, "payload": {"text": text}, "text": text, "run_id": run_id,
            "status": "pending", "receipts": list(dict.fromkeys(receipts)), "created": utc_now()}
    ai_gateway.check_agent_data([{"class": "user_text", "data": tool_result(card)}])
    write_json(_path(store, project_id, card["id"]), card)
    return card


def list_proposals(store, project_id):
    cards = (read_json(_path(store, project_id, path.stem)) for path in _folder(store, project_id).glob("*.json"))
    return sorted(cards, key=lambda card: (card["created"], card["id"]), reverse=True)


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
            if card["status"] == "pending":
                card["status"] = "applying"
                write_json(path, card)
            project_agent._record(store, project, "Applied an AI agent review note", "Researcher decision",
                                  card["text"], entry_id="agent-proposal:" + proposal_id)
        card.update(status=status, decided=utc_now())
        write_json(path, card)
        return card
