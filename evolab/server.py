"""Loopback dashboard and project API."""

import hashlib
import http.server
import json
import re
import shutil
import threading
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic
from urllib.parse import parse_qs, unquote, urlsplit

from . import __version__, ai_display, ai_gateway, hosting, http_monitoring, lifecycle, request_jobs, study_types
from .clinical_assets import PYODIDE_BASE, runtime_assets
from .evolution import POLICIES
from .public_errors import validation_message
from .research import create_project, run_project
from .storage import QuotaExceeded, file_lock, read_json, research_package, sha256

UI = Path(__file__).parent / "ui"
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; worker-src 'self' blob:; "
    "connect-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
    "font-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
)
_KNOW_PURPOSES = ("Screen published paper", "Extract published evidence")
_DISCOVERY_PURPOSES = ("Plan scientific literature search", "Assess scientific search relevance")
_STUDY_PURPOSES = ("Select prediction experiment", "Suggest prediction feature", "Review prediction study",
                   "hypothesis generation", "experiment code generation")
_AI_ACTIONS = {
    "/api/research-projects/{id}/ask/draft": ("Structure research question",),
    "/api/research-projects/{id}/agents/start": ("Run research agent",),
    "/api/research-projects/{id}/ask/rerun": _KNOW_PURPOSES,
    "/api/research-projects/{id}/know/start": _KNOW_PURPOSES,
    "/api/research-projects/{id}/know/discovery/start": _DISCOVERY_PURPOSES,
    "/api/research-projects/{id}/know/discovery/resume": _DISCOVERY_PURPOSES,
    "/api/research-projects/{id}/know/screening": ("Screen published paper",),
    "/api/research-projects/{id}/know/extraction": ("Extract published evidence",),
    "/api/research-projects/{id}/design/propose": ("Propose study designs",),
    "/api/research-projects/{id}/gap/phrase": ("Phrase evidence gap",),
    "/api/research-projects/{id}/frame/suggest": ("Run research agent",),
    "/api/research-projects/{id}/frame/check": ("Run research agent",),
    "/api/research-projects/{id}/frame/challenge": ("Run research agent",),
    "/api/research-projects/{id}/frame/brief/generate": ("Run research agent",),
    "/api/research-projects/{id}/write/polish": ("Edit manuscript paragraph", "Outline manuscript section"),
    "/api/research/review-plans/{id}/screen": ("Screen published paper", "Summarize published evidence"),
    "/api/research/suggest": ("Find public datasets",),
    "/api/research/mapping": ("Match column names",),
    "/api/research/plan": ("Plan prediction study", "Match column names"),
    "/api/projects": _STUDY_PURPOSES,
    "/api/projects/{id}/resume": _STUDY_PURPOSES,
}
_LITERATURE_SEARCH_ACTIONS = {
    ("POST", "/api/research-projects/{id}/evidence/full-text"),
    ("POST", "/api/research-projects/{id}/ask/rerun"),
    ("POST", "/api/research-projects/{id}/know/start"),
    ("POST", "/api/research-projects/{id}/know/discovery/start"),
    ("POST", "/api/research-projects/{id}/know/discovery/resume"),
    ("POST", "/api/research-projects/{id}/know/extraction"),
    ("POST", "/api/research/review-plans/{id}/pubmed"),
    ("GET", "/api/research/review-plans/{id}/trials"),
}
STATIC = {"/favicon.svg": ("favicon.svg", "image/svg+xml"), "/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/styles.css": ("styles.css", "text/css"), "/multisite.js": ("multisite.js", "text/javascript"),
          "/methods.js": ("methods.js", "text/javascript"), "/review.js": ("review.js", "text/javascript"),
          "/design.js": ("design.js", "text/javascript"),
          "/design-review.js": ("design-review.js", "text/javascript"), "/feasibility.js": ("feasibility.js", "text/javascript"),
          "/clinical-design.js": ("clinical-design.js", "text/javascript"), "/clinical-design.css": ("clinical-design.css", "text/css"),
          "/clinical.js": ("clinical.js", "text/javascript"), "/clinical.css": ("clinical.css", "text/css"),
          "/simulate.js": ("simulate.js", "text/javascript"),
          "/playback.js": ("playback.js", "text/javascript"),
          "/dox-ef.js": ("dox-ef.js", "text/javascript"), "/dox-ef.css": ("dox-ef.css", "text/css"),
          "/playback-figure.js": ("playback-figure.js", "text/javascript"),
          "/power.js": ("power.js", "text/javascript"), "/measurements.js": ("measurements.js", "text/javascript"),
          "/evo.js": ("evo.js", "text/javascript"),
          "/frame.js": ("frame.js", "text/javascript"), "/frame.css": ("frame.css", "text/css"),
          "/brief.js": ("brief.js", "text/javascript"), "/brief.css": ("brief.css", "text/css"),
          "/lab.js": ("lab.js", "text/javascript"), "/lab.css": ("lab.css", "text/css"),
          "/run-kit.js": ("run-kit.js", "text/javascript"), "/run-kit.css": ("run-kit.css", "text/css"),
          "/write.js": ("write.js", "text/javascript"), "/write.css": ("write.css", "text/css"),
          "/demo-tour.js": ("demo-tour.js", "text/javascript"), "/privacy.js": ("privacy.js", "text/javascript"),
          "/lifecycle.js": ("lifecycle.js", "text/javascript"), "/lifecycle.css": ("lifecycle.css", "text/css")}


STATIC.update({
    "/icons.js": ("icons.js", "text/javascript"),
    "/icons/lucide.svg": ("vendor/lucide/lucide.svg", "image/svg+xml"),
    "/icons/LICENSE": ("vendor/lucide/LICENSE", "text/plain"),
    "/icons/manifest.json": ("vendor/lucide/manifest.json", "application/json"),
    "/know-discovery.js": ("know_discovery.js", "text/javascript"),
    "/clinical-worker.js": ("clinical-worker.js", "text/javascript"),
    "/py/evolab_clinical.zip": ("py/evolab_clinical.zip", "application/zip"),
    "/py/manifest.json": ("py/manifest.json", "application/json"),
})
for filename, mime in (
    ("bricolage-grotesque.woff2", "font/woff2"),
    ("figtree.woff2", "font/woff2"),
    ("dm-mono-400.woff2", "font/woff2"),
    ("dm-mono-500.woff2", "font/woff2"),
    ("bricolagegrotesque-OFL.txt", "text/plain"),
    ("figtree-OFL.txt", "text/plain"),
    ("dmmono-OFL.txt", "text/plain"),
    ("manifest.json", "application/json"),
):
    STATIC[f"/fonts/{filename}"] = (f"fonts/{filename}", mime)


