"""Durable, user-started searches and paper-by-paper screening and extraction."""

from contextlib import ExitStack, contextmanager
from functools import partial
import math
import time

from . import datasources, evidence, geo_search, know_progress, lifecycle, openai_review, pubmed_review, screening, trial_results
from . import ai_gateway, hosting
from .public_errors import validation_message
from .storage import file_lock, read_json, utc_now, write_json

ACTIVE = {"running", "stopping"}
IDLE = {"status": "idle", "step": "", "message": "Confirm your question, then start the search.",
        "done": 0, "total": 0, "percent": 0, "eta_minutes": None, "errors": {}, "review_id": None}


class _StopRequested(Exception):
    pass


def included_sources(store, project):
    review = pubmed_review.view(store, project["review_id"]) if project.get("review_id") else {}
    return [row for row in review.get("rows", []) if row["status"] == "included"
            and screening.is_decision(row, openai_review.is_author)]


def _read_job(folder):
    path = folder / "know-job.json"
    state = read_json(path) if path.exists() else dict(IDLE)
    if state["status"] == "done" and state.get("screening_version") != screening.VERSION:
        state.update(status="needs attention", message="Eligibility checks have changed. Resume to recheck the saved papers.",
                     percent=0, eta_minutes=None)
    return state


def _update(folder, **updates):
    with file_lock(folder / "know-status.lock", blocking=True):
        state = _read_job(folder)
        state.update(updates, updated=utc_now())
        if state["status"] not in ACTIVE or not state.get("rate_limit_until"):
            state.pop("rate_limit_message", None)
            state.pop("rate_limit_until", None)
        write_json(folder / "know-job.json", state)
        return state


def _details(store, project, folder, state):
    review = store.root / "review-plans" / (project.get("review_id") or "unconfirmed")
    if state["status"] == "running" and state.get("rate_limit_until"):
        message = state.get("rate_limit_message") or ai_gateway.RATE_MESSAGE
        state = {**state, "message": message, "rate_limit_message": message, "eta_minutes": None}
    return know_progress.describe(folder, review, state)


def status(store, identifier):
    from . import know_operations

    project = lifecycle.load(store, identifier)
    folder = lifecycle.evidence_dir(store, project)
    if know_operations.started(folder):
        return know_operations.evidence_status(store, project)
    state = _read_job(folder)
    if state["status"] in ACTIVE:
        try:
            with file_lock(folder / "know-worker.lock"):
                # A recorded active state without an owner means the process was interrupted.
                state = _read_job(folder)
                if state["status"] in ACTIVE:
                    state = _update(folder, status="stopped", eta_minutes=None,
                                    message="The server stopped. Resume from the last saved paper.")
        except BlockingIOError:
            pass
    return _details(store, project, folder, state)


def resources(store, identifier, *, project=None):
    path = lifecycle.evidence_dir(store, project or lifecycle.load(store, identifier)) / "know-sources.json"
    sources = read_json(path) if path.exists() else {}
    return {**{key: sources.get(key, {}).get("matches", []) for key in ("trials", "geo", "openml")},
            "terms": {key: source["terms"] for key, source in sources.items()},
            "searched_at": {key: source["searched_at"] for key, source in sources.items()},
            "limits": {"trials": 8, "geo": geo_search.LIMIT, "openml": 3},
            "geo_total": sources.get("geo", {}).get("total")}


