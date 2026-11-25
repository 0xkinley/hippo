"""Loopback pilot request policy and per-account workspace controls."""

import hashlib
import json
import os
import re
import shutil
from contextvars import copy_context
import threading
import time
from collections import deque
from contextlib import ExitStack, contextmanager
from http import HTTPStatus
from urllib.parse import unquote, urlsplit
from functools import partial
from uuid import uuid4

from . import egress, lifecycle, storage


_TEAM = re.compile(r"https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.cloudflareaccess\.com")
_HOST = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?(?::[1-9][0-9]{0,4})?")
_EMAIL = re.compile(r"[^\s@\x00-\x1f\x7f]+@[^\s@\x00-\x1f\x7f]+\.[^\s@\x00-\x1f\x7f]+")
_KID = re.compile(r"[a-zA-Z0-9_-]{1,128}")
_ACTIVE_LOCKS = {"know-worker.lock", "design-worker.lock", "worker.lock", "write-worker.lock", "run.lock"}
_DELETION_PATHS = {"/api/privacy/delete-project", "/api/privacy/delete-all"}


class RequestError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _header(headers, name):
    if hasattr(headers, "get_all"):
        values = headers.get_all(name, [])
    else:
        values = [value for key, value in headers.items() if key.casefold() == name.casefold()]
    if len(values) > 1:
        raise RequestError(HTTPStatus.BAD_REQUEST, f"Supply one {name} header.")
    return values[0] if values else None


def _positive(env, name, default, upper):
    try:
        value = int(env.get(name, default))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a positive whole number.") from exc
    if not 0 < value <= upper:
        raise ValueError(f"{name} must be between 1 and {upper}.")
    return value


def _download_keys(url, *, issuer):
    with egress.open(url, purpose="certificates", cert_issuer=issuer, timeout=3) as response:
        raw = response.read(65_537)
    if len(raw) > 65_536:
        raise ValueError("The Access signing key response is too large.")
    return json.loads(raw)


class _Access:
    def __init__(self, issuer, audience, fetch, clock):
        self.issuer = issuer
        self.audience = audience
        self.fetch = fetch
        self.clock = clock
        self.mutex = threading.Lock()
        self.keys = {}
        self.expires = 0
        self.retry_at = 0

    def _key(self, identifier):
        import jwt

        with self.mutex:
            now = self.clock()
            valid = now < self.expires
            if valid and identifier in self.keys:
                return self.keys[identifier]
            if now < self.retry_at:
                return self.keys.get(identifier) if valid else None
            self.retry_at = now + 30
            try:
                body = self.fetch(f"{self.issuer}/cdn-cgi/access/certs")
                keys = {}
                entries = body["keys"]
                if not isinstance(entries, list) or len(entries) > 16:
                    return None
                for value in entries:
                    if value.get("kty") != "RSA" or value.get("alg", "RS256") != "RS256" or value.get("use", "sig") != "sig":
                        continue
                    kid = value.get("kid")
                    if not isinstance(kid, str) or not _KID.fullmatch(kid) or kid in keys:
                        return None
                    key = jwt.PyJWK.from_dict(value, algorithm="RS256").key
                    if 2048 <= key.key_size <= 4096:
                        keys[kid] = key
                if not keys:
                    return None
            except (OSError, ValueError, TypeError, KeyError, AttributeError, jwt.PyJWTError):
                return self.keys.get(identifier) if valid else None
            self.keys = keys
            self.expires = now + 600
            return keys.get(identifier)

    def account(self, headers):
        import jwt

        assertion = _header(headers, "Cf-Access-Jwt-Assertion")
        message = "Sign in through Cloudflare Access to open your workspace."
        if not isinstance(assertion, str) or len(assertion) > 16_384:
            raise RequestError(HTTPStatus.UNAUTHORIZED, message)
        try:
            header = jwt.get_unverified_header(assertion)
            kid = header.get("kid")
            if header.get("alg") != "RS256" or not isinstance(kid, str) or not _KID.fullmatch(kid):
                raise ValueError("Unexpected Access signing key.")
            key = self._key(kid)
            if key is None:
                raise ValueError("Access signing key unavailable.")
            claims = jwt.decode(assertion, key, algorithms=["RS256"], issuer=self.issuer, audience=self.audience,
                                options={"require": ["iss", "aud", "exp", "email"]})
            email = claims["email"]
            if (not isinstance(email, str) or len(email) > 254 or not email.isascii() or not _EMAIL.fullmatch(email)
                    or claims.get("type", "app") != "app"):
                raise ValueError("Access did not identify a signed-in user.")
        except (ValueError, TypeError, jwt.PyJWTError) as error:
            raise RequestError(HTTPStatus.UNAUTHORIZED, message) from error
        return hashlib.sha256(email.lower().encode()).hexdigest()


