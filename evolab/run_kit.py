"""Durable, local preparation jobs for a locked research design."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from datetime import date
import json
import logging
import math
import re
import secrets

from . import experiment_design, lifecycle, project_agent, study_types
from . import hosting
from .public_errors import validation_message
from .storage import VIRTUAL_MOUSE_STAMP, file_lock, read_json, utc_now, write_bytes, write_json

LAB_STEPS = (
    ("design", "Read the locked design", "Design registry", "prepare"),
    ("randomise", "Randomise and blind the animal groups", "Seeded allocation", "prepare"),
    ("schedule", "Build the day-by-day schedule", "Calendar builder", "prepare"),
    ("dose", "Build the body-weight dose sheet", "Dose worksheet", "prepare"),
    ("templates", "Build data-entry templates", "Analyse template builder", "prepare"),
    ("materials", "Compile the materials checklist", "Protocol checklist", "documents"),
    ("protocol", "Prepare the study protocol", "Protocol builder", "documents"),
    ("ethics", "Draft the animal ethics application", "Ethics draft", "documents"),
    ("stats", "Recheck power and the analysis plan", "Stats checker", "helpers"),
    ("ethics-check", "Check reporting and animal-reduction options", "Ethics checker", "helpers"),
    ("virtual-mouse", "Check the expected range for each group", "Virtual mouse", "helpers"),
)
CLINICAL_STEPS = (
    ("protocol", "Prepare the chart-review protocol", "Protocol builder", "documents"),
    ("chart-pull", "Build the chart-pull checklist", "Chart-pull checklist", "prepare"),
    ("case-report", "Prepare the case report form", "Form builder", "prepare"),
    ("data-dictionary", "Build the data dictionary", "Data dictionary", "prepare"),
    ("ethics", "Draft the clinical ethics application", "Ethics draft", "documents"),
    ("expected-rates", "Check expected event rates", "Rates checker", "helpers"),
)
ACTIVE = {"running", "stopping"}
TYPES = {
    "csv": "text/csv; charset=utf-8", "ics": "text/calendar; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pdf": "application/pdf", "json": "application/json; charset=utf-8",
}
UNBLINDING_FILES = {"restricted-allocation-key.csv", "restricted-dose-worksheet.xlsx"}
LOG = logging.getLogger(__name__)


def _step(spec):
    identifier, title, tool, group = spec
    return {"id": identifier, "title": title, "tool": tool, "group": group, "status": "queued",
            "inputs": {}, "outputs": {}, "started": None, "finished": None, "error": None, "attempt": 0}


def _folder(store, project):
    return lifecycle.project_dir(store, project["id"]) / "run-kit"


def _version(store, project):
    versions = experiment_design.state(store, project["id"])["versions"]
    return versions[-1] if versions else None


def _run_file(folder, identifier):
    if not isinstance(identifier, str) or not re.fullmatch("[a-f0-9]{16}", identifier):
        raise FileNotFoundError("Run kit")
    return folder / identifier / "state.json"


def _read(folder, identifier):
    return read_json(_run_file(folder, identifier))


def _latest(folder):
    marker = folder / "latest.json"
    return _read(folder, read_json(marker)["id"]) if marker.is_file() else None


def _save(folder, run):
    run["updated"] = utc_now()
    write_json(_run_file(folder, run["id"]), run)


def _view(project, version, run=None):
    if project["study_type"] == study_types.CLINICAL:
        steps = [{**_step(spec), "placeholder": True} for spec in CLINICAL_STEPS]
        return {"available": False, "study_type": study_types.CLINICAL, "design_version": None,
                "run": None, "steps": steps}
    public = None
    if run:
        public = {key: value for key, value in run.items() if key not in ("seed", "steps")}
        public["current"] = bool(version and run["fingerprint"] == version["fingerprint"])
        public["steps"] = []
        for step in run["steps"]:
            outputs = {key: value for key, value in step["outputs"].items() if key != "dry_run"}
            if dry_run := step["outputs"].get("dry_run"):
                entries = forecast_entries(dry_run, version if public["current"] else None)
                outputs.update(_forecast_findings(entries))
            public["steps"].append({**step, "outputs": outputs})
    return {"available": version is not None, "study_type": project["study_type"],
            "design_version": version["version"] if version else None, "steps": [],
            "run": public}


def _note(store, project, run, step, text, event=None):
    event = event or step["status"]
    project_agent._record(
        store, project, step["title"], step["tool"], text,
        data_kind=step["outputs"].get("data_kind"),
        entry_id=f"run-kit:{run['id']}:{step['id']}:{step['attempt']}:{event}",
    )


def _interrupt(store, project, folder, run, reason):
    for step in run["steps"]:
        if step["status"] == "running":
            _note(store, project, run, step, reason, "interrupted")
            step.update(status="queued", started=None, finished=None)
    run.update(status="stopped", message=reason)
    _save(folder, run)
    return run


def _recover(store, project, folder, run):
    if run and run["status"] in ACTIVE:
        try:
            with file_lock(folder / "worker.lock"):
                return _interrupt(store, project, folder, run, "The last run ended before it finished. Resume the unfinished steps.")
        except BlockingIOError:
            pass
    return run


def state(store, project):
    if project["study_type"] != study_types.DEFAULT:
        return _view(project, None)
    folder = _folder(store, project)
    if not (folder / "latest.json").is_file():
        return _view(project, _version(store, project))
    with file_lock(folder / "state.lock", blocking=True):
        run = _recover(store, project, folder, _latest(folder))
        return _view(project, _version(store, project), run)


def _start_date(value):
    if value in (None, ""):
        return None
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("Choose a valid experiment start date.")
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as error:
        raise ValueError("Choose a valid experiment start date.") from error


def _current_version(store, project):
    if project["study_type"] != study_types.DEFAULT:
        raise ValueError("Clinical run kits are coming soon.")
    version = _version(store, project)
    if not version:
        raise ValueError("Lock your lab design before preparing a run kit.")
    return version


@contextmanager
def _locked_job(store, project, folder):
    with file_lock(folder.parent / "project.lock", blocking=True):
        project = lifecycle.load(store, project["id"])
        version = _current_version(store, project)
        with file_lock(folder / "state.lock", blocking=True):
            yield project, version


def _selected(run, payload):
    if not run or payload.get("run_id") != run["id"]:
        raise ValueError("The kit changed. Reload the project before updating it.")
    return run


def _step_by_id(run, identifier):
    target = next((step for step in run["steps"] if step["id"] == identifier), None)
    if not target:
        raise ValueError("Choose an existing run-kit step.")
    return target


def _launch(store, project, folder, version, run, owner, selected=None):
    hosting.start_worker(store, _worker, store, project, folder, version, run["id"], owner, selected,
                         name=f"run-kit-{run['id']}")


def start(store, project, payload):
    start_date = _start_date(payload.get("start_date"))
    seed = payload.get("seed")
    if seed is not None and (type(seed) is not int or not 0 <= seed <= 2**32 - 1):
        raise ValueError("Enter a whole-number seed from 0 to 4294967295.")
    folder = _folder(store, project)
    owner = ExitStack()
    try:
        with _locked_job(store, project, folder) as (project, version):
            previous = _recover(store, project, folder, _latest(folder))
            if previous and previous["status"] in ACTIVE:
                return _view(project, version, previous)
            owner.enter_context(file_lock(folder / "worker.lock"))
            run = {"id": secrets.token_hex(8), "fingerprint": version["fingerprint"], "design_version": version["version"],
                   "seed": seed if seed is not None else secrets.randbits(32), "start_date": start_date, "created": utc_now(),
                   "status": "running", "message": "Preparing the locked design.", "steps": [_step(spec) for spec in LAB_STEPS]}
            _save(folder, run)
            write_json(folder / "latest.json", {"id": run["id"]})
            _launch(store, project, folder, version, run, owner)
    except BaseException:
        owner.close()
        raise
    return _view(project, version, run)


def stop(store, project, payload):
    folder = _folder(store, project)
    with _locked_job(store, project, folder) as (project, version):
        run = _selected(_recover(store, project, folder, _latest(folder)), payload)
        if run["status"] == "running":
            run.update(status="stopping", message="Stopping after the active steps return.")
            _save(folder, run)
        return _view(project, version, run)


def retry(store, project, payload):
    folder = _folder(store, project)
    owner = ExitStack()
    try:
        with _locked_job(store, project, folder) as (project, version):
            run = _selected(_recover(store, project, folder, _latest(folder)), payload)
            if run["fingerprint"] != version["fingerprint"]:
                raise ValueError("The design changed. Prepare a new kit for the current lock.")
            if run["status"] in ACTIVE:
                raise ValueError("Let the current run stop or finish before retrying.")
            target = _step_by_id(run, payload["step_id"]) if payload.get("step_id") is not None else None
            if "start_date" in payload:
                if not target or target["id"] != "schedule":
                    raise ValueError("Update the start date on the schedule step.")
                run["start_date"] = _start_date(payload["start_date"])
            candidates = [target] if target else run["steps"]
            steps = [step for step in candidates if step["status"] in {"queued", "failed"}]
            if not steps:
                raise ValueError("Choose a failed or unfinished step to retry.")
            owner.enter_context(file_lock(folder / "worker.lock"))
            for step in steps:
                step.update(status="queued", started=None, finished=None, outputs={}, error=None)
            run.update(status="running", message="Resuming the selected preparation steps.")
            _save(folder, run)
            _launch(store, project, folder, version, run, owner, target["id"] if target else None)
    except BaseException:
        owner.close()
        raise
    return _view(project, version, run)


def _finish(run):
    for status in ("queued", "failed", "needs approval"):
        if any(step["status"] == status for step in run["steps"]):
            return {"queued": "stopped"}.get(status, status)
    return "done"


def approve(store, project, payload):
    folder = _folder(store, project)
    with _locked_job(store, project, folder) as (project, version):
        run = _selected(_recover(store, project, folder, _latest(folder)), payload)
        if run["fingerprint"] != version["fingerprint"]:
            raise ValueError("The design changed. Prepare an ethics draft for the current lock.")
        if payload.get("step_id") != "ethics":
            raise ValueError("Only the ethics draft needs a release decision.")
        step = _step_by_id(run, "ethics")
        if step["status"] != "needs approval":
            raise ValueError("There is no draft waiting for release.")
        step.update(status="done", approved_at=utc_now())
        _note(store, project, run, step, "Researcher released the draft for local download.", "release")
        if run["status"] not in ACTIVE:
            run.update(status=_finish(run), message=None)
        _save(folder, run)
        return _view(project, version, run)


def template_record(store, project, kit_id):
    try:
        run = _read(_folder(store, project), kit_id)
    except FileNotFoundError:
        return None
    template = _step_by_id(run, "templates")
    dry = _step_by_id(run, "virtual-mouse")
    result = dry["outputs"].get("dry_run") if dry["status"] == "done" else None
    return {"id": run["id"], "fingerprint": run["fingerprint"], "seed": run["seed"],
            "templates": [file["filename"] for file in template["outputs"].get("files", [])] if template["status"] == "done" else [],
            "dry_run": {**result, "finished": dry["finished"]} if result is not None else None}


def download(store, project, identifier, filename, *, confirmed=False):
    folder = _folder(store, project)
    run = _read(folder, identifier)
    for step in run["steps"]:
        if any(file["filename"] == filename for file in step["outputs"].get("files", [])):
            if step["status"] != "done":
                raise ValueError("Release the local ethics draft before downloading it.")
            path = _run_file(folder, identifier).parent / "files" / filename
            if filename in UNBLINDING_FILES and confirmed is not True:
                raise ValueError("Confirm the investigator-only allocation key download in the run kit.")
            raw = path.read_bytes()
            if filename in UNBLINDING_FILES:
                project_agent.record_allocation_download(store, project["id"], identifier)
            from .export_files import kit_download
            return kit_download(filename, raw), TYPES[filename.rsplit(".", 1)[-1]]
    raise FileNotFoundError("Run kit output")


def _stats(version):
    from . import design_workflow, lab_analysis

    design = version["design"]
    findings = []
    attention = False
    allowed = study_types.get(study_types.DEFAULT)["allowed_analyses"]
    try:
        plan = list(lab_analysis._plan(design, allowed))
    except ValueError as error:
        findings.append(str(error))
        attention = True
    else:
        findings.extend(f"{row['outcome']} · {row['test']} · {row['assessment_time']}" for row, _ in plan)
        if any(method == "blocked_linear_model" for _, method in plan):
            attention = True
            findings.append("The sample-size calculation assumes independent groups. The locked blocked analysis needs a separate power review.")
    if not lab_analysis.animal_level_supported(design):
        attention = True
        findings.append("Analyse needs individual-animal allocation. Ask a statistician to review clustered experimental units.")
    saved = design.get("power") or {}
    inputs = saved.get("inputs")
    if not inputs:
        attention = True
        findings.append("There are no saved effect and animal-variability assumptions to recompute power.")
    else:
        checked = design_workflow._power_estimate(design, inputs)
        sample = checked.get("n_per_group")
        if sample is not None and sample == design.get("n_per_group"):
            findings.append(f"Saved assumptions reproduce the locked enrolment of {sample} per group.")
        else:
            attention = True
            findings.append(checked.get("message") or "The saved assumptions do not reproduce the locked sample size.")
        if inputs.get("mode") != "manual":
            findings.append("This recalculation uses the original saved inputs. Review publication support separately in Simulate.")
    return {"summary": "Checked the design using the locked analysis methods and saved power inputs.",
            "verdict": "Review needed" if attention else "Checks passed", "findings": findings}, {}


def _ethics_check(version):
    design = version["design"]
    checklist = experiment_design._arrive(design)
    outstanding = [f"{item['item']} · {item['detail']}" for item in checklist if item["status"] == "missing"]
    outstanding.extend(f"{key.capitalize()} · Supply the study-specific justification."
                       for key in experiment_design.WELFARE_FIELDS if not design.get(key))
    options = ["Check whether suitable existing samples or data can answer any secondary question before collecting more."]
    if len(design["time_points"]) > 1:
        options.append("Review whether the approved repeated measurements can use the same animals at each compatible visit.")
    if design["power"]:
        options.append("Review the locked effect, variability and attrition assumptions before requesting animals.")
    return {"summary": "Checked the ARRIVE plan and identified options to discuss with the welfare and statistics teams.",
            "verdict": "Review needed" if outstanding else "Planning items recorded",
            "findings": [*outstanding, *options]}, {}


def _kit_visit(design, plan):
    visits = design["time_points"]
    return plan["assessment_time"] if plan["assessment_time"] in visits else (visits[-1] if visits else "")


def _with_model(entry, design, arm, query):
    from . import design_workflow, virtual_mouse

    if query["day"] is None:
        return {**entry, "model_forecast": None}
    try:
        fitted, reason, _ = design_workflow._fitted_ef(design, arm, query)
    except (OSError, ValueError):
        fitted, reason = None, "The fitted EF model could not be verified."
    if not fitted:
        return {**entry, "model_forecast": None, "model_note": reason}
    try:
        context = virtual_mouse._context(query)
    except ValueError as error:
        return {**entry, "model_forecast": None, "model_note": str(error)}
    row = {**entry, "model_forecast": fitted, "query": context, "scale": context["scale"]}
    if not row.get("prediction_interval"):
        row.update(status="fitted", effect=fitted["effect"], reason="Supported point forecast from the fitted EF model.")
    return row


def forecast_entries(dry_run, version):
    """Present existing forecasts and add descriptive model estimates to older kits."""
    from . import design_workflow, virtual_mouse

    entries = dry_run["entries"]
    if not version:
        return entries
    design = version["design"]
    visits = {plan["outcome"]: _kit_visit(design, plan) for plan in design["analysis_plan"]}
    arms = {arm["name"]: arm for arm in design["arms"][1:]}
    rows = []
    for row in entries:
        arm = arms.get(row["group"])
        if ("model_forecast" not in row and arm and row["comparator"] == design["arms"][0]["name"]
                and visits.get(row["outcome"]) == row["visit"]):
            query = design_workflow._arm_query(design, arm, row["outcome"], virtual_mouse._day(row["visit"]),
                                               arm["cumulative_dose_mg_kg"], arm["coexposure"])
            row = _with_model(row, design, arm, query)
            if row["model_forecast"]:
                row["forecast_note"] = "Model estimate generated for this view after the original dry run. This model comparison is descriptive."
        rows.append(row)
    return rows


def split_forecasts(entries):
    supported, missing = [], []
    for entry in entries:
        if entry.get("status") == "reference":
            continue
        if entry.get("model_forecast") or entry.get("prediction_interval"):
            supported.append(entry)
        else:
            missing.append((entry.get("model_note") or entry.get("reason") or "No comparable forecast evidence.").rstrip("."))
    return supported, len(missing), list(dict.fromkeys(missing))


def _display_effect(value):
    shown = f"{value:.1f}"
    if abs(float(shown)) >= 100:
        return f"{float(f'{value:.3g}'):.0f}"
    return shown if float(shown) else "0.0"


def _forecast_findings(entries):
    supported, unavailable_count, unavailable_reasons = split_forecasts(entries)
    scales = {"percentage_points": "percentage points", "percent_change": "% change", "log2_fold": "log₂ fold change"}
    findings = []
    for item in supported:
        label = f"{item['outcome']} · {item['visit']} · {item['group']} vs {item['comparator']}"
        units = scales.get(item["scale"], item.get("unit") or "")
        notes = []
        model = item.get("model_forecast")
        if model:
            check = model["validation"]
            notes.append(f"Fitted EF point forecast {_display_effect(model['effect'])} {units} "
                         f"from {model['training_studies']} training studies. Held-out mean absolute error "
                         f"{_display_effect(check['mae'])} {units} across {check['visits']} visits "
                         f"in {check['studies']} {'study' if check['studies'] == 1 else 'studies'} "
                         f"({_display_effect(check['null_mae'])} for a no-effect forecast). "
                         "The fitted model assumes a persistent drug effect. A prediction interval is unavailable.")
            if item.get("forecast_note"):
                notes.append(item["forecast_note"])
        interval = item.get("prediction_interval")
        if interval and all(math.isfinite(value) for value in interval):
            lo, hi = interval
            conditional = "conditional " if item.get("case") == "additive" else ""
            prefix = "Separate evidence-based " if model else ""
            count = len(item.get("studies") or [])
            notes.append(f"{prefix}{conditional}95% prediction interval {_display_effect(lo)} to {_display_effect(hi)} "
                         f"{units} · {count} contributing {'publication' if count == 1 else 'publications'}.")
            notes.extend(filter(None, (item.get("assumption"), *(item.get("warnings") or []))))
        findings.append(f"{label} · {' '.join(notes)}")
    if unavailable_count:
        noun = "comparison" if unavailable_count == 1 else "comparisons"
        reason = " · ".join(unavailable_reasons)
        unavailable = f"No prediction available for {unavailable_count} {noun} ({reason})"
        if not supported:
            return {"summary": unavailable, "verdict": "", "findings": []}
        findings.append(unavailable)
    return {"summary": f"Found supported forecasts for {len(supported)} locked comparisons.",
            "verdict": "Forecasts available" if supported else "No supported forecasts", "findings": findings}


def _dry_run(store, project, version, stopped):
    from . import design_workflow, virtual_mouse

    design = version["design"]
    folder, papers = design_workflow.current_evidence(store, project)
    records = virtual_mouse.records(folder, papers)
    calibration = virtual_mouse.calibrated_context(store.root)
    entries = []
    for plan in design["analysis_plan"]:
        outcome = plan["outcome"]
        visit = _kit_visit(design, plan)
        day = virtual_mouse._day(visit)
        comparator = design["arms"][0]["name"]
        entries.append({"group": comparator, "comparator": comparator, "outcome": outcome, "visit": visit, "day": day,
                        "status": "reference", "reason": "Reference group for the reported differences.",
                        "query": {}, "effect": None, "prediction_interval": None, "studies": []})
        for arm in design["arms"][1:]:
            if stopped():
                return {}, {}
            query = design_workflow._arm_query(design, arm, outcome, day, arm["cumulative_dose_mg_kg"], arm["coexposure"])
            if day is None:
                prediction = {"status": "missing inputs", "reason": "The locked visit needs an explicit day or week."}
            else:
                prediction = virtual_mouse.predict(records, query, calibration)
            entry = {"group": arm["name"], "comparator": comparator, "outcome": outcome, "visit": visit, "day": day,
                     "query": prediction.get("query") or query,
                     **{key: prediction.get(key) for key in ("status", "reason", "effect", "prediction_interval",
                        "scale", "unit", "case", "assumption", "studies", "warnings", "records")}}
            entries.append(_with_model(entry, design, arm, query))
    report = {"data_kind": VIRTUAL_MOUSE_STAMP, "design_fingerprint": version["fingerprint"],
              "prepared_at": utc_now(), "entries": entries}
    name = "SIMULATED-virtual-mouse-dry-run.json"
    return {**_forecast_findings(entries),
            "data_kind": VIRTUAL_MOUSE_STAMP, "dry_run": report}, {
        name: (json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode(),
    }


def _tools(store, project, version, run, step_id, stopped):
    from . import run_kit_artifacts

    if step_id == "design":
        design = version["design"]
        return {"summary": f"Opened locked design version {version['version']}.",
                "findings": [design["title"], f"Primary outcome · {design['primary_outcome']}",
                             f"Groups · {', '.join(arm['name'] for arm in design['arms'])}"]}, {}
    if step_id == "stats":
        return _stats(version)
    if step_id == "ethics-check":
        return _ethics_check(version)
    if step_id == "virtual-mouse":
        return _dry_run(store, project, version, stopped)
    if step_id == "schedule" and not run["start_date"]:
        raise ValueError("Choose an experiment start date, then retry to build the calendar.")
    return run_kit_artifacts.build(step_id, version, kit_id=run["id"], seed=run["seed"], start_date=run["start_date"])


def _file_label(filename):
    suffix = filename.rsplit(".", 1)[-1]
    parts = filename.rsplit(".", 1)[0]
    if parts.startswith("run-kit-"):
        names = {"continuous": "Continuous measurements template", "qpcr": "qPCR template", "western": "Western blot template"}
        return f"{names[parts.rsplit('-', 1)[-1]]} ({suffix.upper()})"
    restricted = parts.startswith("restricted-")
    title = parts.removeprefix("restricted-").replace("-", " ")
    prefix = "Investigator only · " if restricted else ""
    return f"{prefix}{title[0].upper() + title[1:]} ({suffix.upper()})"


def _work_step(store, project, folder, version, identifier, step_id):
    state_lock = folder / "state.lock"
    with file_lock(state_lock, blocking=True):
        run = _read(folder, identifier)
        if run["status"] != "running":
            return
        step = _step_by_id(run, step_id)
        if step["status"] != "queued":
            return
        inputs = {"design_version": version["version"], "fingerprint": version["fingerprint"]}
        if step_id == "schedule":
            inputs["start_date"] = run["start_date"]
        step.update(status="running", started=utc_now(), attempt=step["attempt"] + 1, inputs=inputs)
        _save(folder, run)

    def stopped():
        return _read(folder, identifier)["status"] != "running"

    error = None
    try:
        output, files = _tools(store, project, version, run, step_id, stopped)
    except ValueError as problem:
        error = validation_message(problem, "The tool could not use these inputs.")
    except Exception:
        LOG.error("Run-kit tool failed: %s", step_id)
        error = "The tool could not finish. Retry this step."
    with file_lock(state_lock, blocking=True):
        run = _read(folder, identifier)
        if run["status"] != "running":
            return
        step = _step_by_id(run, step_id)
        if error is None:
            try:
                for filename, raw in files.items():
                    if not re.fullmatch(r"[a-zA-Z0-9-]+\.[a-z]+", filename) or filename.rsplit(".", 1)[-1] not in TYPES:
                        raise ValueError("Invalid tool artifact name.")
                    write_bytes(_run_file(folder, identifier).parent / "files" / filename, raw)
                output["files"] = [{"filename": name, "label": _file_label(name)} for name in files]
            except (OSError, ValueError):
                LOG.error("Could not save run-kit output: %s", step_id)
                error = "The output could not be saved to the workspace. Check available storage and retry."
        status = "failed" if error else "needs approval" if step_id == "ethics" else "done"
        step.update(status=status, finished=utc_now(), outputs={} if error else output, error=error)
        _note(store, project, run, step, error or output["summary"])
        _save(folder, run)


def _worker(store, project, folder, version, identifier, owner, selected=None):
    with owner:
        try:
            pending = [step for step in _read(folder, identifier)["steps"]
                       if step["status"] == "queued" and (selected is None or selected == step["id"])]
            for step in pending:
                if step["group"] != "helpers":
                    _work_step(store, project, folder, version, identifier, step["id"])
            with ThreadPoolExecutor(max_workers=3, thread_name_prefix="run-kit-helper") as helpers:
                tasks = [helpers.submit(_work_step, store, project, folder, version, identifier, step["id"])
                         for step in pending if step["group"] == "helpers"]
                for task in tasks:
                    task.result()
            with file_lock(folder / "state.lock", blocking=True):
                run = _read(folder, identifier)
                if run["status"] == "stopping":
                    _interrupt(store, project, folder, run, "Stopped. Completed outputs were kept.")
                else:
                    run.update(status=_finish(run), message=None)
                    _save(folder, run)
        except Exception:
            LOG.error("Run kit could not finish")
