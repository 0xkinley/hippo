"""Durable, independently started operations for the gated Know workflow."""

import os
from contextlib import ExitStack, contextmanager
from functools import partial

from . import ai_gateway, evidence, hosting, lifecycle, openai_review, screening
from .public_errors import validation_message
from .storage import file_lock, read_json, utc_now, write_json


KINDS = ("discovery", "screening", "extraction")
ACTIVE = {"running", "stopping"}
FLAG = "EVOLAB_KNOW_DISCOVERY"
_DEFAULT = {kind: {"status": "idle", "message": message, "done": 0, "total": 0}
            for kind, message in (
                ("discovery", "Search the literature with your confirmed research question."),
                ("screening", "Choose which papers to screen."),
                ("extraction", "Choose papers for evidence extraction."),
            )}


class _Stop(Exception):
    pass


def pilot_enabled():
    return os.getenv(FLAG) == "1"


def started(folder):
    return (folder / "know-discovery.json").is_file()


def enabled(store, project):
    folder = lifecycle.evidence_dir(store, project)
    return started(folder) or (pilot_enabled() and not (folder / "know-job.json").is_file())


def _read(path, default=None):
    try:
        return read_json(path)
    except FileNotFoundError:
        return default


def _path(folder, kind):
    return folder / f"know-{kind}.json"


def _state(folder, kind):
    return _read(_path(folder, kind), dict(_DEFAULT[kind]))


def _update(folder, kind, **changes):
    with file_lock(folder / "know-operations.lock", blocking=True):
        updated = {**_state(folder, kind), **changes, "updated": utc_now()}
        write_json(_path(folder, kind), updated)
        return updated


def _active_state(folder, kind):
    state = _state(folder, kind)
    if state["status"] in ACTIVE:
        try:
            with file_lock(folder / "know-worker.lock"):
                if _state(folder, kind)["status"] in ACTIVE:
                    return _update(folder, kind, status="stopped", current_paper=None,
                                   message="The server stopped. Resume from the saved work.")
                return _state(folder, kind)
        except BlockingIOError:
            pass
    return state


def _review_started(folder):
    return any(_path(folder, kind).is_file() for kind in KINDS[1:])


def _results(folder):
    return _read(folder / "know-discovery" / "candidates.json")


def _review_folder(store, project):
    return store.root / "review-plans" / (project.get("review_id") or "unconfirmed")


def _publications(store, project):
    review = _review_folder(store, project)
    snapshot = _read(review / "pubmed.json", {})
    decisions = _read(review / "screening.json", {})
    records = {row["pmid"]: row for row in snapshot.get("records", [])}
    saved = decisions.get("decisions", {}) if decisions.get("query") == snapshot.get("query") else {}
    eligible = {pid: decision for pid, decision in saved.items()
                if pid in records and decision.get("digest") == records[pid]["digest"]
                and screening.is_decision(decision, openai_review.is_author)}
    return records, eligible


def _verified(folder, records, decisions):
    return {row["pmid"] for row in evidence.load_rows(folder)
            if decisions.get(row["pmid"], {}).get("status") == "included"
            and records[row["pmid"]]["digest"] == row["digest"] and evidence.usable(row)}


def _screened(decisions):
    return {pid for pid, row in decisions.items() if not row.get("selection_only")}


def _public_paper(paper, discoveries, records):
    identifier = paper.get("pmid") or paper["id"]
    abstract = paper.get("abstract") or []
    excerpt = " ".join(abstract) if isinstance(abstract, list) else abstract
    source = records.get(identifier, paper)
    publication_types = source.get("types") or []
    links = []
    for relation, pmid in source.get("notices", []):
        if (relation not in ("UpdateIn", "UpdateOf") or not isinstance(pmid, str)
                or not pmid.isascii() or not pmid.isdecimal() or pmid == identifier):
            continue
        linked_types = records.get(pmid, {}).get("types") or []
        if relation == "UpdateIn":
            published = "Preprint" in publication_types and linked_types and "Preprint" not in linked_types
            label = "Published version" if published else "Newer version"
        else:
            label = "Preprint version" if "Preprint" in linked_types else "Earlier version"
        link = {"pmid": pmid, "label": label}
        if link not in links:
            links.append(link)
    return {"id": identifier, "pmid": identifier, "title": paper.get("title", ""),
            "journal": paper.get("journal", ""), "date": paper.get("date", ""),
            "abstract_snippet": excerpt[:650], "record_available": bool(paper.get("title")),
            "discoveries": discoveries, "version_links": links}


