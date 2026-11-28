"""Editable chart-review protocols and immutable planning snapshots."""

from datetime import datetime, timezone

from . import brief_design, clinical_power, clinical_schema, experiment_design, journey_changes, lifecycle, study_types
from .clinical_protocol import FIELDS, GROUP_LABEL_FIELDS, _dated, observed_allowed
from .public_errors import PublicValidationError
from .storage import file_lock, utc_now, write_json


GROUP_LABEL_LIMIT = 40
CORE_FIELDS = tuple(name for name in FIELDS if name not in {"secondary_analyses", "ethics_approval", "ethics_committee",
                                                         "ethics_date", "consent_waiver", *GROUP_LABEL_FIELDS})
ETHICS = ("", "pending", "approved", "waiver", "exempt")
CONSENT = ("", "pending", "waived", "required", "not_applicable")
PREFILL_FIELDS = {"inclusion": "population", "exposure": "exposure", "comparison": "comparison",
                  "outcome": "outcomes", "outcome_window": "time_frame"}


def _verified(project):
    if project.get("study_type") != study_types.CLINICAL:
        raise ValueError("Open a study from patient records to use the chart-review protocol builder.")
    saved = project.get("clinical_design", {"revision": 0, "draft": None, "versions": []})
    if not isinstance(saved, dict) or type(saved.get("revision")) is not int or not isinstance(saved.get("versions"), list):
        raise ValueError("This chart-review protocol could not be read.")
    parent = None
    for number, version in enumerate(saved["versions"], 1):
        if not isinstance(version, dict) or version.get("version") != number or version.get("parent") != parent:
            raise ValueError("A locked chart-review protocol failed its fingerprint check.")
        signed = {key: value for key, value in version.items() if key != "fingerprint"}
        parent = experiment_design._hash(signed)
        if version.get("fingerprint") != parent:
            raise ValueError("A locked chart-review protocol failed its fingerprint check.")
    return saved


def _checklist(protocol, power):
    def item(title, criteria):
        missing = [label for label, present in criteria if not present]
        return {"item": title, "status": "missing" if missing else "planned",
                "detail": "Specify " + ", ".join(missing) + "." if missing else "Recorded in the protocol."}

    return [
        item("Study period", [("the study dates", protocol["study_start"] and protocol["study_end"])]),
        item("Participants", [("who can be included", protocol["inclusion"]), ("who is excluded", protocol["exclusion"])]),
        item("Variables and measurement", [("the exposure", protocol["exposure"]), ("the comparison group", protocol["comparison"]),
                                            ("the measured outcome", protocol["outcome"]), ("the outcome window", protocol["outcome_window"])]),
        item("Confounding", [("potential confounders or why none are planned", protocol["confounders"])]),
        item("Study size", [("a sample-size estimate with its assumptions", power)]),
        item("Statistical methods", [("the primary analysis", protocol["primary_analysis"]),
                                     ("how missing data will be reported and handled", protocol["missing_data"])]),
        {"item": "Results and participant flow", "status": "pending", "detail": "Complete after data collection and analysis."},
    ]


def _prefill(project):
    question = project.get("question_structured") or {}
    if not project.get("confirmed_at"):
        return {"fields": {}, "by": ""}
    fields = {name: question[key] for name, key in PREFILL_FIELDS.items() if question.get(key)}
    fields.update(_initial_group_labels(question))
    return {"fields": fields, "by": "Confirmed Ask fields" if fields else ""}


def brief_fields(version):
    brief_design.require_builder(version, "chart")
    fields = brief_design.prefill(version, study_types.CLINICAL)["fields"]
    return {**fields, **_initial_group_labels(fields)}


def _initial_group_labels(question):
    fallback = {"exposed_label": "Exposed", "comparison_label": "Comparison"}
    exposed, comparison = (" ".join(question.get(field, "").split()) for field in ("exposure", "comparison"))
    if not exposed or len(exposed) > GROUP_LABEL_LIMIT or exposed.casefold() == "comparison":
        exposed = fallback["exposed_label"]
    if not comparison or len(comparison) > GROUP_LABEL_LIMIT or comparison.casefold() == "exposed":
        comparison = fallback["comparison_label"]
    return fallback if exposed.casefold() == comparison.casefold() else {"exposed_label": exposed, "comparison_label": comparison}


