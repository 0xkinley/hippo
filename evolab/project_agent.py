"""Hippo's project suggestions and researcher-approved tool receipts."""

from . import design_workflow, evidence, lifecycle, study_types, virtual_mouse
from .storage import ALLOCATION_RECEIPTS, file_lock, read_json, utc_now, write_json


def _step(key, stage, label, reason, **details):
    return {"key": key, "stage": stage, "label": label, "reason": reason, "by": "hippo project rules", **details}


def _clinical_plan_step(project, page):
    plan = project.get("clinical_design", {})
    versions = plan.get("versions") or []
    design = _step("chart-design", "design", "Open Design",
                   "Define the chart-review groups and outcome. You can draft while the literature review continues.")
    expected = _step("chart-rates", "simulate", "Review published rates",
                     "Check the group, outcome and follow-up before linking a rate to your study.")
    collection = _step("chart-collection", "analyse", "Open data collection",
                       "Open the case form or download a spreadsheet for the locked protocol.")
    if page == "design":
        return collection if versions else expected
    if not versions:
        return (_step("continue-chart-design", "design", "Continue the chart-review protocol",
                      "Review the saved draft and lock the protocol when the definitions are ready.")
                if plan.get("draft") else design)
    if page == "know":
        return expected
    if page == "simulate":
        return collection
    runs = [run for run in project.get("clinical_runs", []) if run["fingerprint"] == versions[-1]["fingerprint"]]
    if runs and page != "write":
        observed = any(run["data_kind"] == "real" for run in runs)
        return _step("chart-manuscript", "write", "Draft the manuscript" if observed else "Open the practice manuscript",
                     "Start with the saved analysis and check the reporting details in Write.")
    if page == "analyse":
        return expected
    return collection


def _connected_clinical_step(store, project, page):
    from . import journey

    if page not in ("project", "design", "simulate", "analyse") or not (project.get("study_brief") or {}).get("versions"):
        return None
    connection = journey.present(store, project)
    handoffs = connection["handoffs"]
    design = connection["artifacts"].get("design")
    if not design:
        if page in ("simulate", "analyse"):
            return _step("chart-protocol-first", "design", "Open Design", "Lock the chart-review protocol to use this stage.")
        return None
    if not handoffs["design"]["ready"]:
        return _step("chart-review-protocol-source", "design" if page != "design" else None,
                     "Review the chart-review protocol", handoffs["design"]["missing"][0])
    if page in ("project", "analyse") and handoffs["analyse"]["ready"]:
        artifact = connection["artifacts"]["analyse"]
        practice = artifact["data_kind"] == "synthetic"
        return _step("chart-manuscript", "write", "Open the practice manuscript" if practice else "Draft the manuscript",
                     "Start with the saved analysis and its locked protocol.", section=artifact["id"])
    handoff = handoffs["simulate"] if page == "simulate" else handoffs["design"]
    if page == "analyse":
        return _step("chart-use-protocol", None, "", "Collect data or practise with synthetic records using this locked protocol.")
    if handoff["ready"]:
        return _step("chart-collection", handoff["next_stage"], handoff["next_label"],
                     "Use the study's locked protocol to collect and analyse records.")
    return None