def discovery_page(store, project, *, page=1, page_size=10, view=None):
    if type(page) is not int or not 1 <= page <= 100:
        raise ValueError("Choose a valid results page.")
    if type(page_size) is not int or page_size not in (10, 20):
        raise ValueError("Show 10 or 20 papers per page.")
    if view not in (None, "initial", "ranked"):
        raise ValueError("Choose the initial or ranked results.")
    folder = lifecycle.evidence_dir(store, project)
    state = _active_state(folder, "discovery")
    final, records = None, {}
    if started(folder):
        with file_lock(_review_folder(store, project) / "pubmed.lock", blocking=True, shared=True):
            final = _results(folder)
            if final:
                records, _ = _publications(store, project)
    initial = state.get("first_page", [])
    view = view or ("ranked" if final else "initial")
    offset = (page - 1) * page_size
    if final and view == "ranked":
        order = final["ranked_ids"]
        papers = [_public_paper(records.get(pid, {"id": pid}), final["discoveries"].get(pid, []), records)
                  for pid in order[offset:offset + page_size]]
        total = len(order)
    else:
        view = "initial"
        discoveries = (final or {}).get("discoveries", {})
        papers = []
        for paper in initial[offset:offset + page_size]:
            pid = paper.get("id") or paper["pmid"]
            papers.append(_public_paper(paper, discoveries.get(pid, []), records))
        total = len(initial)
    queries = [{key: route.get(key) for key in ("query", "status", "reported_count", "capped", "strategy_source")}
               for route in (final or {}).get("queries", [])]
    capped = any(row.get("capped") for row in queries)
    return {"status": state["status"], "search_id": project.get("review_id"), "message": state["message"],
            "title_only": state.get("title_only", False), "view": view, "ranked_ready": final is not None,
            "papers": papers, "page": page, "page_size": page_size, "total": total,
            "total_pages": (total + page_size - 1) // page_size, "queries": queries,
            "outcome": (final or {}).get("outcome"), "provider_capped": capped,
            "used_lexical_fallback": (final or {}).get("used_lexical_fallback", False),
            "limitations": (final or {}).get("limitations", []), "assessment": (final or {}).get("assessment", {}),
            "can_resume": state["status"] in {"stopped", "needs attention"} and not _review_started(folder)}