def start(store, identifier, *, rerun=None):
    from . import journey_history, know_operations

    project_folder = lifecycle.project_dir(store, identifier)
    owner = ExitStack()
    try:
        with file_lock(project_folder / "project.lock", blocking=True):
            project = lifecycle.load(store, identifier)
            if not project.get("confirmed_at") or not project.get("review_id"):
                raise ValueError("Confirm the question and search terms in Ask first.")
            if know_operations.enabled(store, project):
                raise ValueError("Use the separate discovery, screening and extraction actions in Know.")
            if rerun is not None and rerun.get("review_id") == project["review_id"]:
                previous = lifecycle.evidence_dir(store, project)
                try:
                    with file_lock(previous / "know-worker.lock"):
                        project = lifecycle.save_search(store, project, rerun, rerun=True)
                except BlockingIOError as exc:
                    raise ValueError("Pause the evidence search in Know before starting another version.") from exc
            elif rerun is not None:
                # A retry with the previous version ID can attach to the same new search.
                project = lifecycle.save_search(store, project, rerun, rerun=True)
            folder = lifecycle.evidence_dir(store, project)
            try:
                owner.enter_context(file_lock(folder / "know-worker.lock"))
            except BlockingIOError:
                return _details(store, project, folder, _read_job(folder))
            previous = _read_job(folder)
            if previous["status"] == "done":
                completed = _details(store, project, folder, previous)
                if completed["status"] == "done":
                    owner.close()
                    return completed
            if previous["status"] == "needs attention" and _details(store, project, folder, previous).get("coverage"):
                journey_history.archive(store, project)
            state = _update(folder, status="running", step="Starting", message="Opening your saved search.",
                            screening_version=screening.VERSION, review_id=project["review_id"], errors={}, eta_minutes=None,
                            failed_paper={}, current_paper=None, rate_limit_until=None, extraction_pause=None)
        hosting.start_worker(store, _worker, store, project, folder, owner, name=f"know-{identifier}")
    except BaseException:
        owner.close()
        raise
    return _details(store, project, folder, state)


def stop(store, identifier):
    project = lifecycle.load(store, identifier)
    folder = lifecycle.evidence_dir(store, project)
    with file_lock(folder / "know-status.lock", blocking=True):
        state = _read_job(folder)
        if state["status"] == "running":
            state.update(status="stopping", message="Stopping after the current paper or source.", updated=utc_now())
            state.pop("rate_limit_message", None)
            write_json(folder / "know-job.json", state)
        return _details(store, project, folder, state)


def _reconcile(store, project, folder, **changes):
    """Publish checkpoint-derived job and stage status. The caller holds the project lock."""
    review = store.root / "review-plans" / project["review_id"]
    state = _read_job(folder)
    changes.update(know_progress.reconcile({**state, **changes}, know_progress.saved_counts(folder, review)))
    if any(state.get(key) != value for key, value in changes.items()):
        state = _update(folder, **changes)
    stage = {"status": "in progress" if state["status"] == "stopped" else state["status"], "summary": state["message"]}
    if project["stages"]["know"] != stage:
        project["stages"]["know"] = stage
        write_json(lifecycle.project_dir(store, project["id"]) / "project.json", project)
    return state


def set_inclusion(store, identifier, pmid, *, digest, include=None, note="", expected_review=None,
                  manual_status=None, previous_status=None):
    """Save a screening exception and reconcile the local queue without starting a search."""
    from . import journey_history, know_operations

    project = lifecycle.load(store, identifier)
    folder = lifecycle.evidence_dir(store, project)
    project_folder = lifecycle.project_dir(store, identifier)
    try:
        with file_lock(project_folder / "project.lock", blocking=True), file_lock(folder / "know-worker.lock"):
            review_id = project.get("review_id")
            project = lifecycle.load(store, identifier)
            if (expected_review is not None and expected_review != review_id) or project.get("review_id") != review_id:
                raise ValueError("This search is no longer active. Reopen Know to edit the current review.")
            if not project.get("confirmed_at") or not review_id:
                raise ValueError("Confirm the research question before editing screening decisions.")
            journey_history.archive(store, project)
            if manual_status is None:
                screening.set_inclusion(store, review_id, pmid, digest=digest, include=include, note=note)
            else:
                paper = screening.manual_decision(store, review_id, pmid, digest=digest, status=manual_status,
                                                  previous_status=previous_status)
                if manual_status == "included":
                    evidence.prepare_manual(folder, [paper])
            if know_operations.started(folder):
                return know_operations.evidence_status(store, project)
            review = store.root / "review-plans" / review_id
            state = _read_job(folder)
            resolved = manual_status in screening.STATUSES and state.get("failed_paper", {}).get("pmid") == pmid
            state = _reconcile(store, project, folder, **({"failed_paper": {}} if resolved else {}))
            return know_progress.describe(folder, review, state)
    except BlockingIOError as exc:
        raise ValueError("Pause the active evidence search and wait for it to stop before changing screening decisions.") from exc