def _upload(path):
    parts = path.strip("/").split("/")
    return (parts[:3] == ["api", "research", "upload"]
            or (parts[:2] == ["api", "datasets"] and len(parts) == 4)
            or (parts[:2] == ["api", "research-projects"] and parts[3:] in (
                ["analyse", "inspect"], ["analyse", "confirm"])))


def _metered(path, method):
    parts = path.strip("/").split("/")
    if path == "/api/research/planner" and method == "GET":
        return True
    if parts[:3] == ["api", "research", "review-plans"] and len(parts) >= 5:
        return parts[4] == "trials" or (method == "POST" and parts[4] in {"pubmed", "screen", "trial-results"})
    if method != "POST":
        return False
    if path in {"/api/projects", "/api/feedback", "/api/research/plan", "/api/research/suggest",
                "/api/research/fetch", "/api/research-projects/demo"}:
        return True
    if parts[:2] == ["api", "projects"]:
        return parts[3:] in (["zenodo"], ["resume"])
    if parts[:2] != ["api", "research-projects"]:
        return False
    action = parts[3:]
    return action in (["ask", "draft"], ["ask", "rerun"], ["know", "start"],
                      ["design", "propose"], ["gap", "phrase"], ["analyse", "orthology", "refresh"],
                      ["write", "polish"], ["write", "zenodo"]) or action[:2] == ["know", "trial-results"]


_WORKSPACES = {}
_WORKSPACE_MUTEX = threading.Lock()


def _workspace_mutex(store):
    with _WORKSPACE_MUTEX:
        return _WORKSPACES.get(store.root)


@contextmanager
def worker_lease(store):
    path = _workspace_mutex(store)
    if path is None:
        yield
    else:
        with storage.file_lock(path, blocking=True, shared=True):
            yield


def start_worker(store, target, *, name=None):
    """Pass an already-held request lease to a background thread."""
    owner = ExitStack()
    owner.enter_context(worker_lease(store))

    def run():
        with owner:
            target()

    thread = threading.Thread(target=copy_context().run, args=(run,), name=name, daemon=True)
    try:
        thread.start()
    except BaseException:
        owner.close()
        raise
    return thread