def _overview_step(store, project):
    stages = project["stages"]
    workflow = study_types.for_project(project)
    if not project.get("confirmed_at"):
        return _step("question", "ask", "Review the question",
                     "Confirm who you are studying, what you will measure and which words to search.")
    from . import journey

    has_design = any((project.get(field) or {}).get("draft") or (project.get(field) or {}).get("versions")
                     for field in ("experiment_design", "clinical_design"))
    if not has_design:
        handoff = journey.handoff(store, project, "frame")
        if handoff["ready"]:
            return _step("frame-design", handoff["next_stage"], handoff["next_label"],
                         "Design can start from your locked study brief.")
        handoff = journey.handoff(store, project, "know")
        if handoff["ready"]:
            return _step("evidence-frame", handoff["next_stage"], handoff["next_label"],
                         "Choose a research gap and write the brief that will guide Design.")
    if project.get("study_type") == study_types.CLINICAL:
        return _clinical_plan_step(project, "project")
    versions = (project.get("experiment_design") or {}).get("versions") or []
    if versions and any(run.get("fingerprint") == versions[-1]["fingerprint"] and run.get("data_kind") == "real"
                        for run in project.get("lab_runs", [])):
        if stages["write"]["status"] == "done":
            return _step("export-manuscript", "write", "Open manuscript downloads",
                         "Your sections are accepted. Open the manuscript to download a copy.")
        return _step("write-manuscript", "write", "Write your manuscript",
                     "Start with figures and the saved analysis. Review and accept each section as you go.")
    if project.get("demo") and project.get("lab_runs"):
        return _step("write-practice-manuscript", "write", "Open the practice manuscript",
                     "Explore the writing workflow with the generated demo. Include observed data in a real Results section.")
    if stages["know"]["status"] != "done":
        return _step("evidence", "know", "Open the evidence search",
                     "The search still has work to do. Check the terms, progress and any papers needing attention.")
    if not workflow["design_available"]:
        return _step("review-evidence", "know", "Review the papers",
                     "Check the papers behind this review while study design is being built.")
    design = project.get("experiment_design") or {}
    if design.get("draft"):
        return _step("draft", "design", "Review your design",
                     "A design is ready to edit. Check the groups and primary outcome before you decide whether to lock it.")
    if not design.get("versions"):
        _, rows = design_workflow.current_evidence(store, project)
        disagreements = evidence.gap_map(rows)["disagree"]
        if disagreements:
            finding = disagreements[0]
            count = len(set(finding["increase"]) | set(finding["decrease"]))
            reason = (f"{count} papers disagree about {finding['endpoint']} at {finding['time_point']}. "
                      "Review the papers before choosing a design.")
        else:
            reason = "The evidence review is ready. Check what the papers covered before choosing an experiment."
        return _step("choose-design", "know", "Look for a research gap", reason)
    if workflow.get("analyse_available"):
        if stages["analyse"]["status"] == "done":
            return _step("published-context", "know", "Revisit the published evidence",
                         "Your lab analysis is saved. Check which papers address the same outcomes and settings.")
        if stages["analyse"]["status"] in ("in progress", "needs attention") or stages["simulate"]["status"] == "done":
            return _step("open-analysis", "analyse", "Open your lab analysis",
                         "Use the locked plan to check the measurements and run the prespecified tests.")
    if stages["simulate"]["status"] != "done":
        return _step("simulate", "simulate", "Check your locked design",
                     "See which of your planned settings the published measurements can support.")
    return _step("review-design", "design", "Review the locked plan",
                 "Your simulation is saved. Keep the locked plan handy when you collect your measurements.")


def _know_step(store, project, overview):
    if not project.get("confirmed_at"):
        return overview
    if project.get("study_type") == study_types.CLINICAL:
        return _clinical_plan_step(project, "know")
    if project["stages"]["know"]["status"] != "done":
        return _step("check-terms", "ask", "Review the saved search terms",
                     "The search still has work to do. Check whether its starting terms cover the question.")
    folder, rows = design_workflow.current_evidence(store, project)
    count = len(evidence.eligible_publications(rows))
    if count < 5:
        publications = "One publication supplied" if count == 1 else f"{count} publications supplied"
        return _step("widen-search", "ask", "Widen the search",
                     f"{publications} usable evidence. Try related terms or remove one restrictive concept.")
    if overview["stage"] != "know":
        return overview
    if study_types.for_project(project)["design_available"]:
        matrix = design_workflow.design_context(folder, rows, full_text_folder=lifecycle.evidence_dir(store, project))
        leads = [(row, cell["review"]) for row in matrix["rows"] for cell in row["cells"]
                 if not cell["count"] and cell["review"].get("opportunity")]
        if leads:
            _, lead = max(leads, key=lambda item: (bool(item[0].get("derived")), len(item[1]["related_pmids"])))
            return _step("design-gap:" + lead["plan_id"], "design", "Explore a design for this gap", lead["opportunity"],
                         section=lead["plan_id"])
    return _step("review-search-scope", "ask", "Review the search scope",
                 "Check that the reviewed studies match the population and comparisons in your question.")