def review_status(store, project, kind):
    folder = lifecycle.evidence_dir(store, project)
    state = _active_state(folder, kind)
    records, decisions = _publications(store, project)
    verified = _verified(folder, records, decisions)
    counts = {label: sum(row["status"] == label for row in decisions.values())
              for label in screening.STATUSES}
    screened = _screened(decisions)
    counts.update(screened=len(screened), verified=len(verified),
                  researcher_selected=sum(row.get("producer") in {screening.MANUAL, screening.RESEARCHER_PRODUCER}
                                          for row in decisions.values()))
    identifiers = state.get("paper_ids", [])
    outstanding = set(identifiers) - (verified if kind == "extraction" else screened)
    done = len(identifiers) - len(outstanding)
    issues = {item["pmid"]: item for item in state.get("issues", []) if item["pmid"] in outstanding}
    manual = set()
    if kind == "screening":
        saved = _read(_review_folder(store, project) / "screening.json", {})
        if saved.get("query") == project.get("query"):
            for pid in identifiers:
                if (pid in outstanding and pid in records
                        and (reason := screening.pending_reason(saved, pid, records[pid]["digest"]))):
                    manual.add(pid)
                    issues[pid] = {"pmid": pid, "title": records[pid]["title"], "reason": reason, "manual_review": True}
    status = state["status"]
    message = state["message"]
    if status == "done" and outstanding:
        status, message = "needs attention", "The saved review changed. Resume to check the affected papers."
    if status in {"stopped", "needs attention"}:
        if kind == "screening" and identifiers and not outstanding:
            status, message = "done", f"Screening complete for {len(identifiers)} papers in this review scope."
        elif manual:
            if outstanding == manual:
                message = "The remaining papers need manual screening. Saved decisions are ready."
            else:
                message = "You can resume the unfinished AI screening and decide the flagged papers manually."
    return {"status": status, "search_id": project.get("review_id"), "message": message,
            "scope": state.get("scope"), "mode": state.get("mode"), "done": done, "total": len(identifiers),
            "counts": counts, "issues": list(issues.values()), "current_paper": state.get("current_paper"),
            "frame_ready": bool(verified) and coverage(store, project) is not None,
            "can_resume": status in {"stopped", "needs attention"} and bool(outstanding - manual)}


def coverage(store, project):
    """Describe only current verified evidence and the scope that produced it."""
    folder = lifecycle.evidence_dir(store, project)
    if any(_active_state(folder, kind)["status"] in ACTIVE for kind in KINDS):
        return None
    result = _results(folder)
    if not result:
        return None
    records, decisions = _publications(store, project)
    verified = _verified(folder, records, decisions)
    if not verified:
        return None
    included = sum(row["status"] == "included" for row in decisions.values())
    discovered = len(result["ranked_ids"])
    plan = _state(folder, "screening")
    screened = _screened(decisions)
    comprehensive = ((plan.get("comprehensive_completed", False) or plan.get("scope") == "all")
                     and discovered == len(screened)
                     and _state(folder, "discovery")["status"] == "done")
    return {"verified": len(verified), "included": included, "discovered": discovered,
            "screened": len(screened), "review_scope": "comprehensive" if comprehensive else "exploratory",
            "provider_capped": any(row.get("capped") for row in result["queries"])}


def evidence_status(store, project):
    """Expose scoped evidence to existing consumers without calling discovery a completed review."""
    folder = lifecycle.evidence_dir(store, project)
    data = coverage(store, project)
    discovery = _active_state(folder, "discovery")
    active = discovery["status"] in ACTIVE or any(_active_state(folder, kind)["status"] in ACTIVE for kind in KINDS[1:])
    if not data:
        return {"status": "idle" if discovery["status"] == "idle" else "stopped",
                "message": discovery["message"], "review_id": project.get("review_id"), "operation_active": active}
    label = "Comprehensive review of the retrieved pool" if data["review_scope"] == "comprehensive" else "Exploratory review"
    message = (f"{label}. Evidence verified for {data['verified']} of {data['included']} included papers. "
               f"{data['screened']} of {data['discovered']} retrieved papers have eligibility decisions.")
    complete = data["review_scope"] == "comprehensive" and data["verified"] == data["included"]
    return {"status": "done" if complete else "needs attention", "message": message, "coverage": data,
            "review_id": project.get("review_id"), "operation_active": active,
            "updated": _state(folder, "extraction").get("updated")}


def _selected(payload, available):
    identifiers = payload.get("paper_ids")
    if (not isinstance(identifiers, list) or not 1 <= len(identifiers) <= 400
            or any(not isinstance(pid, str) or pid not in available for pid in identifiers)
            or len(identifiers) != len(set(identifiers))):
        raise ValueError("Select distinct, available papers from the current discovery results.")
    return identifiers


