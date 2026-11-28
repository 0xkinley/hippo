"""The researcher's editable and locked study briefs, bound to Frame evidence."""

from copy import deepcopy
from itertools import combinations
import math
import re
from uuid import uuid4

from . import frame, frame_jobs, journey, journey_changes, journey_history, lifecycle, study_types
from .agents import validation
from .public_errors import PublicValidationError
from .storage import file_lock, utc_now, write_json
from .text_fields import text_field


ROUTES = {
    "public_data": "STROBE", "user_data": "STROBE", "chart_review": "STROBE",
    "animal_experiment": "ARRIVE 2.0", "trial": "CONSORT", "survey_registry": "STROBE",
}
REPORTING_STANDARDS = ("ARRIVE 2.0", "STROBE", "CONSORT", "PRISMA", "SPIRIT")
AVAILABLE = {
    study_types.DEFAULT: ("public_data", "user_data", "animal_experiment"),
    study_types.CLINICAL: ("public_data", "user_data", "chart_review"),
}
PRIMARY_FIELDS = ("name", "definition", "measurement", "timing")
FEASIBILITY_FIELDS = ("time", "cost_band", "sample_size")
TEXT_FIELDS = {"title": 120, "hypothesis": 700, "what_it_can_show": 800, "why_this_brief": 700}
LIST_FIELDS = {"secondary_outcomes": 5, "data_or_resources_needed": 12, "approvals": 12}
ACTIONS = {
    "start": {"variant_id", "reason"}, "edit": {"brief", "reason"},
    "combine": {"variant_id", "fields", "reason"}, "discard": {"variant_id", "reason"},
    "lock": {"confirm", "reason", "proceed_reason", "acknowledged"},
    "reopen": {"reason"}, "change_gap": {"reason"},
}
FALLBACK = "hippo editable form"


def _error(message):
    raise PublicValidationError(message)


def _object(value, keys, label):
    if not isinstance(value, dict) or set(value) - set(keys):
        _error(f"Use the study brief fields for {label}.")
    return value


def _items(value, limit, label):
    if not isinstance(value, list) or len(value) > limit:
        _error(f"Use a list of up to {limit} items for {label}.")
    return value


def _texts(value, limit, label, length=350):
    return list(dict.fromkeys(text_field(item, label, length, 1) for item in _items(value, limit, label)))


def _options(value, choices, label):
    if not isinstance(value, str) or value and value not in choices:
        _error(f"Choose a recognised {label}.")
    return value


def _structured(value, fields, label, maximum=500):
    value = _object(value, fields, label)
    return {key: text_field(value.get(key, ""), f"{label} {key.replace('_', ' ')}", maximum) for key in fields}


def _grounded(value, *, risk=False):
    label = "risk" if risk else "pitfall"
    fields = {"reason", "receipts", "severity"} if risk else {"reason", "receipts"}
    value = _object(value, fields, label)
    item = {"reason": text_field(value.get("reason"), label.title(), 500, 1),
            "receipts": _texts(value.get("receipts", []), 12, "Supporting receipts", 100)}
    if risk:
        item["severity"] = _options(value.get("severity", ""), ("high", "moderate", "low"), "risk severity")
        if not item["severity"]:
            _error("Choose a severity for each risk.")
    elif not item["receipts"]:
        _error("Add a saved receipt for each known pitfall.")
    return item


def _difference(value):
    difference = _object(value, {"value", "unit", "unknown"}, "smallest meaningful difference")
    number, unknown = difference.get("value"), difference.get("unknown", False)
    unit = text_field(difference.get("unit", ""), "Smallest meaningful difference unit", 80)
    if (type(unknown) is not bool or (number is not None and
            (type(number) not in (int, float) or not 0 < number < math.inf)) or
            (unknown and (number is not None or unit))):
        _error("Enter a positive smallest meaningful difference with its unit, or mark it unknown.")
    return {"value": number, "unit": unit, "unknown": unknown}