def _design_alternatives(design, match, records):
    arm = next((a for a in design["arms"][1:] if a["intervention"] and a["coexposure"]), design["arms"][1])
    dose = arm["cumulative_dose_mg_kg"]
    query = virtual_mouse._context(design_workflow._arm_query(
        design, arm, design["primary_outcome"], match["planned_day"], dose, arm["coexposure"]))
    comparable = [r for r in records if virtual_mouse._comparable(r, query)
                  and (not query["strain"] or virtual_mouse._norm(r.get("strain")) in ("", virtual_mouse._norm(query["strain"])))]
    # Include abstracts describing the comparison without a reported dose or day when checking sex coverage.
    same_dose = [r for r in comparable if r.get("dose_status") == "unreported" or r.get("dose_mg_kg") == dose]
    sex = virtual_mouse._norm(query["sex"])
    other_sex = {"male": "female", "female": "male"}.get(sex)
    reported_sexes = {virtual_mouse._norm(r.get("sex")).replace("/", " ") for r in same_dose}
    alternatives = []
    if other_sex and not any(other_sex in r.split() or other_sex + "s" in r.split()
                             or r in {"both", "both sexes", "mixed"} for r in reported_sexes):
        alternatives.append({"label": f"Compare the same exposures in {other_sex} mice",
                             "reason": f"The nearby comparison used {sex} mice. Check full papers for a matched {other_sex} cohort."})
    elif not other_sex:
        alternatives.append({"label": "Compare the responses by sex",
                             "reason": "Check whether the matching papers report separate results by sex before planning this comparison."})
    days = [r["day"] for r in same_dose if r.get("day") is not None
            and (not sex or virtual_mouse._norm(r.get("sex")) in ("", sex))]
    latest = max([match["planned_day"], *days])
    alternatives.append({"label": f"Measure recovery after day {latest:g}",
                         "reason": "Add a later visit after treatment ends to test whether the difference persists or recovers."})
    if dose is not None:
        known_doses = sorted({r["dose_mg_kg"] for r in comparable if r.get("dose_mg_kg") is not None
                              and r.get("day") is not None and abs(r["day"] - match["planned_day"]) <= 1})
        covered = ", ".join(f"{value:g}" for value in known_doses) or f"{dose:g}"
        alternatives.append({"label": "Compare a different cumulative dose",
                             "reason": f"Nearby visits document {covered} mg/kg. Check full papers before choosing another dose for the same comparison."})
    elif len(alternatives) == 1 and match["planned_day"] > 1:
        alternatives.append({"label": "Check when the response first appears",
                             "reason": "Check for early visits in the full papers, then consider measuring before the main assessment."})
    return alternatives


def _design_step(store, project, workflow, overview):
    if project.get("study_type") == study_types.CLINICAL:
        return _clinical_plan_step(project, "design") if project.get("confirmed_at") else overview
    if not workflow["design_available"] or project["stages"]["know"]["status"] != "done":
        return overview
    design_state = project.get("experiment_design") or {}
    versions = design_state.get("versions", [])
    design = design_state.get("draft") or (versions[-1]["design"] if versions else None)
    if design:
        folder, rows = design_workflow.current_evidence(store, project)
        observed = virtual_mouse.records(folder, rows, include_calibration=False)
        publications = evidence.eligible_publications(rows)
        match = design_workflow._published_design_overlap(design, observed["quantitative"], publications)
        if match:
            candidates = _design_alternatives(design, match, observed["quantitative"] + observed["direction_only"])
            if len(candidates) >= 2:
                return _step("check-near-replication", "know", "Check these follow-up questions in Know",
                             f"The reviewed evidence has a matching comparison at day {match['day']:g}. "
                             "These follow-up questions change the design beyond that comparison. Verify coverage in the papers.",
                             alternatives=candidates)
    if versions and workflow["simulate"]:
        return _step("check-scenario", "simulate", "Check the planned settings",
                     "Use the locked design to see what the published data can support.")
    return _step("design-evidence", "know", "Check the evidence behind the design",
                 "Use the reviewed comparisons to justify the groups, measurements and timing.")