def _screening_plan(payload, result, records):
    scope = payload.get("scope")
    mode = payload.get("mode", "comprehensive" if scope == "all" else "exploratory")
    if (scope, mode) not in {("all", "comprehensive"), ("selected", "exploratory"), ("ranked", "exploratory")}:
        raise ValueError("A comprehensive review must screen all retrieved candidates.")
    identifiers = result["ranked_ids"]
    if scope == "selected":
        identifiers = _selected(payload, records)
    elif scope == "ranked":
        limit = payload.get("limit", 20)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Choose between 1 and 100 ranked papers.")
        identifiers = [pid for pid in identifiers if pid in records][:limit]
    if not identifiers:
        raise ValueError("This search has no papers in the requested screening scope.")
    return {"paper_ids": identifiers, "scope": scope, "mode": mode}


def _extraction_plan(payload, records, decisions):
    scope = payload.get("scope")
    use_full_text = payload.get("full_text", True)
    if type(use_full_text) is not bool or scope not in ("selected", "included"):
        raise ValueError("Choose selected papers or the papers included in the review.")
    identifiers = (_selected(payload, records) if scope == "selected" else
                   [pid for pid in records if decisions.get(pid, {}).get("status") == "included"])
    if not identifiers:
        raise ValueError("Select papers or include them in screening before extracting evidence.")
    return {"paper_ids": identifiers, "scope": scope, "full_text": use_full_text}


def prepare_version(store, identifier, payload):
    """Save Ask's next version without queuing discovery or review."""
    with file_lock(lifecycle.project_dir(store, identifier) / "project.lock", blocking=True):
        project = lifecycle.load(store, identifier)
        folder = lifecycle.evidence_dir(store, project)
        with file_lock(folder / "know-worker.lock"):
            prior = started(folder) or (folder / "know-job.json").is_file()
            return lifecycle.save_search(store, project, payload, rerun=prior)


def start(store, identifier, kind, payload, *, resume=False):
    from . import journey_history

    project_dir = lifecycle.project_dir(store, identifier)
    owner = ExitStack()
    try:
        with file_lock(project_dir / "project.lock", blocking=True):
            project = lifecycle.load(store, identifier)
            if not project.get("confirmed_at") or not project.get("review_id"):
                raise ValueError("Confirm the question in Ask before starting this operation.")
            if "search_id" in payload and payload["search_id"] != project["review_id"]:
                raise ValueError("The search changed. Reopen Know to continue with the current version.")
            if not enabled(store, project):
                raise FileNotFoundError("Know discovery is unavailable for this search version.")
            folder = lifecycle.evidence_dir(store, project)
            try:
                owner.enter_context(file_lock(folder / "know-worker.lock"))
            except BlockingIOError as error:
                raise ValueError("Another Know operation is running. Pause it or wait for it to finish.") from error
            for prior in KINDS:
                if _state(folder, prior)["status"] in ACTIVE:
                    _update(folder, prior, status="stopped", current_paper=None, message="Resume from the saved work.")
            previous = _state(folder, kind)
            if kind == "discovery":
                title_only = payload.get("title_only", False)
                if type(title_only) is not bool:
                    raise ValueError("Choose title and abstract search or title-only search.")
                if not resume and previous["status"] != "idle":
                    if previous.get("title_only") != title_only:
                        raise ValueError("Create a new Ask search version to change the search scope.")
                    owner.close()
                    return discovery_page(store, project)
                if resume and _review_started(folder):
                    raise ValueError("This discovery snapshot is in use by a review. Start a new Ask version to search again.")
                plan = {"title_only": previous["title_only"] if resume and "title_only" in previous else title_only}
                resumable = previous["status"] in {"stopped", "needs attention"}
            else:
                final = _results(folder)
                if final is None or payload.get("search_id") != project["review_id"]:
                    raise ValueError("Open the current ranked discovery results before starting this operation.")
                records, decisions = _publications(store, project)
                plan = (previous if resume else _screening_plan(payload, final, records) if kind == "screening"
                        else _extraction_plan(payload, records, decisions))
                if kind == "screening" and plan.get("scope") == "all" and _state(folder, "discovery")["status"] != "done":
                    raise ValueError("Finish discovery before starting a comprehensive review of the retrieved pool.")
                resumable = resume and review_status(store, project, kind)["can_resume"]
            if resume and not resumable:
                raise ValueError("There is no paused work to resume.")
            if kind != "discovery":
                journey_history.archive(store, project)
            state = _update(folder, kind, **{
                **plan, "status": "running", "message": f"Starting {kind}.", "issues": [],
                "current_paper": None, "search_id": project["review_id"],
            })
        hosting.start_worker(store, _worker, store, project, folder, kind, state, owner,
                             name=f"know-{kind}-{identifier}")
    except BaseException:
        owner.close()
        raise
    return (discovery_page(store, project) if kind == "discovery" else review_status(store, project, kind))