class ThreadingHTTPServer(http.server.ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        # The stdlib fallback prints the peer address and arbitrary exception text.
        http_monitoring.write_connection_error()


def serve(store, port, *, hosting_options=None):
    from . import clinical_migration

    with hosting.snapshot_activity(store.root):
        host = hosting.Hosting(store, port, **(hosting_options or {}))
        clinical_migration.migrate(store.root, host.min_cell)
    jobs = {}
    lock = threading.Lock()

    def launch(workspace, project_id, task=None):
        key = workspace.root, project_id
        with lock:
            if key in jobs and jobs[key].is_alive():
                return
            jobs[key] = hosting.start_worker(workspace, task or partial(run_project, workspace, project_id),
                                             name="study-" + project_id)

    class Handler(BaseHTTPRequestHandler):
        def end_headers(self):
            self.send_header("Content-Security-Policy", CONTENT_SECURITY_POLICY)
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
            self.send_header("Cross-Origin-Opener-Policy", "same-origin")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "private, max-age=31536000, immutable" if getattr(self, "immutable", False) else "no-store")
            super().end_headers()

        def send(self, data, content_type, status=200, filename=None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            if getattr(self, "content_encoding", None):
                self.send_header("Content-Encoding", self.content_encoding)
            if filename:
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def send_error(self, code, message=None, explain=None):
            # BaseHTTPRequestHandler normally includes the rejected request line.
            self.close_connection = True
            self.json_response({"error": "This request is unavailable."}, code)

        def json_response(self, data, status=200):
            self.audit_response(ai_display.project(data), status)

        def audit_response(self, data, status=200):
            """Serialize data already approved for this view, e.g. owner usage or Write disclosure."""
            self.send(json.dumps(data, allow_nan=False).encode(), "application/json; charset=utf-8", status)

        def process(self, label, work, *, always=False):
            if always or self.request_context.policy.access or self.headers.get("X-EvoLab-Async") == "1":
                parts = unquote(urlsplit(self.path).path).strip("/").split("/")
                owner = parts[2] if len(parts) > 3 and parts[:2] == ["api", "research-projects"] else None
                job = request_jobs.start(self.store, label, work, research_project=owner)
                self.json_response({"background_job": job}, HTTPStatus.ACCEPTED)
            else:
                self.json_response(work())

        def project_file(self, state, filename):
            project = self.store.project_dir(state["id"])
            if filename == "package.zip":
                self.send(research_package(project), "application/zip", filename=f"hippo-{state['id']}.zip")
                return
            if filename == "publication.zip":
                from .publish import bundle

                if not (project / "publication" / "publication.json").exists():
                    raise FileNotFoundError(filename)
                self.send(bundle(self.store, state["id"]), "application/zip", filename=f"hippo-{state['id']}-publication.zip")
                return
            supported = {
                "report.md", "manifest.json", "verification.json", "workflow.json", "hypotheses.json",
                "code-generation.json", "generated/estimator.py", "icu-protocol.json", "plan.json", "predictions.json", "delong.json",
            }
            supported.update(f"publication/{name}" for name in ("paper.md", "CITATION.cff", "zenodo.json")
                             if (project / "publication" / name).exists())
            supported.update(row["artifact"] for row in state["trials"] if "artifact" in row)
            if filename not in supported:
                raise FileNotFoundError(filename)
            mime = "application/json" if filename.endswith(".json") else "text/plain"
            from .export_files import StudyExport
            self.send(StudyExport(project).read(filename), f"{mime}; charset=utf-8")

        def state_with_job(self, state):
            with lock:
                job = jobs.get((self.store.root, state["id"]))
                active = job is not None and job.is_alive()
            if state.get("kind") == "multisite" and state["status"] == "completed":
                analysis = self.store.project_dir(state["id"]) / "delong.json"
                if analysis.is_file():
                    state = {**state, "delong": read_json(analysis)}
            return {**state, "job_active": active}

        def dispatch(self, method):
            path = unquote(urlsplit(self.path).path)
            parts = path.strip("/").split("/")
            if method == "GET" and path in ("/privacy", "/terms", "/api/data-policy"):
                from . import privacy_pages

                if path == "/api/data-policy":
                    self.json_response({"classes": privacy_pages.flows(), "installation": privacy_pages.installation(host)})
                else:
                    self.send(privacy_pages.page(path, host), "text/html; charset=utf-8")
                return
            if method == "GET" and path.startswith("/" + PYODIDE_BASE + "/"):
                asset = runtime_assets().get(path)
                if not asset:
                    raise FileNotFoundError(path)
                file, mime = asset
                data = file.read_bytes()
                self.immutable = True
                if file.name.endswith(".gz"):
                    self.content_encoding = "gzip"
                    if file.name.endswith(".zip.gz"):
                        mime = "application/zip"
                self.send(data, mime)
                return
            if method == "GET" and path in STATIC:
                filename, mime = STATIC[path]
                content_type = f"{mime}; charset=utf-8" if mime.startswith("text/") else mime
                body = (UI / filename).read_bytes()
                if path == "/":
                    if self.request_context.policy.access:
                        body = body.replace(b"<!-- hosted-sign-out -->", b'<a href="/cdn-cgi/access/logout">Sign out</a>')
                    else:
                        body = body.replace(b'data-direct-uploads="blocked"', b'data-direct-uploads="allowed"', 1)
                self.send(body, content_type)
                return
            if method == "GET" and len(parts) == 3 and parts[:2] == ["api", "jobs"]:
                self.json_response(request_jobs.status(self.store, parts[2]))
                return
            if method == "GET" and path == "/api/privacy":
                self.json_response({**self.request_context.privacy(), "ai_usage_available": self.is_owner()})
                return
            if method == "POST" and path == "/api/privacy/export":
                with self.request_context.export(self.read_payload()) as archive:
                    size = archive.seek(0, 2)
                    archive.seek(0)
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header("Content-Length", str(size))
                    self.send_header("Content-Disposition", 'attachment; filename="hippo-account.zip"')
                    self.end_headers()
                    shutil.copyfileobj(archive, self.wfile, 1024 * 1024)
                return
            if method == "GET" and path == "/api/owner/ai-usage":
                if not self.is_owner():
                    raise hosting.RequestError(HTTPStatus.FORBIDDEN, "This view is available to the workspace owner.")
                from . import owner_metering
                self.audit_response(owner_metering.report(host.base_store.root, self.request_context.account))
                return
            if method == "POST" and path in {"/api/feedback", "/api/privacy/delete-project", "/api/privacy/delete-all",
                                             "/api/privacy/lab-consent"}:
                operations = {"/api/feedback": self.request_context.feedback,
                              "/api/privacy/lab-consent": self.request_context.accept_lab_consent,
                              "/api/privacy/delete-project": self.request_context.delete_project,
                              "/api/privacy/delete-all": self.request_context.delete_all}
                self.json_response(operations[path](self.read_payload()))
                return
            if parts[:2] == ["api", "research-projects"]:
                self.research_project(method, parts[2:])
                return
            if path == "/api/projects":
                if method == "GET":
                    self.json_response([self.state_with_job(state) for state in self.store.list()])
                else:
                    payload = self.read_payload()
                    parent = payload.get("research_project")
                    if parent:
                        lifecycle.load(self.store, parent)
                    state, task = self.create_study(payload)
                    if parent:
                        plan = state.get("plan") or {}
                        pieces = [("study", state["id"])]
                        pieces.extend(("dataset", row["dataset"]) for row in (plan.get("basket") or {}).get("sources", []))
                        if plan.get("dataset"):
                            pieces.append(("dataset", plan["dataset"]))
                        lifecycle.add_pieces(self.store, parent, pieces)
                    launch(self.store, state["id"], task)
                    self.json_response(self.state_with_job(state), HTTPStatus.ACCEPTED)
                return
            if path in ("/api/scientist", "/api/memory") and method == "GET":
                from . import memory

                self.json_response(memory.scientist(self.store) if path == "/api/scientist" else memory.findings(self.store))
                return
            if len(parts) == 4 and parts[:3] == ["api", "research", "upload"] and method == "POST":
                from . import tabular

                self.require_origin()
                length = int(self.headers.get("Content-Length", "0"))
                if not 1 <= length <= tabular.MAX_BYTES:
                    raise ValueError("Upload a CSV between 1 byte and 64 MiB.")
                self.json_response(tabular.upload(self.store, parts[3], self.rfile.read(length)))
                return
            if path == "/api/research/suggest" and method == "POST":
                from . import datasources

                payload = self.read_payload()
                self.process("Finding datasets", partial(datasources.suggest, payload.get("question", ""),
                                                        payload.get("use_ai", True) is True))
                return
            if path == "/api/research/source-fit" and method == "POST":
                from .source_fit import assess

                data = self.read_payload()
                self.json_response(assess(self.store, data.get("datasets"), str(data.get("question", "")), data.get("target")))
                return
            if len(parts) == 4 and parts[:3] == ["api", "research", "sources"] and method == "GET":
                from .tabular import profile

                self.json_response(profile(self.store, parts[3]))
                return
            if path == "/api/research/fetch" and method == "POST":
                from . import datasources

                self.process("Downloading a public dataset", partial(datasources.fetch, self.store, self.read_payload().get("openml_id")))
                return
            if path == "/api/research/sources" and method == "GET":
                from . import tabular

                sources = []
                for file in sorted(tabular.data_dir(self.store).glob("*.json")):
                    metadata = read_json(file)
                    sources.append({"dataset": file.stem, "name": (metadata.get("source") or {}).get("name") or metadata["filename"]})
                self.json_response(sources)
                return
            if path == "/api/research/multisite" and method == "POST":
                from . import multisite

                self.json_response(multisite.protocol(self.store, self.read_payload()))
                return
            if path == "/api/research/planner" and method == "GET":
                from . import ai_planner

                self.json_response(ai_planner.status())
                return
            if path == "/api/research/mapping" and method == "POST":
                from . import harmonize

                self.json_response(harmonize.inspect(self.store, self.read_payload()))
                return
            if path == "/api/research/plan" and method == "POST":
                from . import tabular

                self.process("Preparing the analysis plan", partial(tabular.draft_plan, self.store, self.read_payload()))
                return
            if parts[:3] == ["api", "research", "review-plans"]:
                from . import review_plan

                if len(parts) == 3 and method == "GET":
                    chosen = {}
                    for p in sorted((self.store.root / "review-plans").glob("*.json")):
                        plan = read_json(p)
                        if plan.get("research_project"):
                            continue
                        folder = self.store.root / "review-plans" / plan.get("protocol_id", p.stem)
                        rank = ((folder / "pubmed.json").is_file(), p.stat().st_mtime)
                        key = plan["question"].strip().casefold()
                        if key not in chosen or rank > chosen[key][0]:
                            chosen[key] = (rank, {"id": p.stem, "question": plan["question"][:1].upper() + plan["question"][1:]})
                    self.json_response([item for _, item in chosen.values()])
                    return
                if len(parts) == 5 and parts[4] == "pubmed" and method in ("GET", "POST"):
                    from . import pubmed_review

                    if method == "POST":
                        self.read_payload()
                        self.require_standalone_review(parts[3])
                        self.process("Searching PubMed", partial(pubmed_review.run, self.store, parts[3]))
                    else:
                        self.json_response(pubmed_review.view(self.store, parts[3]))
                    return
                if len(parts) == 6 and parts[4] == "manual-screen" and method == "POST":
                    from . import pubmed_review, screening

                    self.require_standalone_review(parts[3])
                    payload = self.read_payload()
                    screening.manual_decision(self.store, parts[3], parts[5], digest=payload.get("digest"),
                                              status=payload.get("status"), previous_status=payload.get("previous_status"))
                    self.json_response(pubmed_review.view(self.store, parts[3]))
                    return
                if len(parts) == 5 and parts[4] == "screen" and method == "POST":
                    from . import pubmed_review, screening

                    self.read_payload()
                    self.require_standalone_review(parts[3])

                    def screen():
                        screening.run(self.store, parts[3])
                        return pubmed_review.view(self.store, parts[3])

                    self.process("Screening papers", screen)
                    return
                if len(parts) == 5 and parts[4] == "trials" and method == "GET":
                    from . import trial_results

                    self.json_response(trial_results.find_trials(self.store, parts[3]))
                    return
                if len(parts) == 6 and parts[4] == "trial-results" and method == "POST":
                    from . import trial_results

                    self.read_payload()
                    self.process("Reading posted trial results", partial(trial_results.import_for_review, self.store, parts[3], parts[5]))
                    return
                if len(parts) == 3 and method == "POST":
                    payload = self.read_payload()
                    parent = payload.get("research_project")
                    if parent:
                        lifecycle.load(self.store, parent)
                    plan = review_plan.draft(self.store, payload, research_project=parent)
                    if parent:
                        pieces = [("review", plan["id"])]
                        pieces.extend(("dataset", pid) for pid in payload.get("datasets", []))
                        lifecycle.add_pieces(self.store, parent, pieces)
                    self.json_response(plan)
                    return
                if len(parts) == 4 and method == "GET":
                    self.json_response(review_plan.load(self.store, parts[3]))
                    return
            if path == "/api/datasets" and method == "GET":
                from .datasets import status

                self.json_response(status(self.store.root))
                return
            if len(parts) == 4 and parts[:2] == ["api", "datasets"] and method == "POST":
                self.attach_file(parts[2], parts[3])
                return
            if path == "/api/workflows":
                if method == "POST":
                    registry = self.store.activate(self.read_payload().get("version", ""))
                else:
                    registry = self.store.registry()
                self.json_response({
                    **{key: registry[key] for key in ("active", "versions", "history")}, "policies": POLICIES,
                })
                return
            if parts[:2] == ["api", "projects"] and len(parts) >= 3:
                state = self.store.load(parts[2])
                if len(parts) == 3 and method == "GET":
                    self.json_response(self.state_with_job(state))
                    return
                if parts[3:] == ["delong"] and method == "POST":
                    from .delong import run_saved

                    self.read_payload()
                    self.json_response(run_saved(self.store, state))
                    return
                if parts[3:] == ["resume"] and method == "POST":
                    self.read_payload()
                    if state.get("kind") in ("icu", "icu-memory", "research", "multisite"):
                        raise ValueError("Start a new study to create a fresh run.")
                    launch(self.store, state["id"])
                    self.json_response(self.state_with_job(state), HTTPStatus.ACCEPTED)
                    return
                if parts[3:] == ["memory"] and method == "GET":
                    from . import memory

                    self.json_response(memory.recall(self.store, state))
                    return
                if parts[3:] == ["publication"]:
                    self.publication(state, method)
                    return
                if parts[3:] == ["zenodo"] and method == "POST":
                    from . import publish

                    if self.request_context.policy.access:
                        raise ValueError("Direct Zenodo draft creation is closed in this pilot. Download the publication package for review.")
                    self.process("Preparing the Zenodo draft", partial(publish.zenodo_draft, self.store,
                                                                      state["id"], self.read_payload()))
                    return
                if len(parts) >= 5 and parts[3] == "artifacts" and method == "GET":
                    self.project_file(state, "/".join(parts[4:]))
                    return
            raise FileNotFoundError(path)

        def require_standalone_review(self, review_id):
            from . import review_plan

            plan = review_plan.load(self.store, review_id)
            if review_plan.managed_by_know(self.store, plan):
                raise ValueError("Open this research project's Know stage to run or resume its saved search.")

        def research_project(self, method, parts):
            if len(parts) > 1 and parts[1] == "agents":
                from .agents import evo

                project = lifecycle.load(self.store, parts[0])
                action = parts[2:]
                account = self.request_context.account
                status = HTTPStatus.OK
                if method == "GET" and not action:
                    result = evo.feed(self.store, project)
                elif method == "POST":
                    payload = self.read_payload(max_bytes=8192, strict=True)
                    if action == ["start"]:
                        result = evo.start(self.store, project, account, payload)
                        status = HTTPStatus.ACCEPTED
                    elif not payload and len(action) == 2 and action[1] == "stop":
                        run = evo.runtime.stop_run(self.store, project["id"], action[0])
                        result = {"id": run["id"], "status": run["status"]}
                    elif not payload and len(action) == 2 and action[1] == "retry":
                        result = evo.retry(self.store, project, account, action[0])
                        status = HTTPStatus.ACCEPTED
                    elif not payload and len(action) == 2 and action[1] == "screen-search":
                        from .agents import search_strategy
                        result = search_strategy.apply(self.store, project["id"], action[0])
                    elif not payload and len(action) == 3 and action[0] == "proposals" and action[2] in ("apply", "dismiss"):
                        card = evo.proposals.decide(self.store, project["id"], action[1], action[2])
                        result = evo.proposals.display(self.store, project["id"], card)
                    else:
                        raise FileNotFoundError("Agent action")
                else:
                    raise FileNotFoundError("Agent action")
                self.json_response(result, status)
                return
            if len(parts) > 1 and parts[1] == "analyse":
                self.lab_project(method, parts[0], parts[2:])
                return
            if len(parts) > 1 and parts[1] == "clinical":
                self.clinical_project(method, parts[0], parts[2:])
                return
            if len(parts) > 1 and parts[1] == "write":
                self.write_project(method, parts[0], parts[2:])
                return
            if len(parts) > 1 and parts[1] == "frame":
                self.frame_project(method, parts[0], parts[2:])
                return
            payload = self.read_payload() if method == "POST" else {}
            if not parts:
                if method == "POST":
                    project = lifecycle.create(self.store, payload.get("question"), payload.get("study_type", study_types.DEFAULT))
                    self.json_response(lifecycle.present(self.store, project), HTTPStatus.CREATED)
                else:
                    self.json_response([lifecycle.present(self.store, project) for project in lifecycle.projects(self.store)])
                return
            if parts == ["study-types"] and method == "GET":
                self.json_response(study_types.onboarding())
                return
            if parts == ["demo"] and method == "POST":
                from . import demo_tour

                self.process("Preparing a synthetic practice project", partial(demo_tour.create, self.store))
                return
            identifier, *action = parts
            project = lifecycle.load(self.store, identifier)
            folder = lifecycle.project_dir(self.store, identifier)
            if not action and method == "GET":
                result = lifecycle.present(self.store, project)
            elif action == ["journey"] and method == "POST":
                from . import journey_changes

                result = lifecycle.present(self.store, journey_changes.apply(self.store, identifier, payload))
            elif action[:2] == ["journey", "preview"] and len(action) == 3 and method == "GET":
                from . import journey_paper

                result = journey_paper.preview(self.store, project, action[2])
            elif action[:3] == ["journey", "history", "know"] and len(action) == 4 and method == "GET":
                from . import journey_history

                result = journey_history.evidence_map(self.store, project, action[3])
            elif action == ["ai-log"] and method == "GET":
                result = ai_gateway.project_activity(self.store.root, identifier)
            elif action[:1] == ["evo"] and len(action) <= 2 and method == "GET":
                from . import project_agent

                page = action[1] if len(action) == 2 else "project"
                result = {"next": project_agent.suggest(self.store, project, page), "notebook": project_agent.notebook(self.store, project)}
            elif action == ["evo", "approve"] and method == "POST":
                from . import project_agent

                result = project_agent.approve(self.store, project, payload)
            elif action[:1] == ["run-kit"]:
                from . import run_kit

                if method == "GET" and len(action) == 1:
                    result = run_kit.state(self.store, project)
                elif len(action) == 4 and action[1] == "download" and (
                        method == "GET" or method == "POST" and action[3] in run_kit.UNBLINDING_FILES):
                    confirmed = method == "POST" and set(payload) == {"confirm"} and payload["confirm"] is True
                    raw, mime = run_kit.download(self.store, project, action[2], action[3], confirmed=confirmed)
                    self.send(raw, mime, filename=action[3])
                    return
                elif method == "POST" and len(action) == 2:
                    operations = {"start": run_kit.start, "stop": run_kit.stop,
                                  "retry": run_kit.retry, "approve": run_kit.approve}
                    operation = operations.get(action[1])
                    if operation is None:
                        raise FileNotFoundError(self.path)
                    result = operation(self.store, project, payload)
                    if action[1] in {"start", "retry"}:
                        self.json_response(result, HTTPStatus.ACCEPTED)
                        return
                else:
                    raise FileNotFoundError(self.path)
            elif len(action) == 2 and action[0] == "stage" and method == "POST":
                project = lifecycle.update_stage(self.store, identifier, action[1], payload, manual=True)
                result = lifecycle.present(self.store, project)
            elif action == ["ask", "draft"] and method == "POST":
                self.process("Drafting the research question", partial(
                    lifecycle.propose, self.store, identifier, refresh=payload.get("refresh", False)))
                return
            elif action == ["ask", "query"] and method == "POST":
                result = {"query": lifecycle.build_query(payload.get("fields"), project)}
            elif action == ["ask", "confirm"] and method == "POST":
                result = lifecycle.present(self.store, lifecycle.confirm(self.store, identifier, payload))
            elif action == ["ask", "rerun"] and method == "POST":
                from . import know_job, know_operations

                if know_operations.pilot_enabled() or know_operations.started(lifecycle.evidence_dir(self.store, project)):
                    result = lifecycle.present(self.store, know_operations.prepare_version(self.store, identifier, payload))
                else:
                    self.json_response(know_job.start(self.store, identifier, rerun=payload), HTTPStatus.ACCEPTED)
                    return
            elif action == ["pieces"] and method == "POST":
                project = lifecycle.add_piece(self.store, identifier, payload.get("kind"), payload.get("id"))
                result = lifecycle.present(self.store, project)
            elif len(action) == 2 and action[0] == "screening" and method == "POST":
                from . import know_job

                result = know_job.set_inclusion(self.store, identifier, action[1], digest=payload.get("digest"),
                                                include=payload.get("include"), note=payload.get("note", ""),
                                                manual_status=payload.get("status"), previous_status=payload.get("previous_status"),
                                                expected_review=payload.get("review_id"))
            elif len(action) >= 2 and action[0] == "know" and action[1] in ("discovery", "screening", "extraction"):
                from . import know_operations

                if not know_operations.enabled(self.store, project):
                    raise FileNotFoundError(self.path)
                kind = action[1]
                if len(action) == 2 and method == "GET":
                    if kind == "discovery":
                        query = parse_qs(urlsplit(self.path).query, max_num_fields=3)
                        result = know_operations.discovery_page(
                            self.store, project, page=int(query.get("page", ["1"])[0]),
                            page_size=int(query.get("page_size", ["10"])[0]),
                            view=query.get("view", [None])[0])
                    else:
                        result = know_operations.review_status(self.store, project, kind)
                elif (method == "POST" and
                      (len(action) == 2 and kind != "discovery" or
                       kind == "discovery" and action[2:] in (["start"], ["resume"]))):
                    resume = action[2:] == ["resume"] or payload.get("resume", False)
                    if type(resume) is not bool:
                        raise ValueError("Choose whether to resume the saved operation.")
                    self.json_response(know_operations.start(self.store, identifier, kind, payload, resume=resume),
                                       HTTPStatus.ACCEPTED)
                    return
                elif method == "POST" and action[2:] == ["stop"]:
                    if "search_id" in payload and payload["search_id"] != project["review_id"]:
                        raise ValueError("The search changed. Reopen Know to pause the current version.")
                    result = know_operations.stop(self.store, project, kind)
                else:
                    raise FileNotFoundError(self.path)
            elif action in (["know"], ["know", "start"], ["know", "stop"], ["resources"]):
                from . import know_job

                if action == ["know"] and method == "GET":
                    result = know_job.status(self.store, identifier)
                elif action == ["resources"] and method == "GET":
                    result = know_job.resources(self.store, identifier)
                elif action == ["know", "start"] and method == "POST":
                    self.json_response(know_job.start(self.store, identifier), HTTPStatus.ACCEPTED)
                    return
                elif action == ["know", "stop"] and method == "POST":
                    result = know_job.stop(self.store, identifier)
                else:
                    raise FileNotFoundError(self.path)
            elif action == ["feasibility"] and method in ("GET", "POST"):
                from . import feasibility
                result = (feasibility.load_sheet(self.store, project) if method == "GET" else
                          feasibility.save_sheet(self.store, project, payload))
            elif action == ["design", "lock-review"] and method in ("GET", "POST"):
                from .agents import design_gate
                result = (design_gate.status(self.store, project) if method == "GET" else
                          design_gate.acknowledge(self.store, identifier, payload))
            elif action[:1] == ["design"] and project["study_type"] == study_types.CLINICAL:
                from . import clinical_design, clinical_power

                if method == "GET" and action == ["design"]:
                    result = clinical_design.state(self.store, project)
                elif method == "POST" and action in (["design", "save"], ["design", "lock"]):
                    result = clinical_design.save(self.store, identifier, payload, locking=action[-1] == "lock")
                elif method == "POST" and action == ["design", "power"]:
                    result = clinical_power.estimate(payload, clinical_power.sources(self.store, project))
                else:
                    raise FileNotFoundError(self.path)
            elif action and action[0] in {"design", "simulate"}:
                from . import design_workflow as workflow, experiment_design, virtual_mouse

                config = study_types.for_project(project)
                if action[0] == "design" and not config["design_available"]:
                    raise ValueError("Design is coming soon for this study type.")
                if action[0] == "simulate" and not config["simulate"]:
                    raise ValueError("Virtual mouse simulation is available for lab experiments.")
                if method == "GET" and action == ["design"]:
                    result = workflow.design_state(self.store, project)
                elif method == "GET" and action == ["design", "job"]:
                    result = workflow.proposal_status(folder)
                elif method == "POST" and action == ["design", "propose"]:
                    self.json_response(workflow.start_proposal(self.store, project, payload), HTTPStatus.ACCEPTED)
                    return
                elif method == "POST" and action in (["design", "save"], ["design", "lock"]):
                    result = workflow.save_design(self.store, project, payload, action[-1] == "lock")
                elif method == "POST" and action == ["design", "power"]:
                    result = workflow.design_power(self.store, project, payload)
                elif method == "GET" and action == ["simulate"]:
                    result = workflow.simulation_state(self.store, project)
                elif action == ["simulate", "dose-response"] and method in ("GET", "POST"):
                    from . import dox_ef_model

                    versions = experiment_design.state(self.store, identifier)["versions"]
                    if not versions or workflow.simulation_benchmark(versions[-1]) is None:
                        raise ValueError("Open a locked study that matches the scope of this published benchmark.")
                    summary = dox_ef_model.report()
                    if method == "POST":
                        result = dox_ef_model.trajectory(summary, payload.get("schedule"), payload.get("total"))
                    else:
                        result = {**summary, "scenario": dox_ef_model.trajectory(
                            summary, 0, summary["schedules"][0]["original_dose"])}
                elif method == "POST" and action == ["simulate", "measurement"]:
                    _, rows = workflow.current_evidence(self.store, project)
                    result = virtual_mouse.save_measurement(folder, rows, payload)
                elif method == "POST" and action == ["simulate", "run"]:
                    result = workflow.simulate(self.store, project, payload)
                elif method == "POST" and action == ["simulate", "what-if"]:
                    from . import project_agent

                    via = payload.get("via", "simulator")
                    if via not in ("simulator", "evo"):
                        raise ValueError("Choose a valid virtual mouse tool.")
                    run = project_agent.what_if if via == "evo" else workflow.preview_simulation
                    result = run(self.store, project, payload)
                elif method == "GET" and len(action) == 3 and action[:2] == ["simulate", "cohort"]:
                    self.send(workflow.dataset(folder, action[2]), "text/csv; charset=utf-8",
                              filename=f"SIMULATED-virtual-mouse-{action[2]}.csv")
                    return
                else:
                    raise FileNotFoundError(self.path)
            elif action == ["evidence", "full-text"] and method == "POST":
                from . import evidence

                self.process("Extracting sample sizes from the full text", partial(evidence.full_text_sample_size, self.store, project, payload))
                return
            elif action == ["gap", "full-text"] and method == "POST":
                from . import evidence, full_text_evidence, journey_history, know_job

                with file_lock(folder / "project.lock", blocking=True):
                    current = lifecycle.load(self.store, identifier)
                    if not current.get("review_id") or payload.get("review_id") != current["review_id"]:
                        raise ValueError("This search is no longer active. Reopen Know to record a full-text citation.")
                    know_folder = lifecycle.evidence_dir(self.store, current)
                    included = {row["pmid"]: row["digest"] for row in know_job.included_sources(self.store, current)}
                    rows = evidence.current_rows(know_folder, included)
                    report = evidence.gap_map(rows, included_pmids=included)
                    journey_history.archive(self.store, current)
                    result = full_text_evidence.save(know_folder, report, rows, payload)
            elif action in (["evidence"], ["findings"], ["gap"], ["gap", "phrase"], ["gap", "plan"]) or (len(action) == 2 and action[0] == "evidence"):
                from . import evidence, full_text_evidence, know_job, opportunity_plan, screening

                know_folder = lifecycle.evidence_dir(self.store, project)
                accepted = know_job.included_sources(self.store, project)
                included = {row["pmid"]: row["digest"] for row in accepted}
                exceptions = {row["pmid"]: {"by": row["by"], "reason": row["reason"],
                                             "original_status": row["original_decision"]["status"]}
                              for row in accepted if row.get("producer") == screening.RESEARCHER_PRODUCER}
                wording = method == "POST" and action == ["gap", "phrase"]
                checking = method == "POST" and action == ["gap", "plan"]
                if (method == "GET" and len(action) == 1) or wording or checking:
                    rows = evidence.current_rows(know_folder, included)
                    if action[0] == "gap":
                        sources = know_job.resources(self.store, identifier, project=project)
                        result = evidence.gap_map(rows, trials=sources["trials"], geo=sources["geo"], included_pmids=included)
                        full_text_evidence.apply(result, know_folder, rows)
                        if exceptions:
                            count = len(exceptions)
                            label = "paper was" if count == 1 else "papers were"
                            result["reviewer"].append({"code": "screening-exceptions", "severity": "note",
                                "message": f"{count} {label} included by researcher decision. See the screening decisions "
                                           f"for the original assessment of PMID {', '.join(sorted(exceptions))}."})
                        if wording:
                            from . import gap_wording

                            gap = payload.get("gap")
                            if gap not in result["untested"]:
                                raise ValueError("Choose an empty comparison from the current evidence map.")
                            self.process("Describing the evidence gap", partial(gap_wording.cached_phrase, know_folder, gap))
                            return
                        else:
                            plans = opportunity_plan.attach(know_folder, result["matrix"])
                            if checking:
                                with file_lock(folder / "project.lock", blocking=True):
                                    if (lifecycle.load(self.store, identifier).get("review_id") != project["review_id"] or
                                            payload.get("review_id", project["review_id"]) != project["review_id"]):
                                        raise ValueError("This search is no longer active. Reopen Know to review the current evidence.")
                                    if know_job.status(self.store, identifier)["status"] != "done":
                                        raise ValueError("Finish the evidence search to save a reading plan.")
                                    result = opportunity_plan.set_step(know_folder, plans, payload)
                    elif action == ["findings"]:
                        from . import known_findings
                        from .agents import appraisal, extraction

                        result = known_findings.summary(folder, rows, project, len(included))
                        if accepted:
                            quality = appraisal.summary(self.store, project, accepted)
                            measurements = extraction.review(self.store, project)
                            if quality.get("attempted") or quality["assessed"]:
                                result["appraisal"] = quality
                            if measurements["cards"] or measurements["verified"]:
                                result["measurement_review"] = measurements
                    else:
                        result = [{**row, "screening_exception": exceptions[row["pmid"]]}
                                  if row["pmid"] in exceptions else row for row in rows]
                elif method == "POST" and len(action) == 2 and action[1] in included:
                    if payload.get("digest", included[action[1]]) != included[action[1]]:
                        raise ValueError("This paper changed since you opened it. Reload its evidence before editing.")
                    result = know_job.correct_evidence(self.store, identifier, action[1], payload.get("fields"),
                        review_id=payload.get("review_id", project["review_id"]), digest=included[action[1]])
                else:
                    raise FileNotFoundError(self.path)
            else:
                raise FileNotFoundError(self.path)
            self.json_response(result)

        def publication(self, state, method):
            import os

            from . import publish

            if method == "POST":
                self.json_response(publish.build(self.store, state["id"], self.read_payload()))
                return
            record = self.store.project_dir(state["id"]) / "publication" / "publication.json"
            self.json_response({
                "reason": publish.eligibility(state), "patient_data": publish.involves_people(state),
                "zenodo": {"configured": bool(os.environ.get("ZENODO_TOKEN")),
                           "server": os.environ.get("ZENODO_URL", publish.SANDBOX)},
                "record": json.loads(record.read_text()) if record.exists() else None,
            })

        def require_origin(self):
            self.request_context.require_origin()

        def create_study(self, payload):
            kind = payload.get("study")
            if kind is None:
                return create_project(self.store, payload), None
            if kind == "multisite":
                from . import multisite

                state = multisite.create(self.store, payload)
                return state, partial(multisite.run, self.store, state["id"])
            if kind == "research":
                from . import tabular

                state = tabular.create(self.store, payload)
                return state, partial(tabular.run, self.store, state["id"])
            from . import icu, icu_transfer
            from .datasets import DATASETS, status

            if kind not in DATASETS or not status(self.store.root)[kind]["ready"]:
                raise ValueError("Attach all files required by the study first.")
            inputs = self.store.root / DATASETS[kind]["directory"]
            if kind == "eicu":
                state = icu.create(self.store)
                return state, partial(icu.run, self.store, inputs, state["id"])
            source = payload.get("memory_project")
            if not isinstance(source, str):
                raise ValueError("Choose an earlier ICU study to supply memory.")
            state = icu_transfer.create(self.store, source)
            return state, partial(icu_transfer.run, self.store, inputs, state["id"])

        def attach_file(self, kind, name):
            from .datasets import DATASETS, MAX_FILE_BYTES, status

            self.require_origin()
            if self.headers.get_content_type() != "application/octet-stream":
                raise ValueError("Attach files through the study dataset picker.")
            profile = DATASETS.get(kind)
            if not profile or name not in profile["files"]:
                raise ValueError("This file is not part of the selected dataset.")
            length = int(self.headers.get("Content-Length", "0"))
            if not 1 <= length <= MAX_FILE_BYTES:
                raise ValueError("Each attachment must be between 1 byte and 64 MiB.")
            folder = self.store.root / profile["directory"]
            folder.mkdir(parents=True, exist_ok=True)
            destination = folder / name
            with file_lock(folder / "attachments.lock", blocking=True), self.request_context.reserve_upload(destination, length):
                with NamedTemporaryFile(dir=folder, delete=False) as temporary:
                    staged = Path(temporary.name)
                    try:
                        remaining = length
                        while remaining:
                            chunk = self.rfile.read(min(remaining, 1024 * 1024))
                            if not chunk:
                                raise ValueError("Attachment ended before all bytes arrived.")
                            temporary.write(chunk)
                            remaining -= len(chunk)
                        temporary.flush()
                        if destination.exists() and sha256(staged) != sha256(destination):
                            raise ValueError("This attachment slot already contains a different file.")
                        if not destination.exists():
                            staged.replace(destination)
                    finally:
                        staged.unlink(missing_ok=True)
            self.json_response(status(self.store.root)[kind])

        def lab_project(self, method, identifier, action):
            from . import lab_workflow, orthology

            project = lifecycle.load(self.store, identifier)
            if project["study_type"] != study_types.DEFAULT:
                raise ValueError("Lab analysis is available for lab experiments.")
            if method == "GET":
                if not action:
                    result = {**lab_workflow.state(self.store, project),
                              **self.request_context.lab_permissions()}
                elif len(action) == 2 and action[0] == "template":
                    data = lab_workflow.template(self.store, project, action[1])
                    self.send(data, "text/csv; charset=utf-8", filename=f"hippo-{action[1]}-template.csv")
                    return
                elif len(action) == 2 and action[0] == "result":
                    result = lab_workflow.result_view(self.store, project, action[1])
                elif len(action) == 4 and action[0] == "figure":
                    query = urlsplit(self.path).query
                    data, kind = lab_workflow.figure(self.store, project, *action[1:], query)
                    ext = "txt" if action[-1] == "legend" else action[-1]
                    mime = {"png": "image/png", "svg": "image/svg+xml", "pdf": "application/pdf", "txt": "text/plain; charset=utf-8"}[ext]
                    stamp = {"real": "", "synthetic": "SYNTHETIC-", "simulated": "SIMULATED-"}[kind]
                    filename = None if ext == "svg" and "preview=1" in query.split("&") else f"{stamp}hippo-figure.{ext}"
                    self.send(data, mime, filename=filename)
                    return
                else:
                    raise FileNotFoundError(self.path)
            elif method == "POST":
                big = lab_workflow.MAX_REQUEST if action in (["inspect"], ["confirm"]) else None
                payload = self.read_payload(max_bytes=big)
                if action == ["inspect"]:
                    result = lab_workflow.inspect(self.store, project, payload)
                elif action == ["confirm"]:
                    result = lab_workflow.confirm(self.store, project, payload)
                elif action == ["run"]:
                    result = lab_workflow.run(self.store, project, payload)
                elif len(action) == 2 and action[0] == "calibrate":
                    result = lab_workflow.calibrate(self.store, project, action[1])
                elif action == ["orthology", "refresh"]:
                    try:
                        result = orthology.refresh(self.store)
                    except OSError as error:
                        raise ValueError("The MGI report could not be refreshed. The saved copy is still available.") from error
                else:
                    raise FileNotFoundError(self.path)
            else:
                raise FileNotFoundError(self.path)
            self.json_response(result)

        def clinical_project(self, method, identifier, action):
            from . import clinical_data, clinical_design, clinical_rates, clinical_workflow

            project = lifecycle.load(self.store, identifier)
            if project["study_type"] != study_types.CLINICAL:
                raise ValueError("Open a study from patient records to use the clinical workflow.")
            if action == ["rates"] and method == "GET":
                self.json_response(clinical_rates.state(self.store, project))
                return
            if action == ["rates", "match"] and method == "POST":
                self.json_response(clinical_rates.save_match(self.store, identifier, self.read_payload()))
                return
            if method == "GET":
                if not action:
                    result = clinical_workflow.state(self.store, project, self.request_context.policy.min_cell)
                elif len(action) == 2 and action[0] == "template":
                    filename, mime, data = clinical_data.template(clinical_design.locked_version(project), action[1], project["question"])
                    self.send(data, mime, filename=filename)
                    return
                elif len(action) == 2 and action[0] == "result":
                    result = clinical_workflow.result_view(self.store, project, action[1])
                elif len(action) == 3 and action[0] == "result" and action[2] == "statistics":
                    result = clinical_workflow.result_view(self.store, project, action[1])
                    stamp = "SYNTHETIC-" if result["data_kind"] == "synthetic" else ""
                    data = (json.dumps(result, allow_nan=False, indent=2, ensure_ascii=False) + "\n").encode()
                    self.send(data, "application/json; charset=utf-8", filename=f"{stamp}chart-review-statistics.json")
                    return
                elif len(action) == 4 and action[0] == "figure":
                    data, kind = clinical_workflow.figure(self.store, project, *action[1:])
                    ext = "txt" if action[-1] == "legend" else action[-1]
                    mime = {"png": "image/png", "svg": "image/svg+xml", "pdf": "application/pdf", "txt": "text/plain; charset=utf-8"}[ext]
                    stamp = "SYNTHETIC-" if kind == "synthetic" else ""
                    inline = ext == "svg" and parse_qs(urlsplit(self.path).query).get("preview") == ["1"]
                    self.send(data, mime, filename=None if inline else f"{stamp}hippo-{action[2]}.{ext}")
                    return
                else:
                    raise FileNotFoundError(self.path)
            elif method == "POST" and action == ["results"]:
                payload = self.read_payload(max_bytes=4 * 1024 * 1024, strict=True)
                result = clinical_workflow.save_result(self.store, project, payload, min_cell=self.request_context.policy.min_cell,
                                                       account=self.request_context.account)
            else:
                raise FileNotFoundError(self.path)
            self.json_response(result)

        def frame_project(self, method, identifier, action):
            from . import frame, frame_jobs

            if action[:1] == ["brief"]:
                self.brief_project(method, identifier, action[1:])
                return
            if method == "GET" and not action:
                plans = parse_qs(urlsplit(self.path).query, max_num_fields=2).get("plan_id", [])
                if len(plans) > 1 or plans and not re.fullmatch(r"[a-f0-9]{64}", plans[0]):
                    raise ValueError("Choose a comparison from the current evidence map.")
                project = lifecycle.load(self.store, identifier)
                state = frame.state(self.store, project, plan_id=plans[0]) if plans else None
                self.json_response(frame_jobs.view(self.store, project, state=state))
                return
            if method != "POST" or len(action) > 1:
                raise FileNotFoundError("Frame action")
            payload = self.read_payload(max_bytes=16384, strict=True)
            if not action:
                state = frame.apply(self.store, identifier, payload)
                result = frame_jobs.view(self.store, lifecycle.load(self.store, identifier), state=state)
            elif action == ["override"]:
                result = frame_jobs.override(self.store, identifier, payload)
            elif action[0] in {"check", "challenge", "suggest"}:
                result = frame_jobs.start(self.store, identifier, self.request_context.account, action[0], payload)
                self.json_response(result, HTTPStatus.ACCEPTED)
                return
            else:
                raise FileNotFoundError("Frame action")
            self.json_response(result)

        def brief_project(self, method, identifier, action):
            from . import brief_jobs, study_brief

            project = lifecycle.load(self.store, identifier)
            if method == "GET" and not action:
                self.json_response(brief_jobs.view(self.store, project))
            elif method == "POST" and not action:
                study_brief.apply(self.store, identifier, self.read_payload(max_bytes=256 * 1024, strict=True))
                self.json_response(brief_jobs.view(self.store, lifecycle.load(self.store, identifier)))
            elif method == "POST" and action == ["generate"]:
                payload = self.read_payload(max_bytes=1024, strict=True)
                self.json_response(brief_jobs.start(self.store, identifier, self.request_context.account, payload),
                                   HTTPStatus.ACCEPTED)
            else:
                raise FileNotFoundError("Study brief action")

        def write_project(self, method, identifier, action):
            from . import manuscript, paper_export
            from .agents import claim_gate, panel

            project = lifecycle.load(self.store, identifier)
            if method == "GET" and not action:
                self.json_response(manuscript.state(self.store, project))
                return
            if method == "GET" and action == ["disclosure"]:
                query = parse_qs(urlsplit(self.path).query, max_num_fields=2)
                draft, revision = query.get("draft", []), query.get("revision", [])
                if len(draft) != 1 or len(revision) != 1 or not revision[0].isdecimal():
                    raise ValueError("Choose disclosure details for the current manuscript revision.")
                self.audit_response(manuscript.disclosure_details(self.store, project, draft[0], int(revision[0])))
                return
            if method == "GET" and action == ["checklist"]:
                query = parse_qs(urlsplit(self.path).query)
                rev = query.get("revision", [])
                if len(rev) != 1 or not rev[0].isdecimal():
                    raise ValueError("Choose the checklist for the current draft revision.")
                report = panel.checklist(self.store,project,int(rev[0]))
                self.send(report.encode("utf-8"), "text/markdown; charset=utf-8", filename="pre-submission-checklist.md")
                return
            if method == "GET" and len(action) == 2 and action[0] in {"export", "figures"}:
                query = parse_qs(urlsplit(self.path).query, max_num_fields=3)
                raw_revision = query.get("revision", [])
                if len(raw_revision) > 1 or (raw_revision and not raw_revision[0].isdecimal()):
                    raise ValueError("Reopen the manuscript before requesting this revision.")
                revision = int(raw_revision[0]) if raw_revision else None
                if action[0] == "figures":
                    raw = paper_export.preview(self.store, project, action[1], revision)
                    self.send(raw, "image/png")
                else:
                    raw, mime = paper_export.export(
                        self.store, project, action[1], revision,
                        acknowledge_originality=query.get("acknowledge_originality") == ["1"],
                    )
                    self.send(raw, mime, filename=f"manuscript.{action[1]}")
                return
            if method != "POST" or len(action) != 1:
                raise FileNotFoundError(self.path)
            payload = self.read_payload(max_bytes=256 * 1024)
            operations = {"generate": manuscript.generate, "save": manuscript.save,
                          "accept": manuscript.accept, "polish": manuscript.polish,
                          "dismiss-claim":claim_gate.dismiss}
            if action[0] == "package":
                raw = paper_export.package(self.store, project, payload)
                self.send(raw, "application/zip", filename="manuscript-publication.zip")
            elif action[0] == "zenodo":
                if self.request_context.policy.access:
                    raise ValueError("Direct Zenodo draft creation is closed in this pilot. Download the publication package for review.")
                self.process("Uploading the accepted manuscript to a private Zenodo draft",
                             partial(paper_export.zenodo_draft, self.store, project, payload), always=True)
            elif action[0] == "panel-response":
                panel.respond(self.store,project,payload)
                self.json_response(manuscript.state(self.store,project))
            elif operation := operations.get(action[0]):
                response = operation(self.store, project, payload)
                self.json_response(response, HTTPStatus.ACCEPTED if action[0] == "polish" else HTTPStatus.OK)
            else:
                raise FileNotFoundError(self.path)

        def read_payload(self, *, max_bytes=None, strict=False):
            if self.headers.get_content_type() != "application/json":
                raise ValueError("Use application/json for project changes.")
            self.require_origin()
            length = int(self.headers.get("Content-Length", "0"))
            large_payload = self.path in ("/api/research/plan", "/api/research/multisite", "/api/projects")
            parts = urlsplit(self.path).path.strip("/").split("/")
            if len(parts) == 5 and parts[:2] == ["api", "research-projects"] and parts[3] == "evidence":
                large_payload = True
            limit = max_bytes or (2 * 1024 * 1024 if large_payload else 32_768)
            if not 1 <= length <= limit:
                raise ValueError("Request body is empty or exceeds the size limit.")
            raw = self.rfile.read(length)
            if strict:
                def unique_fields(pairs):
                    fields = dict(pairs)
                    if len(fields) != len(pairs):
                        raise ValueError("The aggregate package contains duplicate fields.")
                    return fields
                def invalid_number(_):
                    raise ValueError("The aggregate package contains an invalid number.")
                try:
                    payload = json.loads(raw, object_pairs_hook=unique_fields, parse_constant=invalid_number)
                except (ValueError, RecursionError):
                    raise ValueError("Use a valid, unambiguous aggregate JSON package.") from None
            else:
                payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise ValueError("Expected a JSON object.")
            return payload

        def is_owner(self):
            return bool(host.access and ai_gateway.is_owner(self.request_context.account))

        def handle_request(self, method):
            self.immutable = False
            self.content_encoding = None
            try:
                if method == "GET" and self.path == "/healthz":
                    host.check_host(self.headers)
                    self.json_response({"status": "ok", "version": __version__})
                    return
                with host.request(method, self.path, self.headers, identified=self.identified) as request_context:
                    self.request_context = request_context
                    self.store = request_context.store
                    path = unquote(urlsplit(self.path).path)
                    route = path.rstrip("/")
                    legacy_parent = False
                    project_id, project_kind = None, "research"
                    for prefix, kind, length in (("research-projects", "research", 12), ("projects", "projects", 12),
                                                 ("research/review-plans", "review-plans", 64)):
                        project = re.match(rf"^/api/{prefix}/([a-f0-9]{{{length}}})(?:/|$)", path)
                        if project:
                            project_id, project_kind = project[1], kind
                            route = route[:project.start(1)] + "{id}" + route[project.end(1):]
                            break
                    if not project_id and method == "POST" and (path == "/api/projects" or path.startswith("/api/research/")):
                        parent = self.headers.get("X-EvoLab-Project")
                        if parent:
                            project_id = lifecycle.load(self.store, parent)["id"]
                            legacy_parent = True
                    purposes = _AI_ACTIONS.get(route, ()) if method == "POST" else ()
                    if method == "POST" and re.fullmatch(r"/api/research-projects/\{id\}/agents/[0-9a-f]{16}/retry", route):
                        purposes = _AI_ACTIONS["/api/research-projects/{id}/agents/start"]
                    with ai_gateway.scope(self.store.root, project_id=project_id,
                                          user=request_context.account, hosting_root=host.base_store.root,
                                          user_action=bool(purposes), purposes=purposes, project_kind=project_kind,
                                          workspace_canaries=legacy_parent or "Run research agent" in purposes,
                                          literature_search=("Run research agent" in purposes
                                                             and route != "/api/research-projects/{id}/frame/brief/generate")
                                          or (method, route) in _LITERATURE_SEARCH_ACTIONS):
                        self.dispatch(method)
            except hosting.RequestError as error:
                self.json_response({"error": error.message}, error.status)
            except QuotaExceeded as error:
                self.json_response({"error": str(error)}, HTTPStatus.INSUFFICIENT_STORAGE)
            except FileNotFoundError:
                self.json_response({"error": "Project or artifact unavailable."}, HTTPStatus.NOT_FOUND)
            except BlockingIOError:
                self.json_response({"error": "The workflow registry is currently being evaluated."}, HTTPStatus.CONFLICT)
            except (ValueError, TypeError) as error:
                self.json_response({"error": validation_message(error)}, HTTPStatus.BAD_REQUEST)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:
                self.json_response({"error": "hippo could not finish this request. Please retry."},
                                   HTTPStatus.INTERNAL_SERVER_ERROR)

        def do_GET(self):
            self.handle_request("GET")

        def do_POST(self):
            self.handle_request("POST")

        def identified(self, account):
            # Hosted account folder names are verified SHA-256 hashes.
            self.workspace_hash = hashlib.sha256(b"local").hexdigest() if account == "local" else account

        def handle_one_request(self):
            started = monotonic()
            self.response_status = self.workspace_hash = None
            self.path = ""
            try:
                super().handle_one_request()
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True
            finally:
                if self.response_status is not None:
                    route = http_monitoring.route_template(self.path, STATIC, PYODIDE_BASE)
                    http_monitoring.write_record(self.command, route, self.response_status, started, self.workspace_hash)

        def log_request(self, code="-", size="-"):
            self.response_status = code

        def log_message(self, format_string, *args):
            # HTTP parser diagnostics may contain untrusted request lines.
            pass

    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        print(f"hippo dashboard at http://127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()
