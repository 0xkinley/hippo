"""Explicit, bounded background requests for Frame brief alternatives."""

from secrets import token_hex
from time import time_ns

from . import lifecycle, request_jobs, study_brief
from .public_errors import PublicValidationError
from .storage import file_lock, read_json, utc_now, write_json


BRIEF_SEND = None  # Injectable recorded provider for offline tests.
ATTEMPTS_PER_DAY = 3
LABEL = "Drafting study brief alternatives"


def _folder(store, project_id):
    return lifecycle.project_dir(store, project_id) / "frame"


def _ledger(folder, day):
    path = folder / "brief-jobs.json"
    saved = read_json(path) if path.is_file() else {}
    counts = saved.get("counts", {}) if saved.get("day") == day else {}
    return path, saved.get("job"), counts


def _task(store, folder, job, *, launching=False):
    if not job:
        return None
    try:
        return request_jobs.status(store, job["id"])
    except FileNotFoundError:
        if not launching:
            try:
                with file_lock(folder / "brief-launch.lock"):
                    pass
            except BlockingIOError:
                return {"status": "running"}
            try:
                return request_jobs.status(store, job["id"])
            except FileNotFoundError:
                pass
        return {"status": "failed", "error": "This request was interrupted. You can use the editable form."}


def view(store, project):
    state = study_brief.state(store, project)
    folder = _folder(store, project["id"])
    _, job, counts = _ledger(folder, utc_now()[:10])
    selection = state["selection"]
    result = {"status": "idle", "remaining": ATTEMPTS_PER_DAY - counts.get(selection, 0)}
    if job:
        step = _task(store, folder, job)
        if job["ref"] == selection or step["status"] == "running":
            result.update(id=job["id"], status=step["status"], started=job["started"])
            if step["status"] == "running":
                result["message"] = step.get("message") or LABEL + "."
            elif step["status"] == "done":
                result["message"] = "Your draft alternatives are ready to review."
            else:
                result["message"] = step.get("error") or "Hippo could not draft briefs. You can use the editable form."
    return {**state, "job": result}


def _execute(store, project, context, user, job):
    from .agents import brief_writer

    launch = {"job": job["id"], "order": time_ns(), "page": "frame", "trigger": "frame_brief",
              "stamp": None, "manual_key": None, "retry_of": None, "analysis_id": None, "required_reviews": [],
              "brief_target_count": job.get("target_count")}
    result = brief_writer.run(store, project, context, user=user, transport=BRIEF_SEND, launch=launch,
                              target_count=job.get("target_count"))
    if result is None:
        raise PublicValidationError("Hippo could not draft briefs. You can continue with the editable form.")
    variants, by = result
    study_brief.publish_suggestions(store, project["id"], variants, by=by,
                                     binding=context["based_on"], revision=job["revision"])
    return {"status": "done"}


def start(store, project_id, user, data):
    if not isinstance(data, dict) or set(data) - {"revision", "target_count"} or type(data.get("revision")) is not int:
        raise PublicValidationError("Open the current study brief before requesting suggestions.")
    target_count = data.get("target_count")
    if "target_count" in data and (type(target_count) is not int or target_count != 3):
        raise PublicValidationError("Request three alternatives, or leave the target unspecified.")
    folder = _folder(store, project_id)
    with file_lock(folder / "brief-launch.lock", blocking=True):
        project = lifecycle.load(store, project_id)
        state = study_brief.state(store, project)
        if data["revision"] != state["revision"]:
            raise PublicValidationError("The study brief changed. Reload Frame before asking for suggestions.")
        context = study_brief.working_context(store, project)
        if not context:
            raise PublicValidationError("Choose a current opportunity before asking for study briefs.")
        if state["active"]:
            raise PublicValidationError("Reopen the locked brief before requesting more options.")
        binding = context["based_on"]
        ref = binding["opportunity_ref"]
        started = utc_now()
        day = started[:10]
        path, previous, counts = _ledger(folder, day)
        if previous and _task(store, folder, previous, launching=True)["status"] == "running":
            if (previous["binding"] != binding or previous["revision"] != data["revision"] or
                    previous.get("target_count") != target_count):
                raise PublicValidationError("A brief request is still running. Wait for it to finish before trying again.")
        else:
            if counts.get(ref, 0) >= ATTEMPTS_PER_DAY:
                raise PublicValidationError("You have used the two daily regenerations for this gap. You can still edit your draft.")
            job = {"id": token_hex(12), "ref": ref, "revision": data["revision"], "binding": binding,
                   "started": started, "target_count": target_count}
            write_json(path, {"day": day, "job": job, "counts": {**counts, ref: counts.get(ref, 0) + 1}})
            request_jobs.start(store, LABEL, lambda: _execute(store, project, context, user, job),
                               research_project=project_id, identifier=job["id"])
    return view(store, lifecycle.load(store, project_id))
