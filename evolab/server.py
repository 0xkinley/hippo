"""Loopback dashboard and project API."""

import json
import sys
import threading
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import unquote, urlsplit

from .evolution import POLICIES
from .research import create_project, run_project
from .storage import file_lock, read_json, research_package, sha256

UI = Path(__file__).parent / "ui"
STATIC = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/styles.css": ("styles.css", "text/css"), "/multisite.js": ("multisite.js", "text/javascript"),
          "/methods.js": ("methods.js", "text/javascript"), "/review.js": ("review.js", "text/javascript")}


def serve(store, port):
    jobs = {}
    lock = threading.Lock()

    def launch(project_id, task=None):
        with lock:
            if project_id in jobs and jobs[project_id].is_alive():
                return
            job = threading.Thread(target=task or partial(run_project, store, project_id), daemon=True)
            jobs[project_id] = job
            job.start()

    class Handler(BaseHTTPRequestHandler):
        def send(self, data, content_type, status=200, filename=None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            if filename:
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.end_headers()
            self.wfile.write(data)

        def json_response(self, data, status=200):
            self.send(json.dumps(data, allow_nan=False).encode(), "application/json; charset=utf-8", status)

        def project_file(self, state, filename):
            project = store.project_dir(state["id"])
            if filename == "package.zip":
                self.send(research_package(project), "application/zip", filename=f"evolab-{state['id']}.zip")
                return
            if filename == "publication.zip":
                from .publish import bundle

                if not (project / "publication" / "publication.json").exists():
                    raise FileNotFoundError(filename)
                self.send(bundle(store, state["id"]), "application/zip", filename=f"evolab-{state['id']}-publication.zip")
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
            self.send((project / filename).read_bytes(), f"{mime}; charset=utf-8")

        def state_with_job(self, state):
            with lock:
                job = jobs.get(state["id"])
                active = job is not None and job.is_alive()
            if state.get("kind") == "multisite" and state["status"] == "completed":
                analysis = store.project_dir(state["id"]) / "delong.json"
                if analysis.is_file():
                    state = {**state, "delong": read_json(analysis)}
            return {**state, "job_active": active}

        def dispatch(self, method):
            host = self.headers.get("Host", "")
            if host not in ("localhost", "127.0.0.1", f"localhost:{port}", f"127.0.0.1:{port}"):
                self.json_response({"error": "Use the local workspace address."}, HTTPStatus.FORBIDDEN)
                return
            path = unquote(urlsplit(self.path).path)
            parts = path.strip("/").split("/")
            if method == "GET" and path in STATIC:
                filename, mime = STATIC[path]
                self.send((UI / filename).read_bytes(), f"{mime}; charset=utf-8")
                return
            if path == "/api/projects":
                if method == "GET":
                    self.json_response([self.state_with_job(state) for state in store.list()])
                else:
                    payload = self.read_payload()
                    state, task = self.create_study(payload)
                    launch(state["id"], task)
                    self.json_response(self.state_with_job(state), HTTPStatus.ACCEPTED)
                return
            if path in ("/api/scientist", "/api/memory") and method == "GET":
                from . import memory

                self.json_response(memory.scientist(store) if path == "/api/scientist" else memory.findings(store))
                return
            if len(parts) == 4 and parts[:3] == ["api", "research", "upload"] and method == "POST":
                from . import tabular

                self.require_origin()
                length = int(self.headers.get("Content-Length", "0"))
                if not 1 <= length <= tabular.MAX_BYTES:
                    raise ValueError("Upload a CSV between 1 byte and 64 MiB.")
                self.json_response(tabular.upload(store, parts[3], self.rfile.read(length)))
                return
            if path == "/api/research/suggest" and method == "POST":
                from . import datasources

                payload = self.read_payload()
                self.json_response(datasources.suggest(payload.get("question", ""), payload.get("use_ai", True) is True))
                return
            if path == "/api/research/source-fit" and method == "POST":
                from .source_fit import assess

                data = self.read_payload()
                self.json_response(assess(store, data.get("datasets"), str(data.get("question", "")), data.get("target")))
                return
            if len(parts) == 4 and parts[:3] == ["api", "research", "sources"] and method == "GET":
                from .tabular import profile

                self.json_response(profile(store, parts[3]))
                return
            if path == "/api/research/fetch" and method == "POST":
                from . import datasources

                self.json_response(datasources.fetch(store, self.read_payload().get("openml_id")))
                return
            if path == "/api/research/sources" and method == "GET":
                from . import tabular

                sources = []
                for file in sorted(tabular.data_dir(store).glob("*.json")):
                    metadata = read_json(file)
                    sources.append({"dataset": file.stem, "name": (metadata.get("source") or {}).get("name") or metadata["filename"]})
                self.json_response(sources)
                return
            if path == "/api/research/multisite" and method == "POST":
                from . import multisite

                self.json_response(multisite.protocol(store, self.read_payload()))
                return
            if path == "/api/research/planner" and method == "GET":
                from . import ai_planner

                self.json_response(ai_planner.status())
                return
            if path == "/api/research/mapping" and method == "POST":
                from . import harmonize

                self.json_response(harmonize.inspect(store, self.read_payload()))
                return
            if path == "/api/research/plan" and method == "POST":
                from . import tabular

                self.json_response(tabular.draft_plan(store, self.read_payload()))
                return
            if parts[:3] == ["api", "research", "review-plans"]:
                from . import review_plan

                if len(parts) == 3 and method == "GET":
                    chosen = {}
                    for p in sorted((store.root / "review-plans").glob("*.json")):
                        plan = read_json(p)
                        folder = store.root / "review-plans" / plan.get("protocol_id", p.stem)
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
                        self.json_response(pubmed_review.run(store, parts[3]))
                    else:
                        self.json_response(pubmed_review.view(store, parts[3]))
                    return
                if len(parts) == 5 and parts[4] == "screen" and method == "POST":
                    from . import pubmed_review, screening

                    self.read_payload()
                    screening.run(store, parts[3])
                    self.json_response(pubmed_review.view(store, parts[3]))
                    return
                if len(parts) == 5 and parts[4] == "trials" and method == "GET":
                    from . import trial_results

                    self.json_response(trial_results.find_trials(store, parts[3]))
                    return
                if len(parts) == 6 and parts[4] == "trial-results" and method == "POST":
                    from . import trial_results

                    self.read_payload()
                    self.json_response(trial_results.import_for_review(store, parts[3], parts[5]))
                    return
                if len(parts) == 3 and method == "POST":
                    self.json_response(review_plan.draft(store, self.read_payload()))
                    return
                if len(parts) == 4 and method == "GET":
                    self.json_response(review_plan.load(store, parts[3]))
                    return
            if path == "/api/datasets" and method == "GET":
                from .datasets import status

                self.json_response(status(store.root))
                return
            if len(parts) == 4 and parts[:2] == ["api", "datasets"] and method == "POST":
                self.attach_file(parts[2], parts[3])
                return
            if path == "/api/workflows":
                if method == "POST":
                    registry = store.activate(self.read_payload().get("version", ""))
                else:
                    registry = store.registry()
                self.json_response({
                    **{key: registry[key] for key in ("active", "versions", "history")}, "policies": POLICIES,
                })
                return
            if parts[:2] == ["api", "projects"] and len(parts) >= 3:
                state = store.load(parts[2])
                if len(parts) == 3 and method == "GET":
                    self.json_response(self.state_with_job(state))
                    return
                if parts[3:] == ["delong"] and method == "POST":
                    from .delong import run_saved

                    self.read_payload()
                    self.json_response(run_saved(store, state))
                    return
                if parts[3:] == ["resume"] and method == "POST":
                    self.read_payload()
                    if state.get("kind") in ("icu", "icu-memory", "research", "multisite"):
                        raise ValueError("Start a new study to create a fresh run.")
                    launch(state["id"])
                    self.json_response(self.state_with_job(state), HTTPStatus.ACCEPTED)
                    return
                if parts[3:] == ["memory"] and method == "GET":
                    from . import memory

                    self.json_response(memory.recall(store, state))
                    return
                if parts[3:] == ["publication"]:
                    self.publication(state, method)
                    return
                if parts[3:] == ["zenodo"] and method == "POST":
                    from . import publish

                    self.json_response(publish.zenodo_draft(store, state["id"], self.read_payload()))
                    return
                if len(parts) >= 5 and parts[3] == "artifacts" and method == "GET":
                    self.project_file(state, "/".join(parts[4:]))
                    return
            raise FileNotFoundError(path)

        def publication(self, state, method):
            import os

            from . import publish

            if method == "POST":
                self.json_response(publish.build(store, state["id"], self.read_payload()))
                return
            record = store.project_dir(state["id"]) / "publication" / "publication.json"
            self.json_response({
                "reason": publish.eligibility(state), "patient_data": publish.involves_people(state),
                "zenodo": {"configured": bool(os.environ.get("ZENODO_TOKEN")),
                           "server": os.environ.get("ZENODO_URL", publish.SANDBOX)},
                "record": json.loads(record.read_text()) if record.exists() else None,
            })

        def require_origin(self):
            origin = self.headers.get("Origin")
            if origin and origin != f"http://{self.headers['Host']}":
                raise ValueError("Use a same-origin request for project changes.")

        def create_study(self, payload):
            kind = payload.get("study")
            if kind is None:
                return create_project(store, payload), None
            if kind == "multisite":
                from . import multisite

                state = multisite.create(store, payload)
                return state, partial(multisite.run, store, state["id"])
            if kind == "research":
                from . import tabular

                state = tabular.create(store, payload)
                return state, partial(tabular.run, store, state["id"])
            from . import icu, icu_transfer
            from .datasets import DATASETS, status

            if kind not in DATASETS or not status(store.root)[kind]["ready"]:
                raise ValueError("Attach all files required by the study first.")
            inputs = store.root / DATASETS[kind]["directory"]
            if kind == "eicu":
                state = icu.create(store)
                return state, partial(icu.run, store, inputs, state["id"])
            source = payload.get("memory_project")
            if not isinstance(source, str):
                raise ValueError("Choose an earlier ICU study to supply memory.")
            state = icu_transfer.create(store, source)
            return state, partial(icu_transfer.run, store, inputs, state["id"])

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
            folder = store.root / profile["directory"]
            folder.mkdir(parents=True, exist_ok=True)
            destination = folder / name
            with file_lock(folder / "attachments.lock", blocking=True):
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
            self.json_response(status(store.root)[kind])

        def read_payload(self):
            if self.headers.get_content_type() != "application/json":
                raise ValueError("Use application/json for project changes.")
            self.require_origin()
            length = int(self.headers.get("Content-Length", "0"))
            limit = 2 * 1024 * 1024 if self.path in ("/api/research/plan", "/api/research/multisite", "/api/projects") else 32_768
            if not 1 <= length <= limit:
                raise ValueError("Request body is empty or exceeds the size limit.")
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ValueError("Expected a JSON object.")
            return payload

        def handle_request(self, method):
            try:
                self.dispatch(method)
            except FileNotFoundError:
                self.json_response({"error": "Project or artifact unavailable."}, HTTPStatus.NOT_FOUND)
            except BlockingIOError:
                self.json_response({"error": "The workflow registry is currently being evaluated."}, HTTPStatus.CONFLICT)
            except (ValueError, TypeError) as error:
                self.json_response({"error": str(error)}, HTTPStatus.BAD_REQUEST)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_GET(self):
            self.handle_request("GET")

        def do_POST(self):
            self.handle_request("POST")

        def log_message(self, format_string, *args):
            if self.command == "POST":
                sys.stderr.write(f"{self.log_date_time_string()} {format_string % args}\n")

    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        print(f"EvoLab dashboard at http://127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()