def normalize(project, value):
    """Validate and normalise the same editable brief shape for users and model output."""
    fields = {*TEXT_FIELDS, *LIST_FIELDS, "question", "primary_outcome", "smallest_meaningful_difference",
              "route", "prior_evidence", "known_pitfalls", "feasibility", "reporting_standard", "risks"}
    value = _object(value, fields, "your project")
    brief = {key: text_field(value.get(key, ""), key.replace("_", " ").capitalize(), limit)
             for key, limit in TEXT_FIELDS.items()}
    if "\n" in value.get("title", "") or "\r" in value.get("title", ""):
        _error("Keep the study brief title on one line.")
    brief.update({key: _texts(value.get(key, []), limit, key.replace("_", " ")) for key, limit in LIST_FIELDS.items()})
    question = value.get("question", {})
    fields = study_types.for_project(project)["question_fields"]
    if isinstance(question, dict):
        fields = (*fields, *(key for key in frame.POPULATION_FIELDS if key in question))
    brief["question"] = _structured(question, fields, "Question")
    brief["primary_outcome"] = _structured(value.get("primary_outcome", {}), PRIMARY_FIELDS, "Primary outcome")
    brief["smallest_meaningful_difference"] = _difference(value.get("smallest_meaningful_difference", {}))
    brief["route"] = _options(value.get("route", ""), ROUTES, "study route")
    brief["reporting_standard"] = _options(value.get("reporting_standard", ""), REPORTING_STANDARDS, "reporting standard")
    brief["prior_evidence"] = []
    for entry in _items(value.get("prior_evidence", []), 12, "prior evidence"):
        entry = _object(entry, {"source", "quote"}, "prior evidence")
        brief["prior_evidence"].append({"source": text_field(entry.get("source"), "Published source", 100, 1),
                                        "quote": text_field(entry.get("quote"), "Exact published quotation", 1800, 1)})
    for field in ("known_pitfalls", "risks"):
        brief[field] = [_grounded(item, risk=field == "risks")
                        for item in _items(value.get(field, []), 3 if field == "risks" else 12, field.replace("_", " "))]
    feasibility = _object(value.get("feasibility", {}), {*FEASIBILITY_FIELDS, "receipts"}, "feasibility")
    brief["feasibility"] = _structured({key: val for key, val in feasibility.items() if key != "receipts"},
                                       FEASIBILITY_FIELDS, "Feasibility", 350)
    brief["feasibility"]["receipts"] = _texts(feasibility.get("receipts", []), 12, "Feasibility receipts", 100)
    return brief


def _source(value):
    value = " ".join(str(value).split()).casefold()
    return "pmid " + value if value.isdecimal() else value


def _receipt_quotes(receipts):
    quotes = set()
    for receipt in receipts:
        if receipt.get("source") and receipt.get("quote"):
            quotes.add((_source(receipt["source"]), " ".join(receipt["quote"].split())))
    return quotes


def _receipt_fields(brief, receipts):
    known = {item["id"] for item in receipts if item.get("id")}
    quotes = _receipt_quotes(receipts)
    if any((_source(row["source"]), row["quote"]) not in quotes for row in brief["prior_evidence"]):
        _error("Prior evidence must quote a saved publication receipt exactly.")
    for group in (*brief["known_pitfalls"], *brief["risks"], brief["feasibility"]):
        if set(group["receipts"]) - known:
            _error("Choose supporting receipts from the saved evidence or specialist tools.")


def _model_numbers(brief, receipts):
    hypothesis = brief["hypothesis"]
    if validation._numbers(hypothesis) and not any(
            _concept_text(hypothesis) == _concept_text(item["quote"]) for item in brief["prior_evidence"]):
        _error("A numerical claim in the hypothesis has no saved publication receipt.")
    feasibility = brief["feasibility"]
    calculations = [item for item in receipts if item.get("id") in feasibility["receipts"]
                    and item.get("tool") in ("feasibility_calc", "power") and isinstance(item.get("value"), dict)]
    for field, keys in (("time", ("timeline", "years_to_required")), ("cost_band", ("total_usd", "costs_usd")),
                        ("sample_size", ("animals", "required_charts", "required_per_group", "n_per_group", "n_total"))):
        values = [{**item, "value": {key: item["value"][key] for key in keys if key in item["value"]}}
                  for item in calculations]
        try:
            validation.check_numbers(feasibility[field], values, require_computed_counts=False)
        except validation.ReportProblems:
            _error("A feasibility number has no cited feasibility calculation or power result for that field.")