def _question_fingerprint(project):
    return experiment_design._hash({key: project.get(key) for key in (
        "question", "question_structured", "query", "review_id", "search_version",
    )})


def _present(store, project, saved, sources):
    from . import design_workflow

    current = saved["draft"] or (saved["versions"][-1] if saved["versions"] else {})
    protocol = current.get("protocol", dict.fromkeys(FIELDS, ""))
    question_fingerprint = _question_fingerprint(project)
    stale_draft = saved["draft"] and saved["draft"].get("question_fingerprint") != question_fingerprint
    handoff = brief_design.present(store, project)
    brief = handoff["brief"]
    prefill = _prefill(project)
    if brief:
        prefill = handoff["brief_prefill"]
        if brief["builder"] == "chart":
            prefill["fields"].update(_initial_group_labels(prefill["fields"]))
    bound = current.get("brief_fingerprint")
    if bound and (not brief or brief["fingerprint"] != bound):
        notice = "The study brief changed. Review your version in Frame before updating this protocol."
    else:
        notice = "The question or search changed after this draft was saved. Review the definitions before locking." if stale_draft else ""
    overlap = design_workflow.brief_overlap(store, project, protocol, bound) if bound else None
    return {**saved, **handoff, "prefill": prefill, "overlap": overlap, "checklist": _checklist(protocol, current.get("power")),
            "review_id": project.get("review_id"), "question_fingerprint": question_fingerprint,
            "notice": notice, "know_status": project["stages"]["know"]["status"],
            "can_lock": bool(project.get("confirmed_at") and (not brief or brief["builder"] == "chart")
                             and (not bound or brief and brief["fingerprint"] == bound)),
            "power_sources": sources}


def state(store, project):
    return _present(store, project, _verified(project), clinical_power.sources(store, project))


def _bound_brief(store, project, current, payload):
    stored = current.get("brief_fingerprint")
    supplied = payload.get("brief_fingerprint", stored)
    if current and supplied != stored:
        raise PublicValidationError("This draft belongs to a different study brief. Update the protocol from Frame before saving.")
    if supplied is None and not (project.get("study_brief") or {}).get("versions"):
        return None
    if not isinstance(supplied, str) or not supplied:
        raise PublicValidationError("Open the protocol from the current locked study brief in Frame before saving.")
    version = brief_design.current(store, project, supplied)
    brief_design.require_builder(version, "chart")
    return version


def locked_version(project):
    versions = _verified(project)["versions"]
    if not versions:
        raise ValueError("Lock the chart-review protocol in Design before collecting records.")
    return versions[-1]


def collection_blocker(store, project):
    """Keep the framed protocol and new clinical work on the same journey decision."""
    if not (project.get("study_brief") or {}).get("versions"):
        return ""
    from . import journey

    if journey.handoff(store, project, "design")["ready"]:
        return ""
    return "Review what changed in Design before adding records or linking published rates."


def _protocol(raw, locking, label_defaults):
    if not isinstance(raw, dict) or set(raw) - FIELDS.keys():
        raise ValueError("Provide the chart-review protocol fields.")
    protocol = {}
    for key, label in FIELDS.items():
        if key in GROUP_LABEL_FIELDS:
            value = lifecycle.text_field(raw.get(key, ""), label, GROUP_LABEL_LIMIT) or label_defaults.get(key, "")
            if value:
                protocol[key] = value
            continue
        value = raw.get(key, "")
        lifecycle.text_field(value, label, 1200)
        # Preserve the shape of earlier pending protocols and their fingerprints.
        if key in {"ethics_date", "ethics_committee"} and not value.strip():
            continue
        protocol[key] = value.strip().replace("\r\n", "\n").replace("\r", "\n")
    if protocol["ethics_status"] not in ETHICS:
        raise ValueError("Choose the protocol's ethics status.")
    if protocol["consent_status"] not in CONSENT:
        raise ValueError("Choose the protocol's consent status.")
    start = _dated(protocol["study_start"], FIELDS["study_start"]) if protocol["study_start"] else None
    end = _dated(protocol["study_end"], FIELDS["study_end"]) if protocol["study_end"] else None
    if start and end and end < start:
        raise ValueError("The study end must be on or after the study start.")
    if protocol.get("ethics_date") and _dated(protocol["ethics_date"], FIELDS["ethics_date"]) > datetime.now(timezone.utc).date():
        raise ValueError("The approval or waiver date cannot be in the future.")
    if locking:
        missing = [FIELDS[name] for name in CORE_FIELDS if not protocol[name]]
        if protocol["ethics_status"] in {"approved", "waiver", "exempt"} and not protocol["ethics_approval"]:
            missing.append(FIELDS["ethics_approval"])
        if protocol["ethics_status"] == "approved" and not protocol.get("ethics_committee"):
            missing.append(FIELDS["ethics_committee"])
        if protocol["ethics_status"] in {"approved", "waiver"} and not protocol.get("ethics_date"):
            missing.append(FIELDS["ethics_date"])
        if protocol["consent_status"] == "waived" and not protocol["consent_waiver"]:
            missing.append(FIELDS["consent_waiver"])
        if missing:
            raise ValueError("Complete these fields before locking: " + ", ".join(missing) + ".")
    if set(GROUP_LABEL_FIELDS) & protocol.keys():
        exposed, comparison = (" ".join(label.split()).casefold() for label in clinical_schema.group_labels(protocol).values())
        if exposed and exposed == comparison:
            raise ValueError("Enter a different short label for each study group.")
        for key, forbidden, other_group in (("exposed_label", "comparison", "comparison"),
                                            ("comparison_label", "exposed", "exposure")):
            value = protocol.get(key, "").casefold()
            if value and value in (forbidden, " ".join(protocol[other_group].split()).casefold()):
                raise ValueError(f"Choose a {GROUP_LABEL_FIELDS[key].lower()} that identifies only its own group.")
    return protocol


