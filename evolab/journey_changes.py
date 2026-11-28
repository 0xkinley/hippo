"""Researcher decisions about an older journey output and their audit trail."""

from contextlib import ExitStack
from copy import deepcopy

from . import lifecycle, study_types
from .public_errors import PublicValidationError
from .storage import file_lock, utc_now, write_json


WARNING = ("Changing the question after seeing data can bias results (HARKing). "
           "Your change and its reason will be recorded and disclosed in the paper.")


def _design(project):
    from . import clinical_design, experiment_design

    if project["study_type"] == study_types.CLINICAL:
        return "clinical_design", clinical_design._verified(project)
    return "experiment_design", experiment_design._verified(project)


def guard(project):
    from . import journey

    catalogue = "clinical_runs" if project.get("study_type") == study_types.CLINICAL else "lab_runs"
    real_fingerprints = {run.get("fingerprint") for run in project.get(catalogue, ())
                         if run.get("data_kind") == "real"}
    required = bool(real_fingerprints and any(
        version["fingerprint"] in real_fingerprints for version in journey.design_versions(project)))
    return {"required": required, "warning": WARNING if required else ""}


def require_reason(project, reason):
    required = guard(project)["required"]
    if required and not reason:
        raise PublicValidationError(WARNING + " Enter a written reason to continue.")
    return required


def source_fields(store, project, *, brief_fingerprint=None):
    from . import journey

    source = (journey.brief_source(store, project, brief_fingerprint)
              if brief_fingerprint is not None else journey.design_source(store, project))
    return {"journey_based_on": [source["fingerprint"]] if source else [],
            "journey_source": source}


def archive_source(store, project, fields):
    from . import journey_history

    source = fields["journey_source"]
    if source and source["stage"] == "know":
        journey_history.archive(store, project, expected=source["fingerprint"])


def archive_draft(saved, reason):
    if saved["draft"] is not None:
        saved.setdefault("draft_history", []).append({
            "revision": saved["revision"], "draft": deepcopy(saved["draft"]),
            "reason": reason, "archived_at": utc_now(),
        })


def _record(project, action, stage, reason, fingerprint, upstream_fingerprint=None, *,
            post_data=False, result_fingerprint=None, draft_revision=None, plan_id=None):
    entry = {"at": utc_now(), "action": action, "stage": stage, "reason": reason,
             "by": "Researcher", "fingerprint": fingerprint, "upstream_fingerprint": upstream_fingerprint,
             "post_data": post_data}
    if result_fingerprint:
        entry["result_fingerprint"] = result_fingerprint
    if draft_revision is not None:
        entry.update(draft_revision=draft_revision, plan_id=plan_id)
    project.setdefault("journey_decisions", []).append(entry)


def record_amendment(project, action, reason, previous, *, post_data, result_fingerprint=None):
    if post_data:
        _record(project, action, "design", reason, previous["fingerprint"],
                post_data=True, result_fingerprint=result_fingerprint)


def post_data_changes(project):
    return [entry for entry in project.get("journey_decisions", ()) if entry["post_data"]]


_NOTEBOOK_ACTIONS = {
    "keep": "Kept the earlier design",
    "update": "Started a design draft from updated inputs",
    "restart": "Started a fresh design draft",
    "legacy_brief": "Drafted a brief from the earlier locked design",
    "save_design": "Saved a design amendment draft",
    "lock_design": "Locked an amended design",
    "choose_frame": "Selected a research opportunity for future framing",
    "edit_brief": "Edited a study brief draft",
    "reopen_brief": "Reopened a locked study brief",
    "lock_brief": "Locked a study brief",
    "change_frame_gap": "Parked the study brief and changed the research gap",
}


def notebook_notes(project):
    return [
        {"at": entry["at"], "action": _NOTEBOOK_ACTIONS[entry["action"]], "tool": "Journey",
         "result": entry["reason"], "by": entry["by"],
         **({"data_kind": "real"} if entry["post_data"] else {})}
        for entry in project.get("journey_decisions", ()) if entry["reason"]
    ]