def _concept_text(value):
    return " ".join(value.casefold().split())


def _concept(value):
    words = re.findall(r"\w+", value.casefold())
    equivalents = {"mice": "mouse", "mature": "adult", "standard": "usual", "metric": "score"}
    terms = {equivalents.get(word.removesuffix("s"), word.removesuffix("s")) for word in words}
    return terms - {"a", "an", "the", "group", "test", "task", "measurement", "assessment"}


def _materially_different(left, right):
    if left["route"] != right["route"]:
        return True
    fields = (
        (left["question"]["population"], right["question"]["population"]),
        (left["question"]["comparison"], right["question"]["comparison"]),
        (left["primary_outcome"]["name"], right["primary_outcome"]["name"]),
    )
    return any(a and b and a != b for a, b in ((_concept(x), _concept(y)) for x, y in fields))


def validate_suggestions(project, variants, receipts):
    """Apply the model-only integrity rules before anything can become a suggestion."""
    variants = [normalize(project, item) for item in _items(variants, 3, "suggested briefs")]
    if len(variants) < 2 or any(not _materially_different(a, b) for a, b in combinations(variants, 2)):
        _error("Hippo must suggest two or three meaningfully different briefs.")
    for brief in variants:
        if not all(brief[key] for key in ("title", "route", "hypothesis", "what_it_can_show", "why_this_brief")):
            _error("A suggested brief is missing a title, route, hypothesis or explanation.")
        if brief["smallest_meaningful_difference"] != _difference({}):
            _error("Only the researcher can set the smallest meaningful difference.")
        if not _distinct_outcomes(brief) or not _distinct_groups(brief):
            _error("Use distinct outcomes and comparison groups for each suggested brief.")
        if brief["reporting_standard"] and brief["reporting_standard"] != ROUTES[brief["route"]]:
            _error("Choose the reporting standard for this study route.")
        brief["reporting_standard"] = ROUTES[brief["route"]]
        _receipt_fields(brief, receipts)
        _model_numbers(brief, receipts)
    return variants


def report_receipt_id(label, report, identifier):
    return f"{label}:{report['fingerprint']}:{identifier}"


def _report_receipts(report, label):
    for receipt in (report or {}).get("receipts", ()):
        base = {"id": report_receipt_id(label, report, receipt["id"]), "tool": receipt["tool"],
                "source": "", "quote": "", "title": receipt.get("title", ""), "detail": receipt.get("detail", "")}
        sources = receipt.get("sources", [])
        yield {**base, "sources": sources}
        for index, source in enumerate(sources, 1):
            yield {**base, **source, "id": f"{base['id']}:{index}"}


def context(store, project, *, basis=None):
    """Return the selected gap and current signed evidence for one brief-writing request."""
    selection = project.get("frame_selection") or {}
    ref = selection.get("ref")
    if not ref:
        return None
    lens = (basis or {}).get("lens")
    try:
        source = frame.context(store, project, ref, lens=lens)
        earlier_inputs = (basis or {}).get("inputs_fingerprint")
        if earlier_inputs and lens is None and source["inputs_fingerprint"] != earlier_inputs:
            other = next(item for item in frame.LENSES if item != source["lens"])
            previous = frame.context(store, project, ref, lens=other)
            if previous["inputs_fingerprint"] == earlier_inputs:
                source = previous
    except ValueError:
        return None
    check = frame_jobs.current_result(store, project, "check", ref, source["inputs_fingerprint"])
    challenge = frame_jobs.current_result(store, project, "challenge", ref, source["inputs_fingerprint"])
    based_on = {"search_version": project.get("search_version", 1), "opportunity_ref": ref,
                "plan_id": source["opportunity"]["plan_id"], "evidence_fingerprint": source["evidence_fingerprint"],
                "inputs_fingerprint": source["inputs_fingerprint"], "selection_revision": selection["revision"],
                "check_fingerprint": check["fingerprint"] if check else None,
                "challenge_fingerprint": challenge["fingerprint"] if challenge else None}
    if basis is None or "lens" in basis:
        based_on["lens"] = source["lens"]
    receipts = [{"id": f"know:{journey._hash(item)}", "source": "PMID " + str(item["id"]),
                 "title": item["title"], "quote": item["quote"], "tool": "frame_saved_evidence"}
                for item in source["opportunity"]["receipts"]]
    receipts.extend(_report_receipts(check, "check"))
    receipts.extend(_report_receipts(challenge, "challenge"))
    return {**source, "based_on": based_on, "check": check, "challenge": challenge, "receipts": receipts}


