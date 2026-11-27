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
    project = lifecycle.load(store, identifier)
    folder = lifecycle.evidence_dir(store, project)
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
    project_folder = lifecycle.project_dir(store, identifier)
    owner = ExitStack()
    try:
        with file_lock(project_folder / "project.lock", blocking=True):
            project = lifecycle.load(store, identifier)
            if not project.get("confirmed_at") or not project.get("review_id"):
                raise ValueError("Confirm the question and search terms in Ask first.")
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
            state = _update(folder, status="running", step="Starting", message="Opening your saved search.",
                            screening_version=screening.VERSION, review_id=project["review_id"], errors={}, eta_minutes=None,
                            failed_paper={}, current_paper=None, rate_limit_until=None)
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


def set_inclusion(store, identifier, pmid, *, digest, include=None, note="", expected_review=None,
                  manual_status=None, previous_status=None):
    """Save a screening exception and reconcile the local queue without starting a search."""
    project = lifecycle.load(store, identifier)
    folder = lifecycle.evidence_dir(store, project)
    try:
        with file_lock(folder / "know-worker.lock"):
            review_id = project.get("review_id")
            if (expected_review is not None and expected_review != review_id) or lifecycle.load(store, identifier).get("review_id") != review_id:
                raise ValueError("This search is no longer active. Reopen Know to edit the current review.")
            if not project.get("confirmed_at") or not review_id:
                raise ValueError("Confirm the research question before editing screening decisions.")
            if manual_status is None:
                screening.set_inclusion(store, review_id, pmid, digest=digest, include=include, note=note)
            else:
                paper = screening.manual_decision(store, review_id, pmid, digest=digest, status=manual_status,
                                                  previous_status=previous_status)
                if manual_status == "included":
                    evidence.prepare_manual(folder, [paper])
            review = store.root / "review-plans" / review_id
            state = _read_job(folder)
            updates = know_progress.after_inclusion(state, know_progress.saved_counts(folder, review))
            if any(state.get(key) != value for key, value in updates.items()):
                state = _update(folder, **updates)
            stage = {"status": "in progress" if state["status"] == "stopped" else state["status"],
                     "summary": state["message"]}
            if project["stages"]["know"] != stage:
                lifecycle.update_stage(store, identifier, "know", stage)
            return know_progress.describe(folder, review, state)
    except BlockingIOError as exc:
        raise ValueError("Pause the active evidence search and wait for it to stop before changing screening decisions.") from exc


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
            errors, screened, included, extracted = _collect(store, project, folder)
        if errors:
            message = "Work saved. Resume to retry " + ", ".join(errors) + "."
            stage("needs attention", message)
            _update(folder, status="needs attention", errors=errors, message=message, eta_minutes=None)
        else:
            _update(folder, step="Finishing", current_paper=None, eta_minutes=None,
                    message="Saving the evidence-search summary to your project.")
            message = (f"Screened {screened} PubMed records. Included {included} "
                       f"and extracted evidence from {extracted}.")
            stage("done", message)
            _update(folder, status="done", step="Complete", message=message, percent=100, eta_minutes=0)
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

    def progress(step, done, total, *, allow_stop=True):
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
        if state["status"] == "stopping" and allow_stop:
            raise _StopRequested

    def working_on(step, record):
        paper = {"pmid": record["pmid"], "title": record["title"]}
        message = ("Checking the title and abstract against your eligibility criteria." if step == "Screening"
                   else "Extracting measurements with AI and checking them against the source passages.")
        state = _update(folder, current_paper=paper, message=message)
        if state["status"] == "stopping":
            raise _StopRequested

    def attempt(step, task):
        try:
            return task()
        except (OSError, ValueError, KeyError, TypeError) as error:
            errors[step] = validation_message(error, f"{step} could not finish. Resume to retry.")
            paper = _read_job(folder).get("current_paper")
            if step == "Screening" and paper:
                _update(folder, errors=dict(errors), current_paper=None,
                        failed_paper={**paper, "phase": step, "reason": errors[step]})
            else:
                _update(folder, errors=dict(errors))
            return None

    snapshot = review_folder / "pubmed.json"
    progress("PubMed", 0, 0)
    if not snapshot.exists():
        attempt("PubMed", lambda: pubmed_review.run(store, review_id, progress=partial(progress, "PubMed", allow_stop=False)))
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
        return errors, 0, 0, 0
    search = read_json(snapshot)
    records = search["records"]
    attempt("Screening", lambda: screening.run(store, review_id, progress=partial(progress, "Screening"),
                                                before_record=partial(working_on, "Screening"),
                                                summarize=False, ask=openai_review.ask, by=openai_review.by,
                                                is_author=openai_review.is_author, species=fields["species"]))
    decisions_path = review_folder / "screening.json"
    screened = read_json(decisions_path) if decisions_path.exists() else {}
    decisions = screened.get("decisions", {}) if screened.get("query") == search["query"] else {}
    valid = {r["pmid"]: decisions[r["pmid"]] for r in records
             if decisions.get(r["pmid"], {}).get("digest") == r["digest"]
             and screening.is_decision(decisions[r["pmid"]], openai_review.is_author)}
    if len(valid) < len(records):
        errors.setdefault("Screening", "Some PubMed records still need a valid screening decision. Resume to retry.")
    included = [r for r in records if valid.get(r["pmid"], {}).get("status") == "included"]
    saved = {row["pmid"]: row for row in evidence.load_rows(folder)}
    pending = [r for r in included if saved.get(r["pmid"], {}).get("digest") != r["digest"]
               or not evidence.usable(saved[r["pmid"]])]
    total = len(included)
    checked = total - len(pending)
    extracted = checked
    progress("Extraction", checked, total)
    for index, record in enumerate(pending):
        working_on("Extraction", record)
        row = evidence.extract_record(record, on_retry=lambda reason: _update(
            folder, message="Retrying the AI extraction after a source check failed. " + reason))
        row = evidence.save_record(folder, row)
        if evidence.usable(row):
            extracted += 1
        else:
            errors["Extraction"] = (f"One or more included papers need review. PMID {record['pmid']}: "
                                    f"{row.get('reason', 'Check this extraction and resume.')}")
        checked += 1
        progress("Extraction", checked, total)
        if row.get("ai_refusal") in {"off", "provider", "credentials", "daily_cap", "monthly_cap", "rate_cap"}:
            evidence.prepare_manual(folder, pending[index + 1:])
            break
    return errors, len(valid), total, extracted
