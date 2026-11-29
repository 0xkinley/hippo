"""Describe Know's saved checkpoints and the request its worker is currently making."""

from functools import lru_cache

from . import evidence, openai_review, screening
from .storage import read_json

SOURCES = {"ClinicalTrials.gov": ("trials", "trial with posted results", "trials with posted results"),
           "GEO": ("geo", "GEO series", "GEO series"), "OpenML": ("openml", "catalog match", "catalog matches")}
_SUPPLEMENTARY = {"ClinicalTrials.gov", "GEO"}
PHASES = {"PubMed": (0, 10), "ClinicalTrials.gov": (10, 15), "GEO": (15, 20),
          "OpenML": (20, 25), "Screening": (25, 75), "Extraction": (75, 99)}


def percent(step, done, total):
    low, high = PHASES[step]
    return round(low + (high - low) * done / total) if total else low


def _phase(name, state, detail, done=None, total=None, failed=0, issues=()):
    return {"name": name, "state": state, "detail": detail, "done": done, "total": total,
            "failed": failed, "issues": list(issues)}


def _read(path):
    return read_json(path) if path.is_file() else {}


def _stamp(path):
    try:
        stat = path.stat()
        return stat.st_ino, stat.st_mtime_ns, stat.st_size
    except FileNotFoundError:
        return None


@lru_cache(maxsize=8)
def _paper_index(path, stamp):
    snapshot = _read(path)
    papers = {r["pmid"]: (r["title"], r["digest"]) for r in snapshot.get("records", [])}
    return snapshot.get("query"), papers


@lru_cache(maxsize=8)
def _saved_counts(search_path, sources_path, screen_path, evidence_path, stamps):
    # Cache only the counts and actionable issues. A paper checkpoint atomically replaces
    # one of these files and invalidates this entry, including after a researcher edit.
    query, records = _paper_index(search_path, stamps[0])
    screen = _read(screen_path)
    decisions = screen.get("decisions", {}) if screen.get("query") == query else {}
    matching = {pmid: row for pmid, row in decisions.items()
                if pmid in records and row.get("digest") == records[pmid][1]}
    valid = {pmid: row for pmid, row in matching.items() if screening.is_decision(row, openai_review.is_author)}
    partials = screen.get("screening_in_progress", {}) if screen.get("query") == query else {}
    screening_issues = [{"pmid": pmid, "title": records[pmid][0], "reason": reason}
                        for pmid in partials if pmid in records and pmid not in valid
                        and (reason := screening.pending_reason(screen, pmid, records[pmid][1]))]
    included = {pmid for pmid, row in valid.items() if row["status"] == "included"}
    sources = {name: len(data["matches"]) for name, data in _read(sources_path).items()}
    rows = [row for row in _read(evidence_path).get("rows", [])
            if row["pmid"] in records and row.get("digest") == records[row["pmid"]][1]]
    stale = set(matching) - set(valid)
    visible = included | stale
    accepted = sum(row["pmid"] in included and evidence.usable(row) for row in rows)
    issues = [{"pmid": row["pmid"], "title": records[row["pmid"]][0],
               "reason": row.get("reason") or "The saved extraction needs a current provenance check."}
              for row in rows if row["pmid"] in visible and not row.get("awaiting_manual") and
              (row["status"] == "needs attention" or (row["pmid"] in included and not evidence.usable(row)))]
    previous = [row for row in rows if row["pmid"] in stale and not row.get("awaiting_manual")]
    return {"records": len(records) if query is not None else None, "sources": sources, "screened": len(valid),
            "stale": len(stale), "screening_issues": screening_issues, "included": len(included),
            "excluded": sum(row["status"] == "excluded" for row in valid.values()),
            "uncertain": sum(row["status"] == "uncertain" for row in valid.values()),
            "extracted": accepted, "attempted": sum(row["pmid"] in included and not row.get("awaiting_manual") for row in rows),
            "issues": issues, "awaiting": sum(row["pmid"] in included and bool(row.get("awaiting_manual")) for row in rows),
            "previous": len(previous),
            "previous_saved": sum(row["status"] in ("extracted", "checked") for row in previous)}