def _legacy_brief(project, version, reason):
    if "protocol" in version:
        protocol = version["protocol"]
        fields = {key: protocol.get(field, "") for field, key in (
            ("inclusion", "population"), ("exposure", "exposure"), ("comparison", "comparison"),
            ("outcome", "outcomes"), ("outcome_window", "time_frame"),
        )}
        title, route = project["question"], "chart_review"
        primary, secondary = protocol["outcome"], []
        if protocol.get("secondary_analyses"):
            secondary.append(protocol["secondary_analyses"])
    else:
        design = version["design"]
        gap = design.get("gap") or {}
        fields = {"population": gap.get("population", ""), "species": design.get("species", ""),
                  "strain": design.get("strain", ""), "sex": design.get("sex", ""),
                  "exposure": gap.get("intervention", ""), "comparison": gap.get("comparator", ""),
                  "outcomes": design["primary_outcome"], "time_frame": ", ".join(design["time_points"])}
        title, route = design["title"], "animal_experiment"
        primary, secondary = design["primary_outcome"], list(design["secondary_outcomes"])
    return {"title": title, "question": fields, "primary_outcome": primary, "secondary_outcomes": secondary,
            "route": route, "by": "hippo · copied from the locked design", "created": utc_now(),
            "source_design_fingerprint": version["fingerprint"], "source_design_version": version["version"],
            "reason": reason}


def _lab_draft(store, project, previous, action, plan_id):
    from . import design_workflow, evidence, experiment_design

    design_workflow._finished_review(store, project["id"])
    folder, rows = design_workflow.current_evidence(store, project)
    matrix = design_workflow.design_context(folder, rows, full_text_folder=lifecycle.evidence_dir(store, project))
    design = previous["design"]
    old_gap = design["gap"]
    context = (*evidence.CONTEXT, "endpoint")
    choices = [(row, matrix["columns"][column], cell["review"]["plan_id"])
               for row in matrix["rows"] for column, cell in enumerate(row["cells"])
               if not cell["count"] and not cell.get("gap_resolved") and cell["review"].get("plan_id")
               and cell["review"].get("related_pmids")]
    if not plan_id:
        matching = [key for row, endpoint, key in choices
                    if endpoint == old_gap.get("endpoint") and all(
                        row.get(field, "") == old_gap.get(field, "") for field in evidence.CONTEXT)]
        if design["plan_id"] in matching:
            plan_id = design["plan_id"]
        elif len(set(matching)) == 1:
            plan_id = matching[0]
    if not plan_id or not any(key == plan_id for _, _, key in choices):
        raise ValueError("Choose a current comparison from Know to start this design draft.")
    gap, refs = experiment_design._gap(matrix, plan_id, rows)
    if action == "update" and all(gap.get(field) == old_gap.get(field) for field in context):
        retained = [pmid for pmid in design["pmids"] if pmid in refs]
        draft = experiment_design._validate({**design, "pmids": retained or list(refs)[:20]}, gap, refs)
        draft.update(strategy=design.get("strategy", "parallel"), by="Checked by researcher",
                     original_by=design.get("original_by", "hippo rule-based design"),
                     n_per_group=None, sample_size_source="", power=None)
        draft["candidate_id"] = experiment_design._hash(draft)
        return experiment_design._annotate(draft)
    _, factors, visits = experiment_design._options(gap, refs)
    return experiment_design._candidate({"strategy": "parallel", "pmids": list(refs)[:20]},
                                        "hippo rule-based design", gap, refs, factors, visits)


def _clinical_draft(project, previous, action, reason, *, brief=None):
    from . import clinical_design, clinical_schema

    fields = clinical_design.brief_fields(brief) if brief else clinical_design._prefill(project)["fields"]
    base = previous if action == "update" else {}
    protocol = {**base.get("protocol", {}), **fields}
    if action == "update" and (brief or protocol != previous["protocol"]):
        # New study definitions require the researcher to check the applicable approval.
        for field in ("ethics_status", "ethics_approval", "ethics_date", "ethics_committee", "consent_status", "consent_waiver"):
            protocol.pop(field, None)
    return {"protocol": {**dict.fromkeys(clinical_design.FIELDS, ""), **protocol},
            "power": None, "power_inputs": None, "reason": reason,
            "updated_at": utc_now(), "question_fingerprint": clinical_design._question_fingerprint(project),
            "collection_fields": base.get("collection_fields", []),
            "analysis_plan": clinical_schema.analysis_settings(base.get("analysis_plan", {})),
            "time_to_event": base.get("time_to_event", False),
            **({"brief_fingerprint": brief["fingerprint"]} if brief else {})}