def stop(store, project, kind):
    folder = lifecycle.evidence_dir(store, project)
    with file_lock(folder / "know-operations.lock", blocking=True):
        state = _state(folder, kind)
        if state["status"] == "running":
            write_json(_path(folder, kind), {**state, "status": "stopping", "updated": utc_now(),
                                             "message": "Stopping after the current source request or paper."})
    return discovery_page(store, project) if kind == "discovery" else review_status(store, project, kind)


def _collect_discovery(store, project, folder, state, check_stop):
    from . import know_discovery

    checkpoint = folder / "know-discovery"

    def publish(event):
        check_stop()
        if event["kind"] == "first_page" and not _state(folder, "discovery").get("first_page"):
            _update(folder, "discovery", first_page=event["papers"],
                    message="Initial results are available. Scientific ranking is in progress.")

    result = know_discovery.collect(project["question"], project["question_structured"],
                                    title_only=state["title_only"], checkpoint=checkpoint,
                                    publish=publish, check_stop=check_stop)
    records = result.pop("records")
    ranked = result["ranked_ids"]
    if len(ranked) != len(set(ranked)) or not records.keys() <= set(ranked):
        raise ValueError("The discovery receipt contains inconsistent candidate identifiers.")
    review = _review_folder(store, project)
    with file_lock(review / "pubmed.lock", blocking=True):
        write_json(review / "pubmed.json", {"query": project["query"], "searched_at": utc_now(),
                                            "translation": "", "discovery_id": project["review_id"],
                                            "records": [records[pid] for pid in ranked if pid in records]})
        write_json(checkpoint / "candidates.json", result)
    incomplete = (result["outcome"] == "undetermined" or len(records) != len(ranked)
                  or any(row["status"] != "complete" for row in result["queries"]))
    if incomplete:
        return "needs attention", "Some PubMed results are unavailable. Resume discovery to retry the failed requests."
    if not ranked:
        return "done", "PubMed returned no matches for the executed strategies."
    return "done", f"Discovery complete. {len(ranked)} distinct papers are available to browse."


def _screen_scope(store, project, folder, state, check_stop, issue):
    records, _ = _publications(store, project)
    chosen = state["paper_ids"]
    available = [pid for pid in chosen if pid in records]
    for pid in set(chosen) - records.keys():
        issue({"pmid": pid}, "PubMed metadata is unavailable for this paper.")
    fields = project["question_structured"]
    consecutive = 0

    def progress(done, total):
        nonlocal consecutive
        consecutive = 0
        check_stop()
        _update(folder, "screening", done=done, current_paper=None,
                message=f"Recorded {done} eligibility decisions in this review scope.")

    def on_failure(paper, message, *, manual_review=False):
        nonlocal consecutive
        issue(paper, message, manual_review=manual_review)
        check_stop()
        if manual_review:
            return
        consecutive += 1
        if consecutive >= 3:
            raise ValueError("Several papers could not be screened. Resume to retry the remaining papers.")

    if available:
        screening.run(store, project["review_id"], summarize=False, ask=openai_review.ask, by=openai_review.by,
                      is_author=openai_review.is_author, species=fields["species"],
                      concepts={key: fields[key] for key in ("exposure", "outcomes")},
                      paper_ids=available, progress=progress, before_record=lambda _: check_stop(),
                      on_failure=on_failure)
    _, decisions = _publications(store, project)
    if not set(chosen) <= _screened(decisions):
        return "needs attention", "Some papers still need eligibility decisions. Saved decisions are available."
    if state["scope"] == "all":
        _update(folder, "screening", comprehensive_completed=True)
    return "done", f"Screening complete for {len(chosen)} papers in this review scope."