def _write_step(store, project):
    from . import manuscript

    state = manuscript.state(store, project)
    if state["available"]:
        draft = state["draft"]
        if not draft or not draft["current"]:
            return _step("start-manuscript", "write", "Start a manuscript draft",
                         "Choose a saved analysis to start drafting from its figures and results.", section="start")
        section = next((item for item in draft["sections"] if item["status"] != "accepted"), None)
        if section:
            return _step("review-manuscript:" + section["id"], "write", f"Review {section['title']}",
                         f"{section['title']} is the next section to review and accept.", section=section["id"])
        return _step("manuscript-downloads", "write", "Open manuscript downloads",
                     "All sections are accepted. Review the available downloads.", section="downloads")
    if (project.get("experiment_design") or {}).get("versions") or (project.get("clinical_design") or {}).get("versions"):
        return _step("analyse-first", "analyse", "Open Analyse", "A saved analysis provides the figures and statistics for Write.")
    return _step("return-to-project", "project", "Open the project", "Review the work still needed before drafting a manuscript.")


def suggest(store, project, page="project"):
    if page not in ("project", *lifecycle.STAGES, "screening"):
        raise ValueError("Choose a valid Hippo page.")
    if page == "screening":
        page = "know"
    if page == "write":
        return _write_step(store, project)
    if page == "frame":
        from . import frame_jobs, journey, study_brief

        handoff = journey.handoff(store, project, "frame")
        if handoff["ready"]:
            return _step("frame-design", handoff["next_stage"], handoff["next_label"],
                         "Design can start from your locked study brief.")
        brief = study_brief.state(store, project)
        if brief["selection"]:
            if brief["draft"]:
                return _step("frame-lock", None, "", "Review the lock checklist and lock the brief when it is ready.")
            if brief["variants"]:
                return _step("frame-review-briefs", None, "", "Review the drafted briefs and choose one to edit.")
            return _step("frame-draft-brief", None, "", "Draft alternatives for the chosen gap or use the editable form.")
        if not journey.handoff(store, project, "know")["ready"]:
            return _step("frame-evidence", "know", "Open the evidence review",
                         "You can add your own idea while Know builds the evidence map.")
        state = frame_jobs.view(store, project)
        pins = [item for item in state["pins"] if item["status"] in {"current", "researcher"}]
        if not pins:
            return _step("frame-shortlist", None, "", "Pin up to five gaps or add an idea of your own.")
        if any(item["ref"] not in state["checks"] or state["checks"][item["ref"]]["stale"] for item in pins):
            return _step("frame-check", None, "", "Check your pinned gaps for earlier studies and practical constraints.")
        if len(pins) > 1:
            return _step("frame-compare", None, "", "Compare the reasons and sources, then choose the idea that fits your study.")
        return _step("frame-choose", None, "", "Review the saved check, then choose the idea if it fits your study.")
    if project.get("study_type") == study_types.CLINICAL:
        connected = _connected_clinical_step(store, project, page)
        if connected:
            return connected
    overview = _overview_step(store, project)
    if page == "project":
        return overview
    if page == "ask":
        if project.get("confirmed_at"):
            return _step("open-know", "know", "Open the evidence review",
                         "Your confirmed terms are ready to use or review in Know.")
        return _step("wait-for-question", None, "", "Know becomes available after the study question is confirmed.")
    if page == "know":
        if overview["key"] in ("evidence-frame", "frame-design"):
            from . import journey

            _, rows = design_workflow.current_evidence(store, project)
            result = {**overview, "publication_count": len(evidence.eligible_publications(rows))}
            source = journey.evidence_source(store, project)
            if source and source.get("coverage"):
                result["coverage"] = source["coverage"]
            return result
        return _know_step(store, project, overview)
    if page == "design":
        from . import journey

        handoff = journey.handoff(store, project, "frame")
        has_design = any((project.get(field) or {}).get("draft") or (project.get(field) or {}).get("versions")
                         for field in ("experiment_design", "clinical_design"))
        if not handoff["ready"] and not has_design and journey.handoff(store, project, "know")["ready"]:
            return _step("design-frame", "frame", "Open Frame", "Choose a gap and lock a brief to start Design.")
        if handoff["ready"] and not has_design:
            return _step("design-brief", "frame", "Review the locked brief",
                         "The brief supplies the study question and outcomes for this design.")
        return _design_step(store, project, study_types.for_project(project), overview)
    if project.get("study_type") == study_types.CLINICAL and project.get("confirmed_at"):
        return _clinical_plan_step(project, page)
    if page == "simulate":
        workflow = study_types.for_project(project)
        if workflow.get("analyse_available") and (project.get("experiment_design") or {}).get("versions"):
            return _step("open-lab", "analyse", "Open Analyse",
                         "Download a template or analyse measurements using the locked plan.")
        if overview["stage"] == "simulate":
            return _step("simulation-plan", "design", "Review the locked design",
                         "Use the planned groups and visits to decide what to keep fixed when checking other settings.")
    if page == "analyse" and overview["stage"] == "analyse":
        return _step("review-analysis-design", "design", "Review the locked plan",
                     "Check the primary outcome and planned comparisons before interpreting the results.")
    return overview