def binding(store, project):
    current = working_context(store, project)
    return current["based_on"] if current else None


def working_context(store, project):
    """Keep an existing brief tied to the lens used to appraise it."""
    saved = project.get("study_brief") or {}
    versions = verified_versions(project)
    record = saved.get("draft") or (versions[-1] if versions else {})
    basis = record.get("based_on")
    selected = project.get("frame_selection") or {}
    if not isinstance(basis, dict) or (basis.get("opportunity_ref"), basis.get("selection_revision")) != (
            selected.get("ref"), selected.get("revision")):
        basis = None
    return context(store, project, basis=basis)


def verified_versions(project):
    """Read the intact prefix of locked versions; never treat a draft as a lock."""
    records = (project.get("study_brief") or {}).get("versions", [])
    versions = []
    for number, version in enumerate(records, 1):
        if not isinstance(version, dict):
            break
        unsigned = {key: val for key, val in version.items() if key != "fingerprint"}
        brief = version.get("brief")
        basis = version.get("based_on")
        if isinstance(basis, dict):
            basis = [basis.get("evidence_fingerprint")]
        if (type(version.get("n")) is not int or version["n"] != number
                or not isinstance(version.get("locked_at"), str) or not version["locked_at"]
                or not isinstance(version.get("by"), str) or not version["by"]
                or not isinstance(basis, list) or not basis or any(
                    not isinstance(item, str) or not re.fullmatch(r"[a-f0-9]{64}", item) for item in basis) or
                not isinstance(brief, dict) or not brief.get("title") or version.get("fingerprint") != journey._hash(unsigned)):
            break
        if version.get("locked_by") == "Researcher" and version.get("previous_fingerprint") != (
                versions[-1]["fingerprint"] if versions else None):
            break
        versions.append(version)
    return versions


def _active(saved, versions, current):
    if not current or saved.get("draft") is not None or not versions:
        return None
    version = versions[-1]
    if (version.get("locked_by") == "Researcher" and version.get("based_on") == current["based_on"] and
            len(versions) == len(saved.get("versions", ()))):
        return version
    return None


def locked(store, project, fingerprint=None):
    """Resolve the exact current user-approved source that is eligible for Design."""
    current = _active(project.get("study_brief") or {}, verified_versions(project), working_context(store, project))
    if not current or (fingerprint is not None and current["fingerprint"] != fingerprint):
        _error("Frame needs a current locked study brief before starting Design.")
    return current


def _entry(project, brief, *, by, based_on, identifier=None, receipts=(), **details):
    return {"id": identifier or uuid4().hex, "brief": normalize(project, brief), "by": by, "edited_fields": [],
            "based_on": based_on, "receipts": list(receipts), **details}


def _fallback(project, current):
    if not current:
        return None
    fields = dict(project.get("question_structured") or {})
    fields.update({key: value for key, value in current["opportunity"]["fields"].items() if value})
    allowed = tuple(study_types.for_project(project)["question_fields"])
    if current["lens"] == "public_health":
        allowed += tuple(frame.POPULATION_FIELDS)
    brief = {"title": current["opportunity"]["title"][:TEXT_FIELDS["title"]],
             "question": {key: value for key, value in fields.items() if key in allowed},
             "primary_outcome": {"name": fields.get("outcomes", ""), "timing": fields.get("time_frame", "")}}
    return _entry(project, brief, by=FALLBACK, based_on=current["based_on"], identifier="form")