def correct_evidence(store, identifier, pmid, edits, *, review_id, digest):
    from . import journey_history

    project_folder = lifecycle.project_dir(store, identifier)
    with file_lock(project_folder / "project.lock", blocking=True):
        project = lifecycle.load(store, identifier)
        if project["review_id"] != review_id:
            raise ValueError("This search is no longer active. Reopen Know to edit its evidence.")
        if not any(r["pmid"] == pmid and r["digest"] == digest for r in included_sources(store, project)):
            raise ValueError("The included paper changed. Reload its evidence before editing.")
        folder = lifecycle.evidence_dir(store, project)
        journey_history.archive(store, project)
        row = evidence.correct(folder, pmid, edits, expected_digest=digest)
        if _read_job(folder)["status"] not in ACTIVE | {"idle"}:
            _reconcile(store, project, folder)
        return row


def _worker(store, project, folder, owner):
    def stage(status, summary):
        lifecycle.update_stage(store, project["id"], "know", {"status": status, "summary": summary})

    def check_stop():
        if _read_job(folder)["status"] == "stopping":
            raise _StopRequested

    @contextmanager
    def waiting(window):
        _update(folder, **window.status())
        try:
            yield check_stop
        finally:
            _update(folder, rate_limit_until=None)

    try:
        stage("in progress", "Searching for evidence and building your map.")
        with ai_gateway.background_rate_wait(waiting):
            errors = _collect(store, project, folder)
        if not errors:
            _update(folder, step="Finishing", current_paper=None, eta_minutes=None,
                    message="Saving the evidence-search summary to your project.")
        with file_lock(lifecycle.project_dir(store, project["id"]) / "project.lock", blocking=True):
            _reconcile(store, lifecycle.load(store, project["id"]), folder, errors=errors)
            owner.close()
    except _StopRequested:
        message = "Stopped. Completed searches and papers are saved."
        stage("in progress", message)
        _update(folder, status="stopped", message=message, eta_minutes=None)
    except Exception as error:
        message = "The evidence job was interrupted. Saved work is available to resume."
        try:
            stage("needs attention", message)
        finally:
            _update(folder, status="needs attention", errors={"Job": validation_message(error, message)}, message=message, eta_minutes=None)
    finally:
        owner.close()


