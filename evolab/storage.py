"""Atomic on-disk project records and a versioned workflow registry."""

import fcntl
import hashlib
import io
import json
import os
import re
import stat
import threading
import zipfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4


VIRTUAL_MOUSE_STAMP = "SIMULATED – virtual mouse"
_QUOTAS = {}
_QUOTA_LOCK = threading.Lock()
ALLOCATION_RECEIPTS = "allocation-downloads.json"


def _audit_receipt(path, root):
    parts = path.relative_to(root).parts
    return (len(parts) == 3 and parts[0] == "research" and re.fullmatch("[a-f0-9]{12}", parts[1])
            and parts[2] == ALLOCATION_RECEIPTS)


class QuotaExceeded(ValueError):
    pass


def register_quota(root, limit, mutex):
    with _QUOTA_LOCK:
        _QUOTAS[root] = (limit, mutex)


def unregister_quota(root):
    with _QUOTA_LOCK:
        _QUOTAS.pop(root, None)


def storage_used(root):
    total = 0
    for folder, _, filenames in os.walk(root, followlinks=False):
        for name in filenames:
            try:
                path = Path(folder) / name
                if name == ALLOCATION_RECEIPTS and _audit_receipt(path, root):
                    continue
                info = path.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISREG(info.st_mode):
                total += info.st_size
    return total


@contextmanager
def reserve_write(path, size):
    target = path.resolve()
    with _QUOTA_LOCK:
        registration = next(((ancestor, *_QUOTAS[ancestor]) for ancestor in target.parents if ancestor in _QUOTAS), None)
    if registration is None:
        yield
        return
    root, limit, mutex = registration
    with file_lock(mutex, blocking=True):
        old_size = target.stat().st_size if target.is_file() else 0
        # One fixed-size investigator download receipt remains writable at quota.
        # Its project-owned file is outside the user-data allowance.
        if _audit_receipt(target, root):
            if size > old_size + 512:
                raise QuotaExceeded("The investigator download receipt exceeded its size limit.")
        elif size > old_size and storage_used(root) - old_size + size > limit:
            raise QuotaExceeded("Workspace storage is full. Delete unused projects or ask the pilot owner for more space.")
        yield


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_json(path):
    return json.loads(path.read_text())


def write_bytes(path, data):
    with reserve_write(path, len(data)):
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
            staged = Path(temporary.name)
            try:
                temporary.write(data)
                temporary.flush()
                os.fsync(temporary.fileno())
                os.replace(staged, path)
            finally:
                staged.unlink(missing_ok=True)


def write_json(path, data):
    write_bytes(path, (json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode())


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def research_package(project, *, files=None):
    from .export_files import ADAPTER, StudyExport, public_name

    files = files or StudyExport(project)
    manifest = json.loads(files.original("manifest.json"))
    names = [
        "manifest.json", "state.json", *manifest["artifacts"],
        *(f"snapshot/{name}" for name in manifest["provenance"]["files"]),
    ]
    with io.BytesIO() as buffer:
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for name in names:
                if name != ADAPTER:
                    archive.writestr(public_name(name), files.read(name))
        return buffer.getvalue()


@contextmanager
def file_lock(path, blocking=False, *, shared=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as lock:
        mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        fcntl.flock(lock, mode | (0 if blocking else fcntl.LOCK_NB))
        yield lock


DEFAULT_REGISTRY = {
    "active": "ordered-v1",
    "versions": {"ordered-v1": {"policy": "ordered", "project": None}},
    "assessments": {},
    "history": [],
}


class Store:
    def __init__(self, root):
        self.root = Path(root).resolve()

    def project_dir(self, project_id):
        if len(project_id) != 12 or any(c not in "0123456789abcdef" for c in project_id):
            raise ValueError("Invalid project ID.")
        return self.root / "projects" / project_id

    def create(self, title, objective, candidates, seconds, executor, evolve, proposals, use_harness2,
               evoscientist=None, generate_code=False):
        project_id = uuid4().hex[:12]
        state = {
            "id": project_id, "title": title, "objective": objective,
            "created": utc_now(), "status": "queued", "stage": "planning",
            "budget": {"candidates": candidates, "seconds": seconds},
            "executor": executor, "evolve": evolve, "proposals": proposals, "harness2": use_harness2,
            "evoscientist": evoscientist, "generate_code": generate_code,
            "trials": [], "events": [], "verification": None, "workflow": None,
        }
        self.save(state)
        return state

    def save(self, state):
        write_json(self.project_dir(state["id"]) / "state.json", state)

    def load(self, project_id):
        return read_json(self.project_dir(project_id) / "state.json")

    def list(self):
        states = (self.root / "projects").glob("*/state.json")
        return sorted((read_json(path) for path in states), key=lambda state: state["created"], reverse=True)

    def registry(self):
        path = self.root / "workflows.json"
        return read_json(path) if path.exists() else json.loads(json.dumps(DEFAULT_REGISTRY))

    def save_registry(self, registry):
        write_json(self.root / "workflows.json", registry)

    def activate(self, version):
        with file_lock(self.root / "workflows.lock"):
            registry = self.registry()
            if version not in registry["versions"]:
                raise ValueError("Unknown workflow version.")
            if registry["active"] != version:
                registry["history"].append({
                    "at": utc_now(), "from": registry["active"], "to": version, "reason": "manual activation",
                })
                registry["active"] = version
                self.save_registry(registry)
            return registry