def saved_counts(folder, review):
    paths = (review / "pubmed.json", folder / "know-sources.json", review / "screening.json", folder / "evidence.json")
    return _saved_counts(*paths, tuple(_stamp(path) for path in paths))


def _partial_frame_coverage(state, counts, phases):
    """Use verified papers when only extraction review or an optional source still needs attention."""
    errors = set(state.get("errors", {}))
    missing_sources = errors & _SUPPLEMENTARY
    if (state["status"] != "needs attention" or state.get("screening_version") != screening.VERSION
            or not errors or errors - _SUPPLEMENTARY - {"Extraction"}
            or state.get("extraction_pause")
            or any(phase["state"] != "done" for phase in phases
                   if phase["name"] not in missing_sources | {"Extraction"})):
        return None
    verified, included = counts["extracted"], counts["included"]
    if (counts["attempted"] != included or counts["awaiting"] or not 0 < verified <= included
            or (verified < included) != ("Extraction" in errors)):
        return None
    coverage = {"verified": verified, "included": included}
    if missing_sources:
        coverage["unavailable_sources"] = sorted(missing_sources)
    return coverage


def reconcile(job, counts):
    """Reconcile terminal job status with the current screening and extraction checkpoints."""
    errors = dict(job.get("errors", {}))
    errors.pop("Extraction", None)
    if counts["records"] == counts["screened"]:
        errors.pop("Screening", None)
    elif counts["screening_issues"] and len(counts["screening_issues"]) + counts["screened"] == counts["records"]:
        errors["Screening"] = screening.SCREENING_HOLD_NOTICE
    saved, total = counts["extracted"], counts["included"]
    pause = job.get("extraction_pause") if saved < total else None
    if pause or counts["issues"]:
        errors["Extraction"] = pause or "Review the papers with unsuccessful extractions, then resume."
    ready = (counts["records"] == counts["screened"]
             and all(key in counts["sources"] for key, _, _ in SOURCES.values()))
    if errors:
        status = "needs attention"
        message = "Work saved. Resume to retry " + ", ".join(errors) + "."
    elif ready and saved == total:
        status = "done"
        message = f"Screened {counts['screened']} literature records. Included {total} and extracted evidence from {saved}."
    elif ready:
        status = "stopped"
        pending = total - saved
        message = (f"{pending} included {'paper is' if pending == 1 else 'papers are'} awaiting extraction. "
                   "Resume to extract the pending evidence.")
    else:
        status = "stopped"
        message = "Work saved. Resume the unfinished evidence search."
    step = "Complete" if status == "done" else ("Extraction" if ready else job["step"])
    progress = percent("Extraction", saved, total) if ready else min(job.get("percent", 0), 99)
    return {"status": status, "step": step, "message": message, "errors": errors, "extraction_pause": pause,
            "done": saved if ready else job.get("done", 0), "total": total if ready else job.get("total", 0),
            "percent": 100 if status == "done" else progress,
            "eta_minutes": 0 if status == "done" else None, "current_paper": None}