def _include_selection(store, project, folder, paper, decision):
    pid, digest = paper["pmid"], paper["digest"]
    if not decision:
        screening.manual_decision(store, project["review_id"], pid, digest=digest,
                                  status="included", previous_status="pending", evidence_selection=True)
        evidence.prepare_manual(folder, [paper])
    elif decision["status"] != "included":
        screening.set_inclusion(store, project["review_id"], pid, digest=digest, include=True,
                                note="The researcher selected this paper for evidence extraction.")


def _extract_scope(store, project, folder, state, check_stop, issue):
    records, decisions = _publications(store, project)
    verified = _verified(folder, records, decisions)
    chosen = state["paper_ids"]
    for pid in chosen:
        check_stop()
        if pid in verified:
            continue
        paper = records.get(pid)
        if paper is None:
            issue({"pmid": pid}, "The selected publication record is unavailable.")
            continue
        if state["scope"] == "selected":
            _include_selection(store, project, folder, paper, decisions.get(pid))
        elif decisions.get(pid, {}).get("status") != "included":
            issue(paper, "The paper is no longer included in the review.")
            continue
        _update(folder, "extraction", current_paper={"pmid": pid, "title": paper["title"]})
        row = evidence.extract_record(paper)
        if (state.get("full_text") and not evidence.usable(row)
                and not (row.get("extraction_scope") == "run" or row.get("ai_refusal"))):
            check_stop()
            row = evidence.recover_from_full_text(store, project, paper, row)
        row = evidence.save_record(folder, row)
        if evidence.usable(row):
            verified.add(pid)
        else:
            issue(paper, row.get("reason", "This evidence could not be verified."))
        check_stop()
        if row.get("extraction_scope") == "run":
            return "needs attention", row.get("extraction_notice", row.get("reason", "Resume to extract the remaining papers."))
    if not set(chosen) <= verified:
        return "needs attention", "Some selected extractions need review. Verified evidence is available."
    return "done", f"Verified evidence is available for the {len(chosen)} papers in this extraction."


def _worker(store, project, folder, kind, state, owner):
    def check_stop():
        if _state(folder, kind)["status"] == "stopping":
            raise _Stop

    @contextmanager
    def wait_for_rate(window):
        _update(folder, kind, message=window.status().get("rate_limit_message", "Waiting for AI capacity."))
        yield check_stop

    issues = []

    def issue(paper, reason, *, manual_review=False):
        item = {"pmid": paper["pmid"], "title": paper.get("title", ""), "reason": reason}
        if manual_review:
            item["manual_review"] = True
        issues.append(item)
        _update(folder, kind, issues=issues)

    handlers = {"discovery": partial(_collect_discovery, store, project, folder, state, check_stop),
                "screening": partial(_screen_scope, store, project, folder, state, check_stop, issue),
                "extraction": partial(_extract_scope, store, project, folder, state, check_stop, issue)}
    try:
        with ai_gateway.background_rate_wait(wait_for_rate):
            status, message = handlers[kind]()
    except _Stop:
        status, message = "stopped", "Paused. Saved work is available to resume."
    except Exception as error:
        status, message = "needs attention", validation_message(error, f"{kind.capitalize()} could not finish. Resume to retry.")
    finally:
        try:
            _update(folder, kind, status=status, message=message, current_paper=None)
        finally:
            owner.close()
