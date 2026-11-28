"""Project-scoped Frame jobs and the records they leave for the researcher."""

from secrets import token_hex
import re
from time import time_ns

from . import frame, journey_changes, lifecycle, request_jobs
from .experiment_design import _hash
from .public_errors import PublicValidationError
from .storage import file_lock, read_json, utc_now, write_json
from .text_fields import text_field


FRAME_SEND = None  # Optional recorded provider transport for offline tests.
_RATINGS = {"strong", "ok", "weak", "unknown"}
_CURRENT = {"current", "researcher"}
_LABELS = {"check": "Checking the shortlisted gaps", "challenge": "Challenging the comparison",
           "suggest": "Selecting comparisons from the evidence map"}


def _folder(store, project_id):
    return lifecycle.project_dir(store, project_id) / "frame"


def _saved(folder, action, ref):
    if not isinstance(ref, str) or not re.fullmatch(r"[a-f0-9]{64}", ref):
        raise PublicValidationError("Choose a saved opportunity from Frame.")
    path = folder / ("checks" if action == "check" else "challenges") / f"{ref}.json"
    record = read_json(path) if path.is_file() else None
    if record:
        _verify_result(record, ref)
    return path, record


def _verify_result(record, ref):
    signed = {key: value for key, value in record.items() if key not in {"fingerprint", "history", "overrides"}}
    if record.get("fingerprint") != _hash(signed) or record.get("opportunity_ref") != ref:
        raise PublicValidationError("A saved gap check failed its fingerprint check.")


def _matching_result(record, ref, inputs_fingerprint):
    if record is None or inputs_fingerprint is None:
        return None
    if record["inputs_fingerprint"] == inputs_fingerprint:
        return record
    for previous in reversed(record.get("history", ())):
        if previous.get("inputs_fingerprint") == inputs_fingerprint:
            _verify_result(previous, ref)
            return previous
    return None


def current_result(store, project, action, ref, inputs_fingerprint):
    """Return the newest signed check or challenge for these exact inputs."""
    _, record = _saved(_folder(store, project["id"]), action, ref)
    return _matching_result(record, ref, inputs_fingerprint)


def _job(store, folder, *, launching=False):
    path = folder / "job.json"
    if not path.is_file():
        return None
    job = read_json(path)
    if job["status"] != "running":
        return job
    try:
        task = request_jobs.status(store, job["id"])
    except FileNotFoundError:
        if not launching:
            try:
                with file_lock(folder / "launch.lock"):
                    pass
            except BlockingIOError:
                return job
        task = {"status": "failed", "error": "This check was interrupted. You can start it again."}
    if task["status"] == "failed":
        # The worker may have finished while this view was reading the request state.
        current = read_json(path)
        if current["id"] != job["id"] or current["status"] != "running":
            return current
        return {**job, "status": "failed", "active_ref": None, "message": task["error"]}
    if task.get("rate_limit_until"):
        return {**job, "message": task["message"], "rate_limit_until": task["rate_limit_until"]}
    return job


def _public_result(item, record):
    data = {key: value for key, value in record.items() if key != "history"}
    data["stale"] = item["status"] not in _CURRENT or data["inputs_fingerprint"] != item.get("inputs_fingerprint")
    return data


def view(store, project, *, state=None):
    if state is None:
        state = frame.state(store, project)
    folder = _folder(store, project["id"])
    results = {"checks": {}, "challenges": {}}
    for item in state["pins"]:
        ref = item["ref"]
        for action, key in (("check", "checks"), ("challenge", "challenges")):
            _, check = _saved(folder, action, ref)
            if check:
                current = _matching_result(check, ref, item.get("inputs_fingerprint"))
                results[key][ref] = _public_result(item, current or check)
    return {**state, **results, "job": _job(store, folder), "guard": journey_changes.guard(project)}


def _store_result(store, project_id, action, ref, fingerprint, report):
    folder = _folder(store, project_id)
    with file_lock(folder.parent / "project.lock", blocking=True):
        project = lifecycle.load(store, project_id)
        try:
            current = frame.context(store, project, ref)
        except ValueError:
            return False
        if current["inputs_fingerprint"] != fingerprint:
            return False
        path, old = _saved(folder, action, ref)
        record = {**report, "opportunity_ref": ref, "inputs_fingerprint": fingerprint,
                  "lens": current["lens"], "created": utc_now()}
        record["fingerprint"] = _hash(record)
        if old:
            record["history"] = [*old.get("history", ()), {key: value for key, value in old.items() if key != "history"}]
        previous = _matching_result(old, ref, fingerprint)
        record["overrides"] = (previous or {}).get("overrides", {})
        write_json(path, record)
        return True


def _selection(store, project, state, action, data):
    if action == "suggest":
        if not state["ready"] or not state["recommendations"]:
            raise PublicValidationError("Finish the evidence search before asking Hippo for shortlist suggestions.")
        if len(state["pins"]) >= 5:
            raise PublicValidationError("Your shortlist is full. Park an idea to make space for suggestions.")
        if state["suggested"]:
            raise PublicValidationError("Hippo already reviewed the options for this evidence map. You can still pin ideas yourself.")
        return []
    refs = [item["ref"] for item in state["pins"] if item["status"] in _CURRENT]
    if action == "challenge":
        if len(refs) < 2 or data.get("ref") not in refs:
            raise PublicValidationError("Choose a current comparison from a shortlist of at least two ideas.")
        refs = [data["ref"]]
    if not refs:
        raise PublicValidationError("Pin a current comparison or add your own idea before checking the gaps.")
    return [(ref, frame.context(store, project, ref)) for ref in refs]