def _draft(project, saved, current):
    draft = saved.get("draft")
    if not draft or "brief" in draft:
        return draft
    # Session 1's draft copied from a legacy design is editable and carries its provenance.
    legacy = {key: draft[key] for key in ("title", "question", "secondary_outcomes", "route") if key in draft}
    legacy["title"] = legacy.get("title", "")[:TEXT_FIELDS["title"]]
    legacy["primary_outcome"] = {"name": draft["primary_outcome"]} if draft.get("primary_outcome") else {}
    legacy["reporting_standard"] = ROUTES.get(legacy.get("route"), "")
    return _entry(project, legacy, by=draft.get("by", FALLBACK), identifier="legacy", based_on=(current or {}).get("based_on"),
                  amendment_reason=draft.get("reason", ""), amendment_post_data=draft.get("amendment_post_data", False),
                  **{key: draft[key] for key in ("source_design_fingerprint", "source_design_version", "reason") if key in draft})


def _issues(current):
    challenge = (current or {}).get("challenge")
    if not challenge:
        return []
    return [{"id": journey._hash([challenge["fingerprint"], index, issue]), "reason": issue["reason"],
             "severity": issue["severity"], "receipts": [report_receipt_id("challenge", challenge, ref) for ref in issue["receipts"]]}
            for index, issue in enumerate(challenge.get("issues", ())) if issue["severity"] == "high"]


def _distinct_outcomes(brief):
    primary = brief["primary_outcome"]["name"].casefold()
    secondary = [item.casefold() for item in brief["secondary_outcomes"]]
    return primary not in secondary and len(set(secondary)) == len(secondary)


def _distinct_groups(brief):
    exposure, comparison = (brief["question"].get(key, "").casefold() for key in ("exposure", "comparison"))
    return not exposure or not comparison or exposure != comparison


def _checks(project, current, brief, *, proceed_reason="", acknowledged=()):
    brief = brief or normalize(project, {})
    check = (current or {}).get("check") or {}
    verdict = check.get("verdict", "could not check")
    issues = _issues(current)
    difference = brief["smallest_meaningful_difference"]
    rules = [
        ("primary_outcome", "Define, measure and time the primary outcome.", all(brief["primary_outcome"].values())),
        ("distinct_outcomes", "Give the primary and secondary outcomes distinct names.", _distinct_outcomes(brief)),
        ("comparison", "Use different exposure and comparison groups.", _distinct_groups(brief)),
        ("smallest_meaningful_difference", "Enter the smallest meaningful difference or mark it unknown.",
         difference["unknown"] or bool(difference["value"] and difference["unit"])),
        ("route", "Choose a route available for this study type.", brief["route"] in AVAILABLE[project["study_type"]]),
        ("reporting_standard", "Use the reporting standard for the selected study route.",
         not brief["reporting_standard"] or brief["reporting_standard"] == ROUTES.get(brief["route"])),
        ("gap_verdict", "Record why this study should proceed for an already answered gap.",
         verdict != "already answered" or bool(proceed_reason)),
        ("high_severity", "Acknowledge each high-priority issue raised by Devil's advocate.",
         all(item["id"] in acknowledged for item in issues)),
    ]
    items = [{"field": key, "message": message, "passed": passed} for key, message, passed in rules]
    warnings = [{"id": item["id"], "field": "high_severity", "message": item["reason"]} for item in issues]
    if verdict == "could not check":
        warnings.append({"id": "unsettled-gap", "field": "gap_verdict", "message": "The gap check is still unresolved."})
    return {"items": items, "missing": [item for item in items if not item["passed"]],
            "warnings": warnings, "verdict": verdict, "issues": issues}


def _merge_receipts(*sources):
    return list({item["id"]: item for source in sources for item in source}.values())


def state(store, project):
    saved = project.get("study_brief") or {}
    current = working_context(store, project)
    basis = (current or {}).get("based_on")
    versions = verified_versions(project)
    active = _active(saved, versions, current)
    variants = [item for item in saved.get("variants", ()) if item["based_on"] == basis]
    draft = _draft(project, saved, current)
    fallback = _fallback(project, current)
    shown = draft or active or fallback
    receipts = _merge_receipts((current or {}).get("receipts", ()), *(item["receipts"] for item in variants),
                               (shown or {}).get("receipts", ()))
    check = active or {}
    lens = (current or {}).get("lens")
    return {"revision": _revision(project, saved), "selection": basis["opportunity_ref"] if basis else None,
            "based_on": basis, "draft": draft, "variants": variants, "fallback": fallback,
            "lens": lens, "display_lens": frame._shortlist(store, project)["lens"],
            "versions": versions, "active": active, "receipts": receipts,
            "inputs_changed": bool((draft and draft["based_on"] != basis) or (versions and not draft and not active)),
            "checks": _checks(project, current, shown["brief"] if shown else None,
                              proceed_reason=check.get("proceed_reason", ""), acknowledged=check.get("acknowledged", ())),
            "guard": journey_changes.guard(project),
            "routes": [{"id": key, "available": key in AVAILABLE[project["study_type"]], "reporting_standard": reporting}
                       for key, reporting in ROUTES.items()]}