def _notebook_path(store, project):
    return lifecycle.project_dir(store, project["id"]) / "evo-notebook.json"


def _entries(path):
    return read_json(path) if path.is_file() else []


def _allocation_receipts(path):
    if path.is_symlink() or (path.exists() and path.stat().st_nlink != 1):
        raise ValueError("The allocation download notebook is unavailable.")
    return _entries(path)


def notebook(store, project):
    from . import journey_changes
    from .agents import proposals
    notes = _notebook_path(store, project)
    entries = [*_entries(notes)[-20:], *_allocation_receipts(notes.with_name(ALLOCATION_RECEIPTS))[-20:],
               *journey_changes.notebook_notes(project)[-20:]]
    return [proposals.display_note(store, project["id"], note)
            for note in reversed(sorted(entries, key=lambda item: item["at"])[-20:])]


def record_allocation_download(store, project_id, identifier, *, account_export=False):
    """The server supplies all receipt content; account exports work even at the research data quota."""
    path = lifecycle.project_dir(store, project_id) / ALLOCATION_RECEIPTS
    destination = "in the account export" if account_export else "from the run kit"
    note = {"at": utc_now(), "action": "Downloaded the investigator-only allocation key", "tool": "Run kit download",
            "result": f"The investigator confirmed release {destination} for kit {identifier}.", "by": "hippo"}
    with file_lock(path.with_suffix(".lock"), blocking=True):
        write_json(path, [*_allocation_receipts(path), note])


def _record(store, project, action, tool, result, *, data_kind=None, entry_id=None):
    path = _notebook_path(store, project)
    entry = {"at": utc_now(), "action": action, "tool": tool, "result": result, "by": "hippo"}
    if data_kind:
        entry["data_kind"] = data_kind
    with file_lock(path.with_suffix(".lock"), blocking=True):
        entries = _entries(path)
        if entry_id:
            saved = next((item for item in reversed(entries) if item.get("id") == entry_id), None)
            if saved:
                return saved
            entry["id"] = entry_id
        write_json(path, [*entries, entry])
    return entry


def approve(store, project, payload):
    step = suggest(store, project, payload.get("page", "project"))
    if not step["stage"] or payload.get("key") != step["key"]:
        raise ValueError("Hippo has a different next step now. Reload the project for the latest suggestion.")
    _record(store, project, step["label"], "Project navigation", f"Researcher approved opening {step['stage'].title()}.")
    return step


def what_if(store, project, payload):
    result = design_workflow.preview_simulation(store, project, payload)
    prediction = result["prediction"]
    if prediction["status"] == "predicted":
        low, high = prediction["prediction_interval"]
        scale = {"percentage_points": "percentage points", "percent_change": "% change",
                 "log2_fold": "log₂ fold change"}[prediction["scale"]]
        interval = "conditional 95% prediction interval" if prediction.get("case") == "additive" else "95% prediction interval"
        message = (f"{result['endpoint']} on day {result['day']:g} might change by {prediction['effect']:+.3g} "
                   f"{scale}. The {interval} is {low:+.3g} to {high:+.3g} {scale}.")
        if prediction.get("assumption"):
            message += " " + prediction["assumption"]
    elif fitted := prediction.get("model_forecast"):
        check = fitted["validation"]
        message = (f"The drug-only model estimates {fitted['effect']:+.1f} EF percentage points on day {fitted['day']:g}. "
                   f"Held-out mean absolute error was {check['mae']:.1f} points versus {check['null_mae']:.1f} assuming no effect. "
                   "Between-study uncertainty and individual animal variability are unknown.")
    else:
        message = " ".join(filter(None, (prediction["reason"], result.get("model_note"))))
    action = f"Checked {result['arm_name']} for {result['endpoint']} on day {result['day']:g}."
    entry = _record(store, project, action, "Virtual mouse what-if", message, data_kind=result["data_kind"])
    return {**result, "message": message, "notebook_entry": entry}