def _launch(job):
    return {"job": job["id"], "order": time_ns(), "trigger": "frame_" + job["action"], "page": "frame",
            "stamp": None, "manual_key": None, "retry_of": None, "analysis_id": None, "required_reviews": []}


def _execute(store, project, state, user, contexts, job):
    from .agents import frame_check, frame_suggest

    path = _folder(store, project["id"]) / "job.json"
    action = job["action"]
    job = dict(job)
    if action == "suggest":
        options = frame_suggest.run(store, project, state, user=user, transport=FRAME_SEND, launch=_launch(job))
        if options is None:
            status, message = "failed", "Hippo could not suggest pins. You can still choose from the evidence map."
        else:
            try:
                frame.apply_suggestions(store, project["id"], options, revision=state["revision"],
                                        evidence_fingerprint=state["evidence_fingerprint"])
                status, message = "done", "Suggestions checked against the saved evidence map."
            except ValueError:
                status, message = "failed", "The shortlist or evidence changed. Ask for new suggestions."
        job.update(status=status, message=message, done=1)
    else:
        skipped = incomplete = 0
        for ref, context in contexts:
            job.update(active_ref=ref)
            write_json(path, job)
            current = lifecycle.load(store, project["id"])
            try:
                active = frame.context(store, current, ref)["inputs_fingerprint"] == context["inputs_fingerprint"]
            except ValueError:
                active = False
            if active:
                result = frame_check.run(store, current, context, action, user=user, transport=FRAME_SEND, launch=_launch(job))
                incomplete += result.get("status") != "done"
                active = _store_result(store, project["id"], action, ref, context["inputs_fingerprint"], result)
            if not active:
                skipped += 1
            job["done"] += 1
            write_json(path, job)
        if skipped:
            job.update(status="failed" if skipped == len(contexts) else "done",
                       message="Some inputs changed during the check. Updated comparisons can be checked again.")
        else:
            message = ("Some comparisons still need verification. Review what Hippo could check." if incomplete else
                       "Review the saved gap checks." if action == "check" else "Review the saved challenge.")
            job.update(status="done", message=message)
    job.update(active_ref=None, finished=utc_now())
    write_json(path, job)
    return {"status": job["status"]}


def start(store, project_id, user, action, data):
    if (action not in _LABELS or not isinstance(data, dict) or set(data) - {"revision", "ref"}
            or type(data.get("revision")) is not int or ("ref" in data) != (action == "challenge")):
        raise PublicValidationError("Open Frame and choose a gap-check action.")
    folder = _folder(store, project_id)
    with file_lock(folder / "launch.lock", blocking=True):
        project = lifecycle.load(store, project_id)
        state = frame.state(store, project)
        if data["revision"] != state["revision"]:
            raise PublicValidationError("The shortlist changed. Reload Frame and try again.")
        job = _job(store, folder, launching=True)
        if job and job["status"] == "running":
            if job["action"] != action or job.get("ref") != data.get("ref") or job["revision"] != state["revision"]:
                raise PublicValidationError("A Frame check is already running. Wait for it to finish before starting another.")
            return view(store, project, state=state)
        contexts = _selection(store, project, state, action, data)
        job = {"id": token_hex(12), "action": action, "status": "running", "revision": state["revision"],
               "ref": data.get("ref"), "active_ref": None, "started": utc_now(), "done": 0,
               "total": len(contexts) or 1, "message": _LABELS[action] + "."}
        write_json(folder / "job.json", job)
        request_jobs.start(store, _LABELS[action], lambda: _execute(store, project, state, user, contexts, job),
                           research_project=project_id, identifier=job["id"])
    return view(store, lifecycle.load(store, project_id))


def override(store, project_id, data):
    if not isinstance(data, dict) or set(data) != {"ref", "fingerprint", "criterion", "rating", "reason"}:
        raise PublicValidationError("Choose a saved gap rating and record your reason.")
    ref, fingerprint, criterion, rating = (data[key] for key in ("ref", "fingerprint", "criterion", "rating"))
    if not all(isinstance(value, str) for value in (ref, fingerprint, criterion, rating)) or rating not in _RATINGS:
        raise PublicValidationError("Choose a recognised rating.")
    reason = text_field(data["reason"], "Reason for your rating", 500, 1)
    folder = _folder(store, project_id)
    with file_lock(folder.parent / "project.lock", blocking=True):
        project = lifecycle.load(store, project_id)
        context = frame.context(store, project, ref)
        path, latest = _saved(folder, "check", ref)
        check = _matching_result(latest, ref, context["inputs_fingerprint"])
        if not check or check["fingerprint"] != fingerprint or criterion not in check["ratings"]:
            raise PublicValidationError("The gap check changed. Review the current rating before adding your judgement.")
        overrides = check.setdefault("overrides", {})
        previous = overrides.get(criterion)
        if not previous or previous["rating"] != rating or previous["reason"] != reason:
            history = [*previous.get("history", ()), {key: value for key, value in previous.items() if key != "history"}] if previous else []
            overrides[criterion] = {"rating": rating, "reason": reason, "by": "Researcher judgement",
                                    "created": utc_now(), "history": history}
            write_json(path, latest)
    return view(store, lifecycle.load(store, project_id))