class Hosting:
    def __init__(self, base_store, port, *, env=None, fetch_keys=None, now=time.monotonic):
        env = os.environ if env is None else env
        self.base_store = base_store
        self.controls = base_store.root / ".hosting"
        self.local_hosts = {"localhost", "127.0.0.1", f"localhost:{port}", f"127.0.0.1:{port}"}
        self.allowed_hosts = {value.strip().casefold() for value in env.get("EVOLAB_ALLOWED_HOSTS", "").split(",")
                              if value.strip()} or self.local_hosts
        if any(not _HOST.fullmatch(host) or (":" in host and int(host.split(":")[1]) > 65535) for host in self.allowed_hosts):
            raise ValueError("EVOLAB_ALLOWED_HOSTS needs comma-separated hostnames with optional ports.")
        trusted = env.get("EVOLAB_TRUST_CF_ACCESS", "0")
        if trusted not in {"0", "1"}:
            raise ValueError("Set EVOLAB_TRUST_CF_ACCESS to 0 or 1.")
        self.access = None
        if trusted == "1":
            team = env.get("EVOLAB_CF_ACCESS_TEAM_DOMAIN", "").strip().casefold().rstrip("/")
            if team and not team.startswith("https://"):
                team = "https://" + team
            audience = env.get("EVOLAB_CF_ACCESS_AUD", "").strip()
            if not _TEAM.fullmatch(team) or not re.fullmatch(r"[a-fA-F0-9]{64}", audience):
                raise ValueError("Set the Cloudflare Access team domain and the application audience tag.")
            self.access = _Access(team, audience, fetch_keys or partial(_download_keys, issuer=team), now)
        if not self.access and self.allowed_hosts - self.local_hosts:
            raise ValueError("Enable Cloudflare Access validation before allowing non-local hosts.")
        self.upload_limit = _positive(env, "EVOLAB_UPLOAD_MAX_BYTES", 64 * 1024 ** 2, 1024 ** 3)
        self.min_cell = _positive(env, "EVOLAB_MIN_CELL", 5, 25_000)
        if self.min_cell < 2:
            raise ValueError("EVOLAB_MIN_CELL must be at least 2.")
        self.storage_limit = _positive(env, "EVOLAB_STORAGE_MAX_BYTES", 512 * 1024 ** 2, 1024 ** 4)
        self.rate_limit = _positive(env, "EVOLAB_REQUESTS_PER_MINUTE", 20, 600)
        self.clock = now
        self.recent = {}
        self.rate_mutex = threading.Lock()

    def _rate(self, account):
        with self.rate_mutex:
            now = self.clock()
            for owner, history in list(self.recent.items()):
                if history and now - history[-1] >= 60:
                    del self.recent[owner]
            history = self.recent.setdefault(account, deque())
            while history and now - history[0] >= 60:
                history.popleft()
            if len(history) >= self.rate_limit:
                raise RequestError(HTTPStatus.TOO_MANY_REQUESTS, "Too many pilot requests. Wait a minute and try again.")
            history.append(now)

    @contextmanager
    def request(self, method, raw_path, headers):
        host = (_header(headers, "Host") or "").casefold()
        if host not in self.allowed_hosts:
            raise RequestError(HTTPStatus.FORBIDDEN, "Use the configured EvoLab address.")
        account = self.access.account(headers) if self.access else "local"
        workspace = self.base_store.root / "users" / account
        if self.access and workspace.resolve() != workspace:
            raise RequestError(HTTPStatus.FORBIDDEN, "The configured workspace path is unavailable.")
        store = storage.Store(workspace) if self.access else self.base_store
        path = "/" + unquote(urlsplit(raw_path).path).strip("/")
        request = WorkspaceRequest(self, store, host, headers, account)
        if method == "POST":
            request.require_origin()
            if re.fullmatch(r"/api/research-projects/[^/]+/clinical/(preview|confirm|run)", path):
                raise RequestError(HTTPStatus.GONE, "Patient records are now processed in your browser.")
            if _header(headers, "Transfer-Encoding") is not None:
                raise RequestError(HTTPStatus.BAD_REQUEST, "Use a request with a Content-Length header.")
            length = _header(headers, "Content-Length")
            if length is not None:
                if not re.fullmatch(r"[0-9]{1,10}", length):
                    raise RequestError(HTTPStatus.BAD_REQUEST, "Use a valid Content-Length header.")
                if int(length) > self.upload_limit:
                    raise RequestError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "This request exceeds the workspace upload limit.")
            if self.access and _upload(path):
                raise RequestError(HTTPStatus.FORBIDDEN, "Direct uploads are unavailable in the hosted pilot. Use the practice project or a public source.")
        if self.access and _metered(path, method):
            self._rate(account)
        mutex = self.controls / "leases" / f"{account}.lock"
        with _WORKSPACE_MUTEX:
            _WORKSPACES[store.root] = mutex
        if self.access:
            storage.register_quota(store.root, self.storage_limit, self.controls / "quota" / f"{account}.lock")
        deleting = method == "POST" and path in _DELETION_PATHS
        try:
            with ExitStack() as lease:
                lease.enter_context(storage.file_lock(mutex, blocking=not deleting, shared=not deleting))
                if self.access:
                    store.root.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                    store.root.mkdir(mode=0o700, exist_ok=True)
                yield request
        except BlockingIOError as error:
            if deleting:
                raise RequestError(HTTPStatus.CONFLICT, "Wait for active workspace work to finish before deleting data.") from error
            raise


