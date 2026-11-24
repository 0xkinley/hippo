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

from . import lifecycle, study_types
from .evolution import POLICIES
from .research import create_project, run_project
from .storage import file_lock, read_json, research_package, sha256

UI = Path(__file__).parent / "ui"
STATIC = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/styles.css": ("styles.css", "text/css"), "/multisite.js": ("multisite.js", "text/javascript"),
          "/methods.js": ("methods.js", "text/javascript"), "/review.js": ("review.js", "text/javascript"),
          "/design.js": ("design.js", "text/javascript"),
          "/clinical-design.js": ("clinical-design.js", "text/javascript"), "/clinical-design.css": ("clinical-design.css", "text/css"),
          "/simulate.js": ("simulate.js", "text/javascript"),
          "/playback.js": ("playback.js", "text/javascript"),
          "/dox-ef.js": ("dox-ef.js", "text/javascript"), "/dox-ef.css": ("dox-ef.css", "text/css"),
          "/playback-figure.js": ("playback-figure.js", "text/javascript"),
          "/power.js": ("power.js", "text/javascript"), "/measurements.js": ("measurements.js", "text/javascript"),
          "/evo.js": ("evo.js", "text/javascript"),
          "/lab.js": ("lab.js", "text/javascript"), "/lab.css": ("lab.css", "text/css"),
          "/run-kit.js": ("run-kit.js", "text/javascript"), "/run-kit.css": ("run-kit.css", "text/css"),
          "/lifecycle.js": ("lifecycle.js", "text/javascript"), "/lifecycle.css": ("lifecycle.css", "text/css")}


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
                content_type = f"{mime}; charset=utf-8" if mime.startswith("text/") else mime
                self.send((UI / filename).read_bytes(), content_type)
                return
            if parts[:2] == ["api", "research-projects"]:
                self.research_project(method, parts[2:])
                return
            if path == "/api/projects":
                if method == "GET":
                    self.json_response([self.state_with_job(state) for state in store.list()])
                else:
                    payload = self.read_payload()
                    parent = payload.get("research_project")
                    if parent:
                        lifecycle.load(store, parent)
                    state, task = self.create_study(payload)
                    if parent:
                        plan = state.get("plan") or {}
                        pieces = [("study", state["id"])]
                        pieces.extend(("dataset", row["dataset"]) for row in (plan.get("basket") or {}).get("sources", []))
                        if plan.get("dataset"):
                            pieces.append(("dataset", plan["dataset"]))
                        lifecycle.add_pieces(store, parent, pieces)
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
                        if plan.get("research_project"):
                            continue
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
                        self.require_standalone_review(parts[3])
                        self.json_response(pubmed_review.run(store, parts[3]))
                    else:
                        self.json_response(pubmed_review.view(store, parts[3]))
                    return
                if len(parts) == 5 and parts[4] == "screen" and method == "POST":
                    from . import pubmed_review, screening

                    self.read_payload()
                    self.require_standalone_review(parts[3])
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
                    payload = self.read_payload()
                    parent = payload.get("research_project")
                    if parent:
                        lifecycle.load(store, parent)
                    plan = review_plan.draft(store, payload, research_project=parent)
                    if parent:
                        pieces = [("review", plan["id"])]
                        pieces.extend(("dataset", pid) for pid in payload.get("datasets", []))
                        lifecycle.add_pieces(store, parent, pieces)
                    self.json_response(plan)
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

        def require_standalone_review(self, review_id):
            from . import review_plan

            plan = review_plan.load(store, review_id)
            if review_plan.managed_by_know(store, plan):
                raise ValueError("Open this research project's Know stage to run or resume its saved search.")

        def research_project(self, method, parts):
            if len(parts) > 1 and parts[1] == "analyse":
                self.lab_project(method, parts[0], parts[2:])
                return
            payload = self.read_payload() if method == "POST" else {}
            if not parts:
                if method == "POST":
                    project = lifecycle.create(store, payload.get("question"), payload.get("study_type", study_types.DEFAULT))
                    self.json_response(lifecycle.present(project), HTTPStatus.CREATED)
                else:
                    self.json_response([lifecycle.present(project) for project in lifecycle.projects(store)])
                return
            if parts == ["study-types"] and method == "GET":
                self.json_response(study_types.onboarding())
                return
            identifier, *action = parts
            project = lifecycle.load(store, identifier)
            folder = lifecycle.project_dir(store, identifier)
            if not action and method == "GET":
                result = lifecycle.present(project)
            elif action[:1] == ["evo"] and len(action) <= 2 and method == "GET":
                from . import project_agent

                page = action[1] if len(action) == 2 else "project"
                result = {"next": project_agent.suggest(store, project, page), "notebook": project_agent.notebook(store, project)}
            elif action == ["evo", "approve"] and method == "POST":
                from . import project_agent

                result = project_agent.approve(store, project, payload)
            elif action[:1] == ["run-kit"]:
                from . import run_kit

                if method == "GET" and len(action) == 1:
                    result = run_kit.state(store, project)
                elif method == "GET" and len(action) == 4 and action[1] == "download":
                    raw, mime = run_kit.download(store, project, action[2], action[3])
                    self.send(raw, mime, filename=action[3])
                    return
                elif method == "POST" and len(action) == 2:
                    operations = {"start": run_kit.start, "stop": run_kit.stop,
                                  "retry": run_kit.retry, "approve": run_kit.approve}
                    operation = operations.get(action[1])
                    if operation is None:
                        raise FileNotFoundError(self.path)
                    result = operation(store, project, payload)
                    if action[1] in {"start", "retry"}:
                        self.json_response(result, HTTPStatus.ACCEPTED)
                        return
                else:
                    raise FileNotFoundError(self.path)
            elif len(action) == 2 and action[0] == "stage" and method == "POST":
                result = lifecycle.present(lifecycle.update_stage(store, identifier, action[1], payload, manual=True))
            elif action == ["ask", "draft"] and method == "POST":
                result = lifecycle.propose(store, identifier)
            elif action == ["ask", "query"] and method == "POST":
                result = {"query": lifecycle.build_query(payload.get("fields"), project)}
            elif action == ["ask", "confirm"] and method == "POST":
                result = lifecycle.present(lifecycle.confirm(store, identifier, payload))
            elif action == ["ask", "rerun"] and method == "POST":
                from . import know_job

                self.json_response(know_job.start(store, identifier, rerun=payload), HTTPStatus.ACCEPTED)
                return
            elif action == ["pieces"] and method == "POST":
                result = lifecycle.present(lifecycle.add_piece(store, identifier, payload.get("kind"), payload.get("id")))
            elif len(action) == 2 and action[0] == "screening" and method == "POST":
                from . import know_job

                result = know_job.set_inclusion(store, identifier, action[1], digest=payload.get("digest"),
                                                include=payload.get("include"), note=payload.get("note", ""),
                                                expected_review=payload.get("review_id"))
            elif action in (["know"], ["know", "start"], ["know", "stop"], ["resources"]):
                from . import know_job

                if action == ["know"] and method == "GET":
                    result = know_job.status(store, identifier)
                elif action == ["resources"] and method == "GET":
                    result = know_job.resources(store, identifier)
                elif action == ["know", "start"] and method == "POST":
                    self.json_response(know_job.start(store, identifier), HTTPStatus.ACCEPTED)
                    return
                elif action == ["know", "stop"] and method == "POST":
                    result = know_job.stop(store, identifier)
                else:
                    raise FileNotFoundError(self.path)
            elif action[:1] == ["design"] and project["study_type"] == study_types.CLINICAL:
                from . import clinical_design, clinical_power

                if method == "GET" and action == ["design"]:
                    result = clinical_design.state(store, project)
                elif method == "POST" and action in (["design", "save"], ["design", "lock"]):
                    result = clinical_design.save(store, identifier, payload, locking=action[-1] == "lock")
                elif method == "POST" and action == ["design", "power"]:
                    result = clinical_power.estimate(payload, clinical_power.sources(store, project))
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
                    result = workflow.design_state(store, project)
                elif method == "GET" and action == ["design", "job"]:
                    result = workflow.proposal_status(folder)
                elif method == "POST" and action == ["design", "propose"]:
                    self.json_response(workflow.start_proposal(store, project, payload), HTTPStatus.ACCEPTED)
                    return
                elif method == "POST" and action in (["design", "save"], ["design", "lock"]):
                    result = workflow.save_design(store, project, payload, action[-1] == "lock")
                elif method == "POST" and action == ["design", "power"]:
                    result = workflow.design_power(store, project, payload)
                elif method == "GET" and action == ["simulate"]:
                    result = workflow.simulation_state(store, project)
                elif action == ["simulate", "dose-response"] and method in ("GET", "POST"):
                    from . import dox_ef_model

                    versions = experiment_design.state(store, identifier)["versions"]
                    if not versions or workflow.simulation_benchmark(versions[-1]) is None:
                        raise ValueError("Open a locked study that matches the scope of this published benchmark.")
                    summary = dox_ef_model.report()
                    if method == "POST":
                        result = dox_ef_model.trajectory(summary, payload.get("schedule"), payload.get("total"))
                    else:
                        result = {**summary, "scenario": dox_ef_model.trajectory(
                            summary, 0, summary["schedules"][0]["original_dose"])}
                elif method == "POST" and action == ["simulate", "measurement"]:
                    _, rows = workflow.current_evidence(store, project)
                    result = virtual_mouse.save_measurement(folder, rows, payload)
                elif method == "POST" and action == ["simulate", "run"]:
                    result = workflow.simulate(store, project, payload)
                elif method == "POST" and action == ["simulate", "what-if"]:
                    from . import project_agent

                    via = payload.get("via", "simulator")
                    if via not in ("simulator", "evo"):
                        raise ValueError("Choose a valid virtual mouse tool.")
                    run = project_agent.what_if if via == "evo" else workflow.preview_simulation
                    result = run(store, project, payload)
                elif method == "GET" and len(action) == 3 and action[:2] == ["simulate", "cohort"]:
                    self.send(workflow.dataset(folder, action[2]), "text/csv; charset=utf-8",
                              filename=f"SIMULATED-virtual-mouse-{action[2]}.csv")
                    return
                else:
                    raise FileNotFoundError(self.path)
            elif action in (["evidence"], ["findings"], ["gap"], ["gap", "phrase"], ["gap", "plan"]) or (len(action) == 2 and action[0] == "evidence"):
                from . import evidence, know_job, opportunity_plan, screening

                know_folder = lifecycle.evidence_dir(store, project)
                accepted = know_job.included_sources(store, project)
                included = {row["pmid"]: row["digest"] for row in accepted}
                exceptions = {row["pmid"]: {"by": row["by"], "reason": row["reason"],
                                             "original_status": row["original_decision"]["status"]}
                              for row in accepted if row.get("producer") == screening.RESEARCHER_PRODUCER}
                wording = method == "POST" and action == ["gap", "phrase"]
                checking = method == "POST" and action == ["gap", "plan"]
                if (method == "GET" and len(action) == 1) or wording or checking:
                    rows = evidence.current_rows(know_folder, included)
                    if action[0] == "gap":
                        sources = know_job.resources(store, identifier, project=project)
                        result = evidence.gap_map(rows, trials=sources["trials"], geo=sources["geo"], included_pmids=included)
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
                            result = gap_wording.cached_phrase(know_folder, gap)
                        else:
                            plans = opportunity_plan.attach(know_folder, result["matrix"])
                            if checking:
                                with file_lock(folder / "project.lock", blocking=True):
                                    if (lifecycle.load(store, identifier).get("review_id") != project["review_id"] or
                                            payload.get("review_id", project["review_id"]) != project["review_id"]):
                                        raise ValueError("This search is no longer active. Reopen Know to review the current evidence.")
                                    if know_job.status(store, identifier)["status"] != "done":
                                        raise ValueError("Finish the evidence search to save a reading plan.")
                                    result = opportunity_plan.set_step(know_folder, plans, payload)
                    elif action == ["findings"]:
                        from . import known_findings

                        result = known_findings.summary(folder, rows, project, len(included))
                    else:
                        result = [{**row, "screening_exception": exceptions[row["pmid"]]}
                                  if row["pmid"] in exceptions else row for row in rows]
                elif method == "POST" and len(action) == 2 and action[1] in included:
                    if payload.get("digest", included[action[1]]) != included[action[1]]:
                        raise ValueError("This paper changed since you opened it. Reload its evidence before editing.")
                    with file_lock(folder / "project.lock", blocking=True):
                        if (lifecycle.load(store, identifier).get("review_id") != project["review_id"] or
                                payload.get("review_id", project["review_id"]) != project["review_id"]):
                            raise ValueError("This search is no longer active. Reopen Know to edit its evidence.")
                        result = evidence.correct(know_folder, action[1], payload.get("fields"), expected_digest=included[action[1]])
                else:
                    raise FileNotFoundError(self.path)
            else:
                raise FileNotFoundError(self.path)
            self.json_response(result)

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

        def lab_project(self, method, identifier, action):
            from . import lab_workflow, orthology

            project = lifecycle.load(store, identifier)
            if not study_types.for_project(project).get("analyse_available"):
                raise ValueError("Lab analysis is available for lab experiments.")
            if method == "GET":
                if not action:
                    result = lab_workflow.state(store, project)
                elif len(action) == 2 and action[0] == "template":
                    data = lab_workflow.template(store, project, action[1])
                    self.send(data, "text/csv; charset=utf-8", filename=f"evolab-{action[1]}-template.csv")
                    return
                elif len(action) == 2 and action[0] == "result":
                    result = lab_workflow.result_view(store, project, action[1])
                elif len(action) == 4 and action[0] == "figure":
                    query = urlsplit(self.path).query
                    data, kind = lab_workflow.figure(store, project, *action[1:], query)
                    ext = "txt" if action[-1] == "legend" else action[-1]
                    mime = {"png": "image/png", "svg": "image/svg+xml", "pdf": "application/pdf", "txt": "text/plain; charset=utf-8"}[ext]
                    stamp = {"real": "", "synthetic": "SYNTHETIC-", "simulated": "SIMULATED-"}[kind]
                    filename = None if ext == "svg" and "preview=1" in query.split("&") else f"{stamp}evolab-figure.{ext}"
                    self.send(data, mime, filename=filename)
                    return
                else:
                    raise FileNotFoundError(self.path)
            elif method == "POST":
                big = lab_workflow.MAX_REQUEST if action in (["inspect"], ["confirm"]) else None
                payload = self.read_payload(max_bytes=big)
                if action == ["inspect"]:
                    result = lab_workflow.inspect(store, project, payload)
                elif action == ["confirm"]:
                    result = lab_workflow.confirm(store, project, payload)
                elif action == ["run"]:
                    result = lab_workflow.run(store, project, payload)
                elif len(action) == 2 and action[0] == "calibrate":
                    result = lab_workflow.calibrate(store, project, action[1])
                elif action == ["orthology", "refresh"]:
                    try:
                        result = orthology.refresh(store)
                    except OSError as error:
                        raise ValueError("The MGI report could not be refreshed. The saved copy is still available.") from error
                else:
                    raise FileNotFoundError(self.path)
            else:
                raise FileNotFoundError(self.path)
            self.json_response(result)

        def read_payload(self, *, max_bytes=None):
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
