"""Bind pre-lock reviews and researcher decisions to the saved design they describe."""
from .. import ai_gateway, lifecycle, study_types
from ..experiment_design import _hash
from ..storage import file_lock, read_json, write_json, utc_now
from . import runtime


def draft(project):
    clinical = project["study_type"] == study_types.CLINICAL
    return (project.get("clinical_design" if clinical else "experiment_design") or {}).get("draft")


def signature(project, item):
    if not item:
        return None
    if project["study_type"] == study_types.CLINICAL:
        binding = {"brief_fingerprint": item["brief_fingerprint"]} if item.get("brief_fingerprint") else {}
        item = {key: item.get(key) for key in ("protocol", "power", "power_inputs", "collection_fields",
                                                "analysis_plan", "time_to_event")}
        item.update(binding)
    return _hash({"study": project["study_type"], "question": project["question"],
                  "ask": project.get("question_structured"), "review": project.get("review_id"), "design": item})


def candidate_id(project, item):
    if item:
        return "clinical" if project["study_type"] == study_types.CLINICAL else item.get("candidate_id")


def available():
    from . import evo
    return ai_gateway.current_scope() is not None and ai_gateway.agent_readiness(evo.AGENT_SEND)["available"]


def _decisions(folder):
    path = folder / "lock-decisions.json"
    return read_json(path) if path.is_file() else {}


def _history(store, project, key, identity, folder):
    from . import evo
    launches, critics, earlier = [], [], []
    if key and folder.is_dir():
        # Launch writes the run and then schedules its job under this same lock.
        # Recovering in between those writes would interrupt a healthy review.
        with file_lock(folder / "launch.lock", blocking=True):
            for path in folder.glob("*.json"):
                if not runtime.RUN_ID.fullmatch(path.stem):
                    continue
                run = runtime.load_run(store, project["id"], path.stem)
                launch = run.get("launch", {})
                if launch.get("trigger") == "before_lock" and launch.get("design_signature") == key:
                    launches.append(run)
                if run["name"] == "devils_advocate":
                    if run.get("reviewed_design") == key:
                        critics.append(run)
                    elif identity and run.get("reviewed_candidate") == identity:
                        earlier.append(run)
            launches.sort(key=lambda r: r["launch"]["order"], reverse=True)
            if launches:
                launches[0] = evo._recover(store, project["id"], launches[0])
    return launches, critics, earlier


def _high_issues(critics, decisions, *, earlier=False):
    return [{**issue, "run_id": run["id"], "earlier_draft": earlier,
             "decision": decisions.get(run["id"], {}).get(issue["code"])}
            for run in critics if run["status"] == "done"
            for issue in run["output"]["issues"] if issue["severity"] == "high"]


def _review_state(launches, critics):
    latest = launches[0] if launches else None
    if latest and latest["status"] == "running":
        return "reviewing"
    launch_ids = {run["id"] for run in launches}
    if any(run["status"] == "done" and run["parent_run"] in launch_ids for run in critics):
        return "ready"
    if not available():
        return "unavailable"
    if not latest:
        return "unreviewed"
    if "provider is unavailable" in latest["reason"]:
        return "unavailable"
    if latest["status"] == "incomplete":
        limits = ("AI ", "Time limit", "Run budget", "Step limit", "Tool-call limit", "Evo has used",
                  ai_gateway.DAILY_MESSAGE, ai_gateway.MONTHLY_MESSAGE, ai_gateway.TASK_CAP_MESSAGE,
                  ai_gateway.CAP_DISABLED_MESSAGE, ai_gateway.RUN_CAP_MESSAGE)
        if latest["reason"].startswith(limits) or any(
                run["parent_run"] == latest["id"] and
                (run["status"] == "incomplete" or "provider is unavailable" in run["reason"]) for run in critics):
            return "incomplete"
    return "retry"


def status(store, project, *, candidate=None):
    folder = lifecycle.project_dir(store, project["id"]) / "agents"
    saved = draft(project)
    item = saved if candidate is None else candidate
    locked = False
    if item is None:
        clinical = project["study_type"] == study_types.CLINICAL
        versions = (project.get("clinical_design" if clinical else "experiment_design") or {}).get("versions", [])
        if versions:
            locked = True
            item = versions[-1] if clinical else versions[-1]["design"]
    launches, critics, earlier = _history(store, project, signature(project, item), candidate_id(project, item), folder)
    state = _review_state(launches, critics)
    decisions = _decisions(folder)
    issues = _high_issues(critics, decisions)
    # If the current draft could not be reviewed, keep outstanding risks from its
    # earlier drafts visible. A completed fresh review supersedes old findings.
    if state in ("unavailable", "incomplete") and not any(run["status"] == "done" for run in critics):
        issues.extend(issue for issue in _high_issues(earlier, decisions, earlier=True) if not issue["decision"])
    if state != "reviewing" and any(not issue["decision"] for issue in issues):
        state = "needs_decision"
    return {"state": state, "issues": issues, "run_id": launches[0]["id"] if launches else None,
            "has_draft": bool(saved), "locked": locked}


def enforce(store, project, candidate):
    # Called with the same project lock that appends the immutable version.
    saved = draft(project)
    if saved and signature(project, saved) != signature(project, candidate):
        current = status(store, project)
        if current["state"] in ("needs_decision", "reviewing"):
            raise ValueError("Save the changed draft before resolving its pre-lock review.")
    result = status(store, project, candidate=candidate)
    if result["state"] in ("ready", "unavailable", "incomplete"):
        return
    if result["state"] == "needs_decision":
        raise ValueError("Record a decision and reason for each high-severity issue before locking.")
    if result["state"] == "reviewing":
        raise ValueError("The pre-lock review is running. Review its findings before locking.")
    raise ValueError("Save this draft and complete its pre-lock review before locking.")


def acknowledge(store, project_id, payload):
    if not isinstance(payload, dict) or set(payload) != {"run_id", "code", "decision", "reason"}:
        raise ValueError("Select a current issue and record the decision and reason.")
    run_id, code, decision = (payload[key] for key in ("run_id", "code", "decision"))
    if not isinstance(decision, str) or decision not in ("fixed", "dismissed"):
        raise ValueError("Mark the issue fixed or dismissed.")
    reason = lifecycle.text_field(payload["reason"], "Reason for the decision", 600, 1)
    folder = lifecycle.project_dir(store, project_id)
    with file_lock(folder / "project.lock", blocking=True):
        project = lifecycle.load(store, project_id)
        directory = folder / "agents"
        decisions = _decisions(directory)
        if not isinstance(run_id, str) or not isinstance(code, str):
            raise ValueError("Choose an issue from the current review.")
        key = signature(project, draft(project))
        previous = decisions.get(run_id, {}).get(code)
        if previous and key and previous.get("decided_on") == key:
            if (decision, reason) == (previous["decision"], previous["reason"]):
                return status(store, project)
            raise ValueError("This issue already has a recorded decision.")
        if not key or not any(i["run_id"] == run_id and i["code"] == code for i in status(store, project)["issues"]):
            raise ValueError("This issue does not belong to the current saved draft.")
        if previous:
            raise ValueError("This issue already has a recorded decision.")
        decisions.setdefault(run_id, {})[code] = {"decision": decision, "reason": reason, "time": utc_now(), "decided_on": key}
        write_json(directory / "lock-decisions.json", decisions)
        return status(store, project)