def _revision(project, saved):
    return saved.get("revision", 0) + (project.get("frame_selection") or {}).get("revision", 0)


def _require_revision(project, saved, revision):
    if type(revision) is not int or revision != _revision(project, saved):
        _error("Your brief changed. Reload Frame before making this change.")


def _save(store, project, saved):
    saved["revision"] = saved.get("revision", 0) + 1
    write_json(lifecycle.project_dir(store, project["id"]) / "project.json", project)


def publish_suggestions(store, project_id, variants, *, by, binding, revision, receipts=()):
    """Commit completed bounded model work only if the researcher's inputs still match."""
    with file_lock(lifecycle.project_dir(store, project_id) / "project.lock", blocking=True):
        project = lifecycle.load(store, project_id)
        saved = project.setdefault("study_brief", {"versions": [], "draft": None})
        _require_revision(project, saved, revision)
        with file_lock(lifecycle.evidence_dir(store, project) / "evidence.lock", blocking=True):
            current = working_context(store, project)
            if not current or current["based_on"] != binding:
                _error("Frame evidence changed before the suggestions finished. Review the current opportunity.")
            if _active(saved, verified_versions(project), current):
                _error("Reopen the locked study brief before drafting an alternative.")
            combined = _merge_receipts(receipts, current["receipts"])
            choices = validate_suggestions(project, variants, combined)
            if saved.get("variants"):
                saved.setdefault("variant_history", []).append(saved["variants"])
            saved["variants"] = [_entry(project, item, by=by, based_on=binding, receipts=combined) for item in choices]
            _save(store, project, saved)
    return state(store, project)


def _variant(project, saved, current, identifier):
    if identifier in (None, "form"):
        if fallback := _fallback(project, current):
            return fallback
    else:
        for entry in saved.get("variants", ()):
            if entry["id"] == identifier and entry["based_on"] == (current or {}).get("based_on"):
                return entry
    _error("Choose a draft option from the current Frame opportunity.")


def _current_draft(project, saved, current):
    draft = _draft(project, saved, current)
    if not draft or not current or draft["based_on"] != current["based_on"]:
        _error("Start a draft from the current opportunity before editing the brief.")
    return draft


def _fields(brief):
    return {path: value for field, content in brief.items()
            for path, value in (((f"{field}.{key}", value) for key, value in content.items())
                                if isinstance(content, dict) else ((field, content),))}


def _updated(project, current, draft, brief):
    brief = normalize(project, brief)
    receipts = _merge_receipts(draft.get("receipts", ()), current["receipts"])
    _receipt_fields(brief, receipts)
    original = _fields(draft["brief"])
    edits = {key for key, value in _fields(brief).items() if value != original[key]}
    provenance = {field: {path: owner for path, owner in draft[field].items() if path not in edits}
                  for field in ("combined_fields", "field_authors") if field in draft}
    return {**draft, **provenance, "brief": brief, "receipts": receipts,
            "edited_fields": sorted({*draft["edited_fields"], *edits})}


def _combine(project, saved, current, draft, payload):
    other = _variant(project, saved, current, payload.get("variant_id"))
    paths = _texts(payload.get("fields"), 40, "Fields to combine", 100)
    if not paths:
        _error("Choose at least one field to copy into the draft.")
    merged = deepcopy(draft["brief"])
    available = _fields(other["brief"])
    copied = []
    for path in paths:
        if path not in available and path not in other["brief"]:
            _error("Choose an editable field from the other brief.")
        key, _, subfield = path.partition(".")
        if subfield:
            merged[key][subfield] = deepcopy(available[path])
        else:
            merged[key] = deepcopy(other["brief"][key])
        copied.extend(field for field in available if field == path or field.startswith(path + "."))
    updated = _updated(project, current, {**draft, "receipts": _merge_receipts(draft["receipts"], other["receipts"])}, merged)
    return {**updated, "combined_fields": {**updated.get("combined_fields", {}), **dict.fromkeys(copied, other["id"])},
            "field_authors": {**updated.get("field_authors", {}), **dict.fromkeys(copied, other["by"])}}