def _brief_design_draft(store, project, saved, previous, action, reason, upstream_stage):
    from . import brief_design, design_workflow, experiment_design

    try:
        brief = brief_design.current(store, project)
    except PublicValidationError:
        if upstream_stage == "frame" or (previous.get("journey_source") or {}).get("stage") == "frame":
            raise PublicValidationError("Lock the updated study brief in Frame before starting a new design draft.")
        return False
    if project["study_type"] == study_types.CLINICAL:
        saved["draft"] = _clinical_draft(project, previous, action, reason, brief=brief)
    else:
        fingerprint = brief["fingerprint"]
        draft = design_workflow.brief_candidate(store, project, fingerprint)
        old = previous["design"]
        unchanged = all(draft[key] == old[key] for key in ("species", "strain", "sex", "age", "primary_outcome",
                                                          "secondary_outcomes", "arms", "time_points"))
        if action == "update" and unchanged:
            _, gap, refs = design_workflow.brief_context(store, project, fingerprint)
            retained = {key: old[key] for key in ("randomisation", "blinding", "exclusions", "experimental_unit")
                        if old.get(key)}
            updated = experiment_design._validate({**draft, **retained}, gap, refs)
            draft.update(updated)
            draft["candidate_id"] = experiment_design._hash({key: val for key, val in draft.items() if key != "candidate_id"})
            draft = experiment_design._annotate(draft)
        saved.update(draft=draft, draft_reason=reason, candidates=[deepcopy(draft)], notice="")
        saved["draft_journey_based_on"] = [fingerprint]
    return True


def apply(store, project_id, data):
    from . import journey

    action, stage = data.get("action"), data.get("stage")
    stages = {"legacy_brief": "frame", "keep": "design", "update": "design", "restart": "design"}
    if not isinstance(action, str) or action not in stages or stage != stages[action]:
        raise ValueError("Choose a supported journey action.")
    reason = lifecycle.text_field(data.get("reason", ""), "Reason for this choice", 1000)
    folder = lifecycle.project_dir(store, project_id)
    with file_lock(folder / "project.lock", blocking=True), ExitStack() as locks:
        project = lifecycle.load(store, project_id)
        locks.enter_context(file_lock(lifecycle.evidence_dir(store, project) / "evidence.lock", blocking=True))
        key, saved = _design(project)
        previous = saved["versions"][-1] if saved["versions"] else None
        if previous is None or data.get("fingerprint") != previous["fingerprint"]:
            raise ValueError("The locked design changed. Reopen the project before making this choice.")
        fingerprint = previous["fingerprint"]
        if action == "legacy_brief":
            brief = project.setdefault("study_brief", {"versions": [], "draft": None})
            if brief["versions"]:
                raise ValueError("This project already has a locked study brief.")
            if brief["draft"] is not None:
                return project
            post_data = require_reason(project, reason)
            brief["draft"] = {**_legacy_brief(project, previous, reason), "amendment_post_data": post_data}
            _record(project, action, stage, reason, fingerprint, post_data=post_data)
        else:
            change = journey.staleness(store, project).get("design", {})
            upstream = change.get("new_fingerprint")
            if not change.get("stale") or "upstream_fingerprint" not in data or data["upstream_fingerprint"] != upstream:
                raise ValueError("The design inputs changed. Reopen Design before making this choice.")
            decision = change.get("decision", {})
            plan_id = data.get("plan_id")
            retry = decision.get("action") == action and decision.get("reason") == reason
            draft_revision = None
            if action == "keep":
                if not reason:
                    raise ValueError("Enter a reason for keeping the earlier design.")
                if retry:
                    return project
                post_data = False
            else:
                if retry and decision.get("draft_revision") == saved["revision"] and decision.get("plan_id") == plan_id:
                    return project
                post_data = require_reason(project, reason)
                archive_draft(saved, saved.get("draft_reason") or (saved["draft"] or {}).get("reason", ""))
                if not _brief_design_draft(store, project, saved, previous, action, reason, change["upstream_stage"]):
                    if key == "clinical_design":
                        saved["draft"] = _clinical_draft(project, previous, action, reason)
                    else:
                        draft = _lab_draft(store, project, previous, action, plan_id)
                        saved.update(draft=draft, draft_reason=reason, candidates=[deepcopy(draft)], notice="")
                draft_revision = saved["revision"] + 1
                saved.update(revision=draft_revision, draft_post_data=post_data)
                project[key] = saved
                project["stages"]["design"] = {"status": "in progress", "summary": "Review the new draft in Design."}
            _record(project, action, stage, reason, fingerprint, upstream, post_data=post_data,
                    draft_revision=draft_revision, plan_id=plan_id)
        write_json(folder / "project.json", project)
    return project
