"""Durable responses for bounded background requests in the dashboard."""

from contextlib import ExitStack, contextmanager
import logging
import re
import secrets
import time

from . import ai_gateway, hosting
from .public_errors import validation_message
from .storage import QuotaExceeded, file_lock, read_json, utc_now, write_json

LOG = logging.getLogger(__name__)
RETENTION_SECONDS = 3600


def _path(store, identifier):
    if not isinstance(identifier, str) or not re.fullmatch(r"[0-9a-f]{24}", identifier):
        raise FileNotFoundError("Background job")
    return store.root / "request-jobs" / (identifier + ".json")


def _prune(folder):
    cutoff = time.time() - RETENTION_SECONDS
    for old in folder.glob("*.json"):
        try:
            if old.stat().st_mtime >= cutoff:
                continue
            lock = old.with_suffix(".lock")
            with file_lock(lock):
                old.unlink(missing_ok=True)
            lock.unlink(missing_ok=True)
        except (BlockingIOError, FileNotFoundError):
            continue


def with_rate_message(task):
    if task and task.get("rate_limit_until"):
        if task["status"] == "running":
            message = task.get("rate_limit_message") or ai_gateway.RATE_MESSAGE
            return {**task, "message": message, "rate_limit_message": message}
        return {k: v for k, v in task.items() if k not in {"rate_limit_until", "rate_limit_message"}}
    return task


def queue_ai_calls(path):
    """The worker owns this status file for the duration of each queued call."""
    @contextmanager
    def waiting(window):
        running = read_json(path)
        write_json(path, {**running, **window.status()})
        try:
            yield
        finally:
            write_json(path, running)

    return ai_gateway.background_rate_wait(waiting)


def start(store, label, work, *, research_project=None, identifier=None):
    identifier = identifier or secrets.token_hex(12)
    path = _path(store, identifier)
    owner = ExitStack()
    task = {"id": identifier, "label": label, "status": "running", "started": utc_now()}
    if research_project:
        task["research_project"] = research_project
    try:
        owner.enter_context(file_lock(path.with_suffix(".lock")))
        if path.exists():
            raise ValueError("This background job already exists.")
        _prune(path.parent)
        write_json(path, task)

        def execute():
            with owner:
                try:
                    with queue_ai_calls(path):
                        result = work()
                    write_json(path, {**task, "status": "done", "finished": utc_now(), "result": result})
                except (ValueError, TypeError, FileNotFoundError, OSError) as error:
                    message = validation_message(error) if isinstance(error, (ValueError, TypeError)) else "The task could not finish. Please retry."
                    write_json(path, {**task, "status": "failed", "finished": utc_now(), "error": message})
                except Exception:
                    LOG.error("Dashboard job failed")
                    write_json(path, {**task, "status": "failed", "finished": utc_now(),
                                      "error": "The task could not finish. Please retry."})

        hosting.start_worker(store, execute, name="request-" + identifier)
    except BaseException:
        owner.close()
        raise
    return task


def status(store, identifier):
    path = _path(store, identifier)
    task = read_json(path)
    if task["status"] == "running":
        try:
            with file_lock(path.with_suffix(".lock")):
                task = read_json(path)
                if task["status"] == "running":
                    task.update(status="failed", finished=utc_now(), error="The server stopped before the task finished. Please retry.")
                    try:
                        write_json(path, task)
                    except QuotaExceeded:
                        pass
        except BlockingIOError:
            pass
    return with_rate_message(task)