def describe(folder, review, job):
    counts = saved_counts(folder, review)
    # A process can exit between saving a screening edit and refreshing the job summary.
    if job["status"] == "done" and counts["records"] is not None and (
            counts["screened"] < counts["records"] or job.get("total") != counts["included"] or counts["extracted"] < counts["included"]):
        job = {**job, **reconcile(job, counts)}
    elif (job["status"] == "needs attention" and "Extraction" in job.get("errors", {}) and not counts["issues"]
          and counts["records"] is not None and counts["extracted"] == counts["included"]):
        job = {**job, **reconcile(job, counts)}
    n, screened, included = counts["records"], counts["screened"], counts["included"]
    issues, extracted = counts["issues"], counts["extracted"]
    errors = job.get("errors", {})
    active = job["status"] in ("running", "stopping")
    phases = []

    def report(name, done=None, total=None, complete=False, detail="", blocked="", failures=()):
        phase_errors = list(failures)
        reason = errors.get(name)
        if reason and job.get("failed_paper", {}).get("phase") == name:
            paper = job["failed_paper"]
            if not any(issue["pmid"] == paper["pmid"] for issue in phase_errors):
                phase_errors.append({k: paper[k] for k in ("pmid", "title", "reason")})
        if name == job["step"] and active:
            state = "running"
            detail = detail or job.get("message")
        elif reason or phase_errors or (name == "Screening" and counts["stale"]):
            state = "needs attention"
            if reason and not detail:
                detail = reason
        elif complete:
            state = "done"
        elif name == job["step"] and job["status"] == "stopped":
            state = "stopped"
        elif blocked:
            state = "blocked"
            detail = detail or blocked
        elif name == job["step"] and "Job" in errors:
            state = "needs attention"
        else:
            state = "pending"
        phases.append(_phase(name, state, detail or "Waiting to start.", done, total,
                             len(phase_errors) or int(bool(reason)), phase_errors))

    if n is not None:
        report("PubMed", n, n, True, f"Saved {n} PubMed {'record' if n == 1 else 'records'}.")
    elif job["step"] == "PubMed" and active and job.get("total"):
        report("PubMed", job["done"], job["total"], detail=f"Retrieved {job['done']} of {job['total']} PubMed records.")
    else:
        report("PubMed")
    for name, (key, singular, plural) in SOURCES.items():
        matches = counts["sources"].get(key)
        if matches is None:
            report(name)
        else:
            report(name, complete=True, detail=f"Returned {matches} {singular if matches == 1 else plural}.")
    pending_search = "Waiting for PubMed records." if n is None else ""
    details = (f"Screened {screened} of {n}. Included {included}, excluded {counts['excluded']} "
               f"and flagged {counts['uncertain']} for full text.") if n is not None else pending_search
    if counts["stale"]:
        if counts["stale"] == n:
            details = f"All {n} papers have earlier screening decisions." if n != 1 else "The paper has an earlier screening decision."
        else:
            details += f" The current eligibility check must revisit {counts['stale']} earlier " + (
                "decision." if counts["stale"] == 1 else "decisions.")
        if not active:
            details += " Resume to check them against the current criteria." if counts["stale"] > 1 else (
                " Resume to check it against the current criteria.")
    report("Screening", screened if n is not None else None, n, screened == n, details,
           pending_search if "PubMed" in errors else "", counts["screening_issues"])
    if counts["previous"]:
        paper = "paper" if counts["previous"] == 1 else "papers"
        details = f"The earlier run attempted extraction for {counts['previous']} {paper}. "
        details += ("One extraction was saved under the earlier rules." if counts["previous_saved"] == 1 else
                    f"{counts['previous_saved']} extractions were saved under the earlier rules.")
        if included:
            details += f" The current run has {extracted} validated out of {included} eligible."
    elif included:
        noun = "paper" if included == 1 else "papers"
        details = f"Attempted extraction for {counts['attempted']} of {included} included {noun}. Validated and saved {extracted}."
    elif n is not None and screened == n:
        details = "There are no included papers to extract. Review the saved screening decisions."
    else:
        details = ""
    if issues:
        details += f" {len(issues)} {'paper needs' if len(issues) == 1 else 'papers need'} review."
    if counts["awaiting"]:
        details += (f" {counts['awaiting']} " + ("paper is" if counts["awaiting"] == 1 else "papers are")
                    + " awaiting a first extraction.")
    if job.get("extraction_pause") and extracted < included:
        details += " AI extraction paused. " + job["extraction_pause"]
    waiting = pending_search or ("Waiting for remaining screening decisions." if screened < (n or 0) else "")
    details = " ".join(filter(None, (details, waiting)))
    total_known = n is not None and (included or screened == n)
    blocked = waiting if ("PubMed" in errors or "Screening" in errors and extracted == included) else ""
    report("Extraction", extracted if total_known else None, included if total_known else None,
           n is not None and screened == n and extracted == included, details, blocked, issues)
    result = {**job, "phases": phases, "current_paper": job.get("current_paper") if active else None}
    if coverage := _partial_frame_coverage(job, counts, phases):
        result["coverage"] = coverage
    return result