def _reason(project, payload, draft=None):
    reason = text_field(payload.get("reason", ""), "Reason for changing the brief", 1000)
    draft = draft or {}
    if not journey_changes.guard(project)["required"] or draft.get("amendment_post_data") is True:
        reason = reason or draft.get("amendment_reason", "")
    return reason, journey_changes.require_reason(project, reason)


def _amendment(project, saved, action, reason, post_data, *, result=None):
    if reason:
        versions = verified_versions(project)
        previous = versions[-1]["fingerprint"] if versions else None
        draft = saved.get("draft") or {}
        basis = draft.get("based_on") or (versions[-1]["based_on"] if versions else {})
        upstream = basis.get("evidence_fingerprint") if isinstance(basis, dict) else None
        journey_changes._record(project, action, "frame", reason, previous or upstream, upstream,
                                post_data=post_data, result_fingerprint=result)


def _apply_draft(project, saved, current, action, payload):
    versions = verified_versions(project)
    draft = _draft(project, saved, current)
    if action == "reopen":
        if not current or not versions or draft:
            _error("Choose the current opportunity and its locked study brief before reopening it.")
        previous = versions[-1]
        if not isinstance(previous.get("based_on"), dict) or (
                previous["based_on"].get("opportunity_ref") != current["based_on"]["opportunity_ref"]):
            _error("Choose the opportunity the locked brief came from before reopening it.")
        reason, post_data = _reason(project, payload)
        saved["draft"] = _entry(project, previous["brief"], by=previous["by"], based_on=current["based_on"],
                                reopened_from=previous["fingerprint"], receipts=previous.get("receipts", ()),
                                amendment_reason=reason, amendment_post_data=post_data)
        saved["draft"]["edited_fields"] = list(previous.get("edited_fields", ()))
        for key in ("combined_fields", "field_authors"):
            if key in previous:
                saved["draft"][key] = deepcopy(previous[key])
        _amendment(project, saved, "reopen_brief", reason, post_data)
    elif action == "start":
        if _active(saved, versions, current):
            _error("Reopen the locked study brief first to create a new version.")
        entry = _variant(project, saved, current, payload.get("variant_id"))
        reason, post_data = _reason(project, payload, draft)
        journey_changes.archive_draft(saved, "Started another study brief draft")
        saved["draft"] = {**deepcopy(entry), "id": uuid4().hex, "variant_id": entry["id"],
                          "amendment_reason": reason, "amendment_post_data": post_data}
        if post_data and (reason != (draft or {}).get("amendment_reason") or not (draft or {}).get("amendment_post_data")):
            _amendment(project, saved, "edit_brief", reason, post_data)
    elif action == "discard":
        identifier = payload.get("variant_id")
        if identifier is not None:
            if identifier == "form":
                _error("The editable form is always available for the current opportunity.")
            item = _variant(project, saved, current, identifier)
            saved.setdefault("variant_history", []).append([item])
            saved["variants"] = [variant for variant in saved["variants"] if variant["id"] != identifier]
        elif draft:
            journey_changes.archive_draft(saved, "Researcher discarded the draft")
            saved["draft"] = None
        else:
            return False
    else:
        draft = _current_draft(project, saved, current)
        if action == "edit":
            updated = _updated(project, current, draft, payload.get("brief"))
        else:
            updated = _combine(project, saved, current, draft, payload)
        if updated == draft:
            return False
        reason, post_data = _reason(project, payload, draft)
        saved["draft"] = {**updated, "amendment_reason": reason, "amendment_post_data": post_data}
        if post_data and (reason != draft.get("amendment_reason") or not draft.get("amendment_post_data")):
            _amendment(project, saved, "edit_brief", reason, post_data)
    return True