def _collect(store, project, folder):
    review_id = project["review_id"]
    review_folder = store.root / "review-plans" / review_id
    source_path = folder / "know-sources.json"
    sources = read_json(source_path) if source_path.exists() else {}
    errors, timing = {}, {}
    shared_stop = None

    def progress(step, done, total):
        percent = know_progress.percent(step, done, total)
        eta = None
        if step in ("Screening", "Extraction") and total:
            start_count, started = timing.setdefault(step, (done, time.monotonic()))
            if done > start_count:
                seconds_per_paper = (time.monotonic() - started) / (done - start_count)
                eta = math.ceil((total - done) * seconds_per_paper / 60)
        message = {"PubMed": "Retrieving PubMed titles and abstracts.",
                   "ClinicalTrials.gov": "Looking for registered trials with posted results.",
                   "GEO": "Looking for public gene-expression datasets.",
                   "OpenML": "Matching the local OpenML catalog.",
                   "Screening": f"Screened {done} of {total} titles and abstracts.",
                   "Extraction": f"Checked {done} of {total} included papers for evidence."}[step]
        state = _update(folder, step=step, done=done, total=total, percent=percent,
                        eta_minutes=eta, message=message, errors=dict(errors), current_paper=None)
        if state["status"] == "stopping":
            raise _StopRequested

    def working_on(step, record):
        paper = {"pmid": record["pmid"], "title": record["title"]}
        message = ("Checking the title and abstract against your eligibility criteria." if step == "Screening"
                   else "Extracting measurements with AI and checking them against the source passages.")
        state = _update(folder, current_paper=paper, message=message)
        if state["status"] == "stopping":
            raise _StopRequested

    def attempt(step, task):
        nonlocal shared_stop
        try:
            return task()
        except (OSError, ValueError, KeyError, TypeError) as error:
            errors[step] = validation_message(error, f"{step} could not finish. Resume to retry.")
            paper = _read_job(folder).get("current_paper")
            if step == "Screening" and paper:
                if isinstance(error, ai_gateway.GatewayRefused) and error.part_index is None:
                    shared_stop = str(error)
                elif isinstance(error.__cause__, ai_gateway.ProviderUnavailable):
                    shared_stop = str(error.__cause__)
                elif isinstance(error.__cause__, OSError):
                    shared_stop = "Hippo could not reach the AI provider. Resume when it is available."
                if shared_stop:
                    errors[step] = shared_stop
                _update(folder, errors=dict(errors), current_paper=None,
                        failed_paper={**paper, "phase": step, "reason": errors[step]})
            else:
                _update(folder, errors=dict(errors))
            return None

    snapshot = review_folder / "pubmed.json"
    progress("PubMed", 0, 0)
    if not snapshot.exists():
        attempt("PubMed", lambda: pubmed_review.run(store, review_id, progress=partial(progress, "PubMed")))
        if _read_job(folder)["status"] == "stopping":
            raise _StopRequested

    # Species, strain and comparison are intentionally omitted from discovery terms so
    # an animal question can also find human trials and GEO deposits.
    fields = project["question_structured"]
    terms = " AND ".join(dict.fromkeys(s for s in (fields["exposure"], fields["outcomes"]) if s))
    terms = terms or project["query"]

    def trials():
        result = trial_results.find_trials(store, review_id, terms=terms)
        return {"terms": result["terms"], "matches": result["trials"]}

    def catalog():
        matches = datasources.suggest(project["question"], use_ai=False)["matches"]
        return {"terms": project["question"], "matches": matches}

    for key, step, search in (("trials", "ClinicalTrials.gov", trials), ("geo", "GEO", lambda: geo_search.search(terms)),
                              ("openml", "OpenML", catalog)):
        progress(step, 0, 1)
        if key not in sources:
            result = attempt(step, search)
            if result is not None:
                sources[key] = {**result, "searched_at": utc_now()}
                write_json(source_path, sources)
        progress(step, 1, 1)

    if not snapshot.exists():
        return errors
    search = read_json(snapshot)
    records = search["records"]
    attempt("Screening", lambda: screening.run(store, review_id, progress=partial(progress, "Screening"),
                                                before_record=partial(working_on, "Screening"),
                                                summarize=False, ask=openai_review.ask, by=openai_review.by,
                                                is_author=openai_review.is_author, species=fields["species"],
                                                concepts={key: fields[key] for key in ("exposure", "outcomes")}))
    decisions_path = review_folder / "screening.json"
    screened = read_json(decisions_path) if decisions_path.exists() else {}
    decisions = screened.get("decisions", {}) if screened.get("query") == search["query"] else {}
    valid = {r["pmid"]: decisions[r["pmid"]] for r in records
             if decisions.get(r["pmid"], {}).get("digest") == r["digest"]
             and screening.is_decision(decisions[r["pmid"]], openai_review.is_author)}
    if len(valid) < len(records):
        errors.setdefault("Screening", screened.get("screening_notice") or
                          "Some PubMed records still need a valid screening decision. Resume to retry.")
    included = [r for r in records if valid.get(r["pmid"], {}).get("status") == "included"]
    saved = {row["pmid"]: row for row in evidence.load_rows(folder)}
    pending = [r for r in included if saved.get(r["pmid"], {}).get("digest") != r["digest"]
               or not evidence.usable(saved[r["pmid"]])]
    total = len(included)
    checked = total - len(pending)
    progress("Extraction", checked, total)
    if shared_stop and pending:
        evidence.prepare_manual(folder, pending)
        errors["Extraction"] = shared_stop
        _update(folder, extraction_pause=shared_stop, errors=dict(errors))
        return errors
    for index, record in enumerate(pending):
        working_on("Extraction", record)
        result = evidence.extract_record(record, on_retry=lambda reason: _update(
            folder, message="Retrying the AI extraction. " + reason))
        row = evidence.save_record(folder, result)
        if not evidence.usable(row):
            errors["Extraction"] = (f"One or more included papers need review. PMID {record['pmid']}: "
                                    f"{row.get('reason', 'Check this extraction and resume.')}")
        if result.get("extraction_scope") == "run" and (not evidence.usable(row) or index + 1 < len(pending)):
            pause = result.get("extraction_notice") or result["reason"]
            errors["Extraction"] = pause
            evidence.prepare_manual(folder, pending[index + 1:])
            _update(folder, extraction_pause=pause, errors=dict(errors))
            progress("Extraction", checked + 1, total)
            break
        checked += 1
        progress("Extraction", checked, total)
    return errors