def save(store, project_id, payload, *, locking=False):
    folder = lifecycle.project_dir(store, project_id)
    with (file_lock(folder / "project.lock", blocking=True),
          file_lock(lifecycle.evidence_dir(store, lifecycle.load(store, project_id)) / "evidence.lock", blocking=True)):
        project = lifecycle.load(store, project_id)
        saved = _verified(project)
        revision = payload.get("revision")
        if type(revision) is not int or revision != saved["revision"]:
            raise ValueError("The chart-review protocol changed. Reopen Design before saving.")
        question_fingerprint = _question_fingerprint(project)
        if ("review_id" not in payload or payload["review_id"] != project.get("review_id")
                or payload.get("question_fingerprint") != question_fingerprint):
            raise ValueError("The confirmed question or evidence search changed. Reopen Design before saving.")
        if locking and not project.get("confirmed_at"):
            raise ValueError("Confirm the research question in Ask before locking the protocol.")
        versions, draft = saved["versions"], saved["draft"]
        previous = versions[-1] if versions else None
        current = draft or previous or {}
        replacing = payload.get("replace_from_brief", False)
        if type(replacing) is not bool:
            raise PublicValidationError("Confirm whether to replace the draft from the locked study brief.")
        if replacing:
            allowed = {"revision", "review_id", "question_fingerprint", "brief_fingerprint", "replace_from_brief", "reason"}
            if locking or previous or not draft or set(payload) - allowed:
                raise PublicValidationError("Update from Frame before editing or locking a replacement protocol.")
            current = {}
        brief = _bound_brief(store, project, current, payload)
        if replacing:
            if not brief or draft.get("brief_fingerprint") == brief["fingerprint"]:
                raise PublicValidationError("The draft already uses the current study brief.")
            payload = {**payload, "protocol": brief_fields(brief)}
        binding = {"brief_fingerprint": brief["fingerprint"]} if brief else {}
        question = brief["brief"]["question"] if brief else project.get("question_structured") or {}
        label_defaults = (_initial_group_labels(question)
                          if not previous and project.get("confirmed_at") else {})
        label_defaults.update({key: value for key, value in current.get("protocol", {}).items() if key in GROUP_LABEL_FIELDS})
        protocol = _protocol(payload.get("protocol"), locking, label_defaults)
        collection = clinical_schema.collection_fields(payload.get("collection_fields", current.get("collection_fields", [])))
        analysis = clinical_schema.analysis_settings(payload.get("analysis_plan", current.get("analysis_plan", {})))
        time_to_event = payload.get("time_to_event", current.get("time_to_event", False))
        if type(time_to_event) is not bool:
            raise ValueError("Set time-to-event analysis to yes or no.")
        if time_to_event and analysis["sampling"] == "outcome_selected":
            raise ValueError("Time-to-event analysis requires a cohort. Choose a cohort or clear time-to-event analysis.")
        settings = {"collection_fields": collection, "analysis_plan": analysis, "time_to_event": time_to_event}
        inputs = payload.get("power_inputs")
        if analysis["sampling"] == "outcome_selected" and inputs is not None:
            raise ValueError("Remove the cohort sample-size estimate before saving an outcome-selected protocol.")
        sources = clinical_power.sources(store, project)
        source = journey_changes.source_fields(store, project, **binding)
        rebound = bool(previous and (previous.get("review_id") != project.get("review_id")
                       or previous.get("question_fingerprint") != question_fingerprint
                       or previous.get("brief_fingerprint") != binding.get("brief_fingerprint")
                       or ("journey_based_on" in previous and previous["journey_based_on"] != source["journey_based_on"])))
        if (previous and not rebound and protocol == previous["protocol"] and inputs == previous["power_inputs"]
                and clinical_power.sources_current(previous["power"], sources)):
            power = previous["power"]
        else:
            power = clinical_power.estimate(inputs, sources) if inputs is not None else None
        inputs = power["inputs"] if power else None
        changed = (previous is None or rebound or protocol != previous["protocol"] or power != previous["power"]
                   or collection != previous.get("collection_fields", [])
                   or analysis != clinical_schema.analysis_settings(previous.get("analysis_plan", {}))
                   or time_to_event != previous.get("time_to_event", False))
        reason = lifecycle.text_field(payload.get("reason", (draft or {}).get("reason", "")), "Reason for amendment", 1000)
        draft_changed = (draft is None or protocol != draft["protocol"] or power != draft.get("power")
                         or draft.get("question_fingerprint") != question_fingerprint
                         or draft.get("brief_fingerprint") != binding.get("brief_fingerprint")
                         or any(value != draft.get(field) for field, value in settings.items())
                         or reason != draft.get("reason", ""))
        post_data = False
        if previous and changed:
            saved_reason = reason if saved.get("draft_post_data") and not draft_changed else ""
            post_data = journey_changes.require_reason(project, payload.get("reason", saved_reason) and reason)
        if previous and changed and not reason:
            raise ValueError("Describe the reason for changing the locked protocol.")

        if locking:
            if changed:
                from .agents import design_gate
                design_gate.enforce(store, project, {"protocol": protocol, "power": power,
                                                     "power_inputs": inputs, **settings, **binding})
                journey_changes.archive_source(store, project, source)
                version = {"version": len(versions) + 1, "parent": previous["fingerprint"] if previous else None,
                           "locked_at": utc_now(), "reason": reason if previous else "", "protocol": protocol,
                           "power": power, "power_inputs": inputs, "by": "Checked by researcher",
                           "review_id": project.get("review_id"), "question_fingerprint": question_fingerprint,
                           "know_status": project["stages"]["know"]["status"], **settings, **binding, **source}
                fingerprint = experiment_design._hash(version)
                versions.append({**version, "fingerprint": fingerprint})
                journey_changes.record_amendment(project, "lock_design", reason, previous,
                                                 post_data=post_data, result_fingerprint=fingerprint)
                if previous:
                    for stage in ("analyse", "write"):
                        project["stages"][stage] = {"status": "not started", "summary": "Use the current protocol version."}
            elif draft is None:
                return _present(store, project, saved, sources)
            journey_changes.archive_draft(saved, (draft or {}).get("reason", ""))
            saved.update(draft=None, draft_post_data=False)
            project["stages"]["design"] = {"status": "done",
                                           "summary": f"Chart-review protocol version {versions[-1]['version']} locked."}
        else:
            if draft_changed:
                archive_reason = (reason or "Researcher started a new protocol from the updated brief.") if replacing else (draft or {}).get("reason", "")
                journey_changes.archive_draft(saved, archive_reason)
                journey_changes.record_amendment(project, "save_design", reason, previous, post_data=post_data)
            saved["draft"] = {"protocol": protocol, "power": power, "power_inputs": inputs,
                              "reason": reason if previous and changed else "", "updated_at": utc_now(),
                              "question_fingerprint": question_fingerprint, **settings, **binding}
            saved["draft_post_data"] = post_data
            project["stages"]["design"] = {"status": "in progress", "summary": "Chart-review protocol draft saved."}
        saved["revision"] += 1
        project["clinical_design"] = saved
        write_json(folder / "project.json", project)
        return _present(store, project, saved, sources)