class WorkspaceRequest:
    def __init__(self, policy, store, host, headers, account):
        self.policy = policy
        self.store = store
        self.account = account
        self.host = host
        self.headers = headers

    def require_origin(self):
        origin = _header(self.headers, "Origin")
        expected = ("https://" if self.policy.access else "http://") + self.host
        if (origin is not None or self.policy.access) and origin != expected:
            code = HTTPStatus.FORBIDDEN if self.policy.access else HTTPStatus.BAD_REQUEST
            raise RequestError(code, "Use the same EvoLab page to make this change.")

    @contextmanager
    def reserve_upload(self, path, size):
        if size > self.policy.upload_limit:
            raise RequestError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "This file exceeds the workspace upload limit.")
        with storage.reserve_write(path, size):
            yield

    def privacy(self):
        return {"hosted": bool(self.policy.access), "storage_used": storage.storage_used(self.store.root),
                "storage_limit": self.policy.storage_limit if self.policy.access else None,
                "upload_limit": self.policy.upload_limit, "deletion_available": bool(self.policy.access)}

    def feedback(self, payload):
        comment = lifecycle.text_field(payload.get("comment"), "Feedback", 2_000, 1)
        page = lifecycle.text_field(payload.get("page", ""), "Page", 250)
        stage = lifecycle.text_field(payload.get("stage", ""), "Stage", 40)
        record = {"saved_at": storage.utc_now(), "page": page, "stage": stage, "comment": comment}
        storage.write_json(self.store.root / "feedback" / f"{uuid4().hex}.json", record)
        return {"saved": True}

    def delete_project(self, payload):
        if payload.get("confirm") != "DELETE":
            raise ValueError("Type DELETE to remove this project.")
        identifier = payload.get("id")
        project = lifecycle.load(self.store, identifier)
        folder = lifecycle.project_dir(self.store, identifier)
        with _idle(folder):
            _delete_project_records(self.store.root, project)
            shutil.rmtree(folder)
        return {"deleted": True}

    def delete_all(self, payload):
        if not self.policy.access:
            raise RequestError(HTTPStatus.FORBIDDEN, "Delete account data is available for hosted workspaces.")
        if payload.get("confirm") != "DELETE ALL":
            raise ValueError("Type DELETE ALL to remove this workspace's data.")
        root = self.store.root
        with _idle(root):
            removed = self.policy.controls / f"delete-{uuid4().hex}"
            root.rename(removed)
            shutil.rmtree(removed)
        return {"deleted": True}


@contextmanager
def _idle(root):
    with ExitStack() as owner:
        for path in root.rglob("*.lock"):
            if path.name in _ACTIVE_LOCKS:
                try:
                    owner.enter_context(storage.file_lock(path))
                except BlockingIOError as error:
                    raise RequestError(HTTPStatus.CONFLICT, "Wait for the active project job to finish before deleting data.") from error
        yield


def _delete_project_records(root, project):
    identifier = project["id"]
    for response in (root / "request-jobs").glob("*.json"):
        if storage.read_json(response).get("research_project") == identifier:
            response.unlink()
            response.with_suffix(".lock").unlink(missing_ok=True)
    review_root = root / "review-plans"
    review_ids = {entry["review_id"] for entry in project.get("search_history", [])}
    review_ids.add(project.get("review_id"))
    for review_file in review_root.glob("*.json"):
        record = storage.read_json(review_file)
        if record.get("research_project") == identifier:
            review_ids.add(review_file.stem)
            protocol = record.get("protocol_id")
            if protocol:
                review_ids.add(protocol)
    for review_id in review_ids:
        if not isinstance(review_id, str) or not re.fullmatch(r"[a-f0-9]{64}", review_id):
            continue
        (review_root / f"{review_id}.json").unlink(missing_ok=True)
        folder = review_root / review_id
        if folder.is_dir():
            shutil.rmtree(folder)
    virtual = root / "virtual-mouse"
    forecasts = virtual / "forecasts"
    forecast_ids = set()
    for path in forecasts.glob("*.json"):
        if not path.name.startswith("registered-") and storage.read_json(path).get("project_id") == identifier:
            forecast_ids.add(path.stem)
            path.unlink()
    for path in forecasts.glob("registered-*.json"):
        if storage.read_json(path).get("forecast_id") in forecast_ids:
            path.unlink()
    calibration = virtual / "calibration.json"
    if calibration.is_file():
        rows = storage.read_json(calibration)
        kept = {key: row for key, row in rows.items() if row.get("project_id") != identifier}
        if len(kept) != len(rows):
            storage.write_json(calibration, kept)


def export_feedback(base_root):
    """Read feedback from disk as an operator task without an HTTP export route."""
    files = [*base_root.glob("feedback/*.json"), *base_root.glob("users/*/feedback/*.json")]
    records = [storage.read_json(path) for path in files]
    return sorted(records, key=lambda record: record["saved_at"])