def _lock(store, project, saved, current, payload):
    if payload.get("confirm") is not True:
        _error("Confirm that you want to lock this study brief.")
    versions = verified_versions(project)
    if len(versions) != len(saved["versions"]):
        _error("The locked study brief history failed its fingerprint check.")
    draft = _current_draft(project, saved, current)
    brief = deepcopy(draft["brief"])
    if not current["based_on"]["evidence_fingerprint"]:
        _error("Finish the evidence search before locking a study brief.")
    if not brief["title"]:
        _error("Enter the study brief title before locking.")
    proceed = text_field(payload.get("proceed_reason", ""), "Reason to proceed with an already answered gap", 1000)
    acknowledged = _texts(payload.get("acknowledged", []), 5, "High-priority issue acknowledgements", 64)
    checks = _checks(project, current, brief, proceed_reason=proceed, acknowledged=acknowledged)
    if set(acknowledged) - {item["id"] for item in checks["issues"]}:
        _error("The challenge changed. Acknowledge the current issues before locking the brief.")
    if checks["missing"]:
        _error(checks["missing"][0]["message"])
    reason, post_data = _reason(project, payload, draft)
    receipts = _merge_receipts(draft["receipts"], current["receipts"])
    _receipt_fields(brief, receipts)
    if not brief["reporting_standard"]:
        brief["reporting_standard"] = ROUTES[brief["route"]]
    journey_history.archive(store, project, expected=current["based_on"]["evidence_fingerprint"])
    version = {"n": len(versions) + 1, "brief": brief, "locked_at": utc_now(), "by": draft["by"],
               "locked_by": "Researcher", "edited_fields": draft["edited_fields"], "based_on": current["based_on"],
               "previous_fingerprint": versions[-1]["fingerprint"] if versions else None,
               "receipts": receipts, "proceed_reason": proceed, "acknowledged": acknowledged, "issues": checks["issues"],
               "reason": reason, **{key: draft[key] for key in ("reopened_from", "source_design_fingerprint",
                                                               "source_design_version", "combined_fields",
                                                               "field_authors") if key in draft}}
    fingerprint = journey._hash(version)
    _amendment(project, saved, "lock_brief", reason, post_data, result=fingerprint)
    saved["versions"].append({**version, "fingerprint": fingerprint})
    saved["draft"] = None
    project["stages"]["frame"] = {"status": "done", "summary": brief["title"]}


def _change_gap(store, project, saved, payload):
    previous = project.get("frame_selection") or {}
    if not previous.get("ref"):
        _error("Choose an opportunity before changing the gap.")
    reason, post_data = _reason(project, payload)
    _amendment(project, saved, "change_frame_gap", reason, post_data)
    journey_changes.archive_draft(saved, "Changed the opportunity this study answers")
    saved["draft"] = None
    if saved.get("variants"):
        saved.setdefault("variant_history", []).append(saved.pop("variants"))
    frame.park_selection(store, project, reason)
    project["stages"]["frame"] = {"status": "in progress", "summary": "Choose another opportunity to frame."}


def apply(store, project_id, payload):
    if not isinstance(payload, dict):
        _error("Choose a supported study brief action.")
    action = payload.get("action")
    if not isinstance(action, str) or action not in ACTIONS or set(payload) - ACTIONS[action] - {"action", "revision"}:
        _error("Choose a supported study brief action.")
    with file_lock(lifecycle.project_dir(store, project_id) / "project.lock", blocking=True):
        project = lifecycle.load(store, project_id)
        saved = project.setdefault("study_brief", {"versions": [], "draft": None})
        _require_revision(project, saved, payload.get("revision"))
        saved.setdefault("revision", 0)
        with file_lock(lifecycle.evidence_dir(store, project) / "evidence.lock", blocking=True):
            current = working_context(store, project)
            if action == "lock":
                _lock(store, project, saved, current, payload)
            elif action == "change_gap":
                _change_gap(store, project, saved, payload)
            elif not _apply_draft(project, saved, current, action, payload):
                return state(store, project)
            else:
                active = _active(saved, verified_versions(project), current)
                if active:
                    project["stages"]["frame"] = {"status": "done", "summary": active["brief"]["title"]}
                elif current:
                    project["stages"]["frame"] = {"status": "in progress", "summary": "Review and lock a study brief."}
            _save(store, project, saved)
    return state(store, project)
