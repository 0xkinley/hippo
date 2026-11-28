"""Coordinate background proposals and evidence-based simulations of a locked design."""
import csv
import io
import math
import re
from uuid import uuid4

from . import brief_design, dox_ef_model, evidence, experiment_design, know_job, lifecycle, opportunity_plan, study_types, virtual_mouse
from . import hosting, request_jobs
from .public_errors import PublicValidationError, validation_message
from .spreadsheet import csv_cell as _csv_cell
from .storage import file_lock, read_json, utc_now, write_bytes, write_json


def current_evidence(store, project):
    included = {r["pmid"]: r["digest"] for r in know_job.included_sources(store, project)}
    folder = lifecycle.project_dir(store, project["id"])
    rows = evidence.current_rows(lifecycle.evidence_dir(store, project), included)
    return folder, rows


def design_context(folder, rows, *, full_text_folder=None):
    report = evidence.gap_map(rows)
    if full_text_folder is not None:
        from . import full_text_evidence

        full_text_evidence.apply(report, full_text_folder, rows)
    matrix = report["matrix"]
    opportunity_plan.attach(folder, matrix)
    return matrix


def _finished_review(store, identifier, *, brief=None):
    state = know_job.status(store, identifier)
    if state["status"] != "done" and not (brief and state.get("coverage")):
        raise ValueError("Finish the evidence search before changing this design.")


def proposal_status(folder):
    path = folder / "design-job.json"
    with file_lock(folder / "design-job.lock", blocking=True):
        record = read_json(path) if path.exists() else {"status": "idle", "message": ""}
        if record["status"] == "running":
            try:
                with file_lock(folder / "design-worker.lock"):
                    record.update(status="error", message="The proposal run was interrupted. Request designs again.")
                    write_json(path, record)
            except BlockingIOError:
                pass
        return request_jobs.with_rate_message(record)


def start_proposal(store, project, payload):
    identifier = project["id"]
    brief_fingerprint = payload.get("brief_fingerprint")
    from_brief = "brief_fingerprint" in payload
    if from_brief and (not isinstance(brief_fingerprint, str) or not re.fullmatch(r"[a-f0-9]{64}", brief_fingerprint)):
        raise PublicValidationError("Choose a locked study brief in Frame before starting Design.")

    def checked_evidence(current):
        brief = brief_design.current(store, current, brief_fingerprint) if from_brief else None
        _finished_review(store, identifier, brief=brief)
        plan_id = brief["based_on"]["plan_id"] if brief else payload.get("plan_id")
        if brief and "plan_id" in payload and payload["plan_id"] != plan_id:
            raise PublicValidationError("This opportunity does not match the locked study brief.")
        folder, rows = current_evidence(store, current)
        matrix = design_context(folder, rows, full_text_folder=lifecycle.evidence_dir(store, current))
        if not brief:
            cell = next((cell for row in matrix["rows"] for cell in row["cells"]
                         if plan_id and cell["review"].get("plan_id") == plan_id), None)
            if cell is None:
                raise ValueError("Choose a current opportunity from the evidence map.")
            if cell.get("gap_resolved"):
                raise ValueError("This comparison has a full-text citation. Open Know to review the source.")
        experiment_design._gap(matrix, plan_id, rows, brief=brief)
        return folder, rows, matrix, brief, plan_id

    def recheck():
        _, latest_rows, _, _, _ = checked_evidence(lifecycle.load(store, identifier))
        return latest_rows

    folder, rows, matrix, brief, plan_id = checked_evidence(project)
    options = {**payload, "plan_id": plan_id}
    file = folder / "design-job.json"
    with file_lock(folder / "design-job.lock", blocking=True):
        owner = file_lock(folder / "design-worker.lock")
        try:
            owner.__enter__()
        except BlockingIOError:
            job = read_json(file)
            if job["plan_id"] != plan_id or job.get("brief_fingerprint") != brief_fingerprint:
                raise ValueError("Another comparison is being reviewed. Wait for its proposals.")
            return job
        try:
            experiment_design._revision(experiment_design.state(store, identifier), options)
            job = {"status": "running", "plan_id": plan_id, "started": utc_now(),
                   "message": "Requesting candidate designs for the selected comparison and citations."}
            if brief:
                job["brief_fingerprint"] = brief_fingerprint
                job["message"] = "Preparing editable candidate designs from the locked study brief."
            write_json(file, job)
            def run():
                try:
                    with request_jobs.queue_ai_calls(file):
                        state = experiment_design.propose(store, identifier, options, matrix, rows, recheck=recheck,
                                                          brief=brief, legacy_client=not from_brief)
                    done = {"status": "done", "message": state["notice"] or "Candidate designs are ready."}
                except Exception as error:
                    done = {"status": "error", "message": validation_message(
                        error, "The proposal run could not finish. Request designs again.")}
                try:
                    write_json(file, {**job, **done, "finished": utc_now()})
                finally:
                    owner.__exit__(None, None, None)
            hosting.start_worker(store, run, name="design-proposals")
        except BaseException:
            owner.__exit__(None, None, None)
            raise
    return job


def brief_context(store, project, fingerprint):
    version = brief_design.current(store, project, fingerprint)
    folder, rows = current_evidence(store, project)
    matrix = design_context(folder, rows, full_text_folder=lifecycle.evidence_dir(store, project))
    gap, refs = experiment_design._gap(matrix, version["based_on"]["plan_id"], rows, brief=version)
    return version, gap, refs


def brief_candidate(store, project, fingerprint):
    return experiment_design.brief_candidate(*brief_context(store, project, fingerprint))


def save_design(store, project, payload, locking):
    from . import journey

    raw = payload.get("design")
    if not isinstance(raw, dict):
        raise ValueError("Supply a proposed design to review.")
    project = lifecycle.load(store, project["id"])
    brief = experiment_design.bound_brief(store, project, raw)
    _finished_review(store, project["id"], brief=brief)
    folder, rows = current_evidence(store, project)
    know_folder = lifecycle.evidence_dir(store, project)
    estimate = design_power(store, project, payload) if payload.get("power_inputs") is not None else None
    forecast = estimate and estimate["inputs"]["mode"] != "manual"
    basis = journey.evidence_source(store, project) if forecast else None
    operation = experiment_design.lock if locking else experiment_design.save
    records = virtual_mouse.records(folder, rows, include_calibration=False)["quantitative"]
    publications = {r["pmid"]: r for r in know_job.included_sources(store, project)}

    def recheck():
        current = lifecycle.load(store, project["id"])
        brief = experiment_design.bound_brief(store, current, raw)
        _finished_review(store, project["id"], brief=brief)
        current_folder, current_rows = current_evidence(store, current)
        current_matrix = design_context(current_folder, current_rows, full_text_folder=lifecycle.evidence_dir(store, current))
        experiment_design._gap(current_matrix, raw.get("plan_id"), current_rows, brief=brief)
        current_source = journey.evidence_source(store, current) if forecast else None
        if forecast and (current_rows != rows or (basis or {}).get("fingerprint") != (current_source or {}).get("fingerprint")):
            raise ValueError("The evidence changed during the power calculation. Recalculate with the current evidence.")
        return current_rows

    saved = operation(store, project["id"], payload, design_context(folder, rows, full_text_folder=know_folder),
                      rows, power_result=estimate, recheck=recheck)
    return {**_design_overlaps(store, project, saved, records, publications), **brief_design.present(store, project)}


def _arm_query(design, arm, endpoint, day, dose, coexposure):
    return {"endpoint": endpoint, "species": design["species"], "exposure": arm["intervention"] or coexposure,
            "coexposure": coexposure if arm["intervention"] else "", "comparator": design["arms"][0]["name"],
            "dose_mg_kg": dose, "day": day, "strain": design["strain"], "sex": design["sex"]}


def _published_design_overlap(design, records, publications, *, prior=(), brief=None):
    """Find one published cohort that measured every planned contrast at the main visit or within one day."""
    if prior and (nearby := _brief_methods_overlap(design, prior, brief)):
        return nearby
    if not design.get("time_points"):
        return None
    planned_day = virtual_mouse._day(design["time_points"][-1])
    if planned_day is None:
        return None
    common = None
    for arm in design["arms"][1:]:
        dose = arm["cumulative_dose_mg_kg"]
        query = _arm_query(design, arm, design["primary_outcome"], planned_day, dose, arm["coexposure"])
        if design.get("brief_fingerprint"):
            if virtual_mouse._norm(query["species"]) == "mice":
                query["species"] = "mouse"
            query["comparator"] = design["arms"][0]["intervention"] or query["comparator"]
        try:
            query = virtual_mouse._context(query)
        except ValueError:
            return None
        cohorts = {(r["pmid"], r["cohort_id"], r["day"]) for r in records
                   if r["pmid"] in publications and r["day"] is not None and abs(r["day"] - planned_day) <= 1
                   and r["dose_mg_kg"] == dose and r["dose_status"] != "unreported"
                   and all(not query[field] or virtual_mouse._norm(r.get(field)) == virtual_mouse._norm(query[field])
                           for field in ("strain", "sex"))
                   and virtual_mouse._comparable(r, query)}
        common = cohorts if common is None else common & cohorts
        if not common:
            return None
    pmid, _, day = min(common, key=lambda r: (abs(r[2] - planned_day), r))
    paper = publications[pmid]
    label = ", ".join(part for part in (paper.get("author"), paper.get("date")) if part)
    result = {"pmid": pmid, "label": label or f"PMID {pmid}", "day": day, "planned_day": planned_day}
    if brief and pmid in brief_design.publication_ids(brief):
        result["from_brief"] = True
    return result


def _brief_methods_overlap(design, prior, brief):
    from .agents.novelty import _canonical

    if "inclusion" in design:
        fields = {"population": design["inclusion"], "exposure": design["exposure"],
                  "comparator": design["comparison"], "outcome": design["outcome"].partition("\n")[0],
                  "timing": design["outcome_window"]}
    elif len(design["arms"]) == 2:
        control, arm = design["arms"]
        fields = {key: design[key] for key in ("species", "strain", "sex", "age")}
        fields.update(exposure=arm["intervention"], coexposure=arm["coexposure"],
                      comparator=control["intervention"] or control["name"], outcome=design["primary_outcome"],
                      timing=design["time_points"][-1] if design["time_points"] else "")
        population = brief["brief"]["question"].get("population", "")
        if _canonical("species", population) != _canonical("species", fields["species"]):
            fields["population"] = population
        if arm["cumulative_dose_mg_kg"] is not None:
            fields["dose"] = f"{arm['cumulative_dose_mg_kg']:g} mg/kg"
    else:
        return None
    if not all(fields[k] for k in ("exposure", "comparator", "outcome", "timing")):
        return None
    if not (fields.get("population") or fields.get("species")):
        return None
    for source in prior:
        if all((not value and key not in {"coexposure", "dose"}) or
               _canonical(key, value) == _canonical(key, source["fields"].get(key, ""))
               for key, value in fields.items()):
            return {"pmid": source["pmid"], "label": source["label"],
                    "scope": "brief_main_comparison", "from_brief": True}
    return None


def brief_overlap(store, project, design, fingerprint):
    version = brief_design.recorded_version(project, fingerprint)
    prior = brief_design.published_comparisons(store, project, version)
    return _published_design_overlap(design, [], {}, prior=prior, brief=version)


def design_state(store, project):
    state = experiment_design.state(store, project["id"])
    state = {**state, **brief_design.present(store, project)}
    if not (state["versions"] or state["draft"] or state["candidates"]):
        return state
    folder, rows = current_evidence(store, project)
    records = virtual_mouse.records(folder, rows, include_calibration=False)["quantitative"]
    publications = {r["pmid"]: r for r in know_job.included_sources(store, project)}
    return _design_overlaps(store, project, state, records, publications)


def _design_overlaps(store, project, state, records, publications):
    comparisons = {}

    def overlap(design):
        fingerprint = design.get("brief_fingerprint")
        if fingerprint not in comparisons:
            version = brief_design.recorded_version(project, fingerprint)
            comparisons[fingerprint] = (version, brief_design.published_comparisons(store, project, version))
        version, prior = comparisons[fingerprint]
        return _published_design_overlap(design, records, publications, prior=prior, brief=version)
    return {**state, "overlaps": {
        "versions": [overlap(version["design"]) for version in state["versions"]],
        "draft": overlap(state["draft"]) if state["draft"] else None,
        "candidates": {candidate["candidate_id"]: overlap(candidate) for candidate in state["candidates"]},
    }}


def _forecast_inputs(design, predictions, conservative=False):
    if not predictions or any(p["status"] != "predicted" or p.get("treated_sd") is None or p.get("control_sd") is None
                              for p in predictions.values()):
        raise ValueError("Forecast-based power needs a supported prediction and within-group SDs for every arm.")
    if any(design.get("assays", {}).get(p["query"]["endpoint"]) in {"qpcr", "western"} for p in predictions.values()):
        raise ValueError("Enter power assumptions on the preregistered assay analysis scale, including its animal-level SD.")
    baseline, residual = virtual_mouse.shared_control(predictions)
    means, sds, intervals = [baseline], [residual], [[baseline, baseline]]
    for arm in design["arms"][1:]:
        pred = predictions[arm["name"]]
        convert = lambda effect: virtual_mouse._absolute_mean(effect, pred["scale"], baseline)
        means.append(convert(pred["effect"]))
        sds.append(pred["treated_sd"])
        intervals.append([convert(x) for x in pred["prediction_interval"]])
    pmids = sorted({source for p in predictions.values() for source in p["studies"]})
    inputs = {"means": means, "sds": sds, "mean_ranges": intervals, "source": "Matched virtual-mouse studies: " + ", ".join(pmids),
              "matched_measurements": {name: p["records"] for name,p in predictions.items()}}
    if conservative:
        if design["layout"] == "one_way":
            # Closest compatible set of group means to a common mean minimizes the omnibus signal.
            inputs["means"] = _closest_means(intervals)
        else:
            contrast = design.get("factorial_contrast", "interaction")
            if design["layout"] == "two_group":
                weights = [-1, 1]
            elif contrast in ("main_a", "main_b"):
                factor = "factor_a" if contrast == "main_a" else "factor_b"
                weights = [.5 if a[factor] else -.5 for a in design["arms"]]
            else:
                weights = [1 if a["factor_a"] == a["factor_b"] else -1 for a in design["arms"]]
            lo = sum(w * (pair[0] if w > 0 else pair[1]) for w, pair in zip(weights, intervals))
            hi = sum(w * (pair[1] if w > 0 else pair[0]) for w, pair in zip(weights, intervals))
            inputs.update(conservative=True, effect_interval=[lo, hi])
        inputs["source"] += " (conservative planning using the prediction ranges)"
    return inputs


def _paired_inputs(baseline, final, correlation, conservative):
    if type(correlation) not in (int, float) or not -1 < correlation < 1:
        raise ValueError("Specify the expected within-animal correlation between the first and final visits.")
    changes = [b-a for a,b in zip(baseline["means"], final["means"])]
    # Encode the exact paired-change variance in the common marginal-SD input of the planning calculator.
    sds = [math.sqrt((a*a+b*b-2*correlation*a*b)/(2*(1-correlation)))
           for a,b in zip(baseline["sds"], final["sds"])]
    result = {"means": changes, "sds": sds, "source": "Paired change from first to final visit. " +
              baseline["source"] + ". Final visit: " + final["source"] + ". Correlation supplied by researcher.",
              "visit_assumptions": [baseline,final]}
    if conservative:
        # Allow every visit/arm estimate to vary across its prediction range without assuming cancellation.
        ranges = [(b[0]-a[1],b[1]-a[0]) for a,b in zip(baseline["mean_ranges"], final["mean_ranges"])]
        if len(changes) == 2:
            result.update(effect_interval=[ranges[1][0]-ranges[0][1], ranges[1][1]-ranges[0][0]], conservative=True)
        else:
            result["means"] = _closest_means(ranges)
    return result


def _closest_means(intervals):
    from scipy.optimize import minimize_scalar
    def closest(center):
        return [min(hi, max(lo, center)) for lo, hi in intervals]
    low, high = min(pair[0] for pair in intervals), max(pair[1] for pair in intervals)
    center = minimize_scalar(lambda c: sum((m-c)**2 for m in closest(c)), bounds=(low, high),
                             method="bounded").x if high > low else low
    return closest(center)


def _power_estimate(design, inputs, scenario_n=None):
    from . import power
    options = dict(inputs, layout=design["layout"], alpha=design["alpha"], contrast=design.get("factorial_contrast", "interaction"))
    if design["layout"] == "one_way":
        options["method"] = "ordinary" if design.get("one_way_method") == "anova_tukey" else "welch"
    if any(not isinstance(inputs.get(k), list) or len(inputs[k]) != len(design["arms"]) for k in ("means", "sds")):
        raise ValueError("Enter one expected mean and animal SD for each group in the design.")
    if design["layout"] == "factorial_2x2":
        order = sorted(range(len(design["arms"])), key=lambda i: (design["arms"][i]["factor_b"], design["arms"][i]["factor_a"]))
        for key in ("means", "sds"):
            options[key] = [inputs[key][i] for i in order]
    if scenario_n is not None:
        options["scenario_n"] = scenario_n
    return power.estimate(options)


def design_power(store, project, payload):
    raw = payload.get("design")
    inputs = payload.get("power_inputs")
    if not isinstance(raw, dict) or not isinstance(inputs, dict):
        raise ValueError("Supply a design and its power assumptions.")
    project = lifecycle.load(store, project["id"])
    folder, rows = current_evidence(store, project)
    brief = experiment_design.bound_brief(store, project, raw) if raw.get("candidate_id") else None
    matrix = design_context(folder, rows, full_text_folder=lifecycle.evidence_dir(store, project))
    gap, refs = experiment_design._gap(matrix, raw.get("plan_id"), rows, brief=brief)
    design = experiment_design._validate(raw, gap, refs)
    mode = inputs.get("mode")
    if mode not in ("manual", "forecast", "conservative"):
        raise ValueError("Choose the source of the planning effect.")
    # Server selects the layout, contrast, and alpha from the schema-validated design.
    inputs = {key: inputs.get(key) for key in ("mode", "means", "sds", "source", "target_power", "attrition", "unpowered_n", "correlation")}
    if mode != "manual":
        day = virtual_mouse._day(design["time_points"][-1]) if design["time_points"] else None
        if day is None:
            raise ValueError("Use a primary assessment such as Day 28 to match forecast evidence.")
        records = virtual_mouse.records(folder, rows)
        calibration = virtual_mouse.calibrated_context(store.root)
        def at_visit(visit, conservative=False):
            preds = {a["name"]: virtual_mouse.predict(records, _arm_query(design, a, design["primary_outcome"],
                     visit, a["cumulative_dose_mg_kg"], a["coexposure"]), calibration) for a in design["arms"][1:]}
            return _forecast_inputs(design, preds, conservative)
        if design["layout"] == "repeated":
            first = virtual_mouse._day(design["time_points"][0])
            if first is None or first >= day:
                raise ValueError("Choose distinct first and final assessment days for paired-change power.")
            inputs.update(_paired_inputs(at_visit(first), at_visit(day), inputs["correlation"], mode == "conservative"))
        else:
            inputs.update(at_visit(day, mode == "conservative"))
    result = _power_estimate(design, inputs)
    if result.get("status") == "insufficient":
        raise PublicValidationError(result["message"])
    result["inputs"] = inputs
    if brief:
        result["brief_target"] = brief["brief"]["smallest_meaningful_difference"]
    return result


def simulation_benchmark(version):
    if not version:
        return None
    design, scope = version["design"], dox_ef_model.scope()
    outcomes = [design["primary_outcome"], *design["secondary_outcomes"]]
    if (virtual_mouse._norm(design["species"]) != scope["species"]
            or not any(virtual_mouse._endpoint(outcome) in scope["endpoints"] for outcome in outcomes)
            or not any(virtual_mouse._norm(arm["intervention"]) in scope["exposures"] for arm in design["arms"])):
        return None
    check = dox_ef_model.report()["validation"]
    first = check["visits"][0]
    return {"label": scope["name"], "mae": check["mae"], "null_mae": check["null_mae"],
            "visits": len(check["visits"]), "studies": len({visit["study"] for visit in check["visits"]}),
            "source": {key: first[key] for key in ("title", "url")}}


def simulation_state(store, project):
    folder, rows = current_evidence(store, project)
    state = experiment_design.state(store, project["id"])
    version = state["versions"][-1] if state["versions"] else None
    latest = project.get("last_simulation", {})
    path = folder / "simulations" / (latest.get("id", "") + ".json")
    run = read_json(path) if version and latest.get("fingerprint") == version["fingerprint"] and path.is_file() else None
    records = virtual_mouse.records(folder, rows)
    calibration = virtual_mouse.calibrated_context(store.root)
    if run:
        earlier_review = (run["review_id"] != project.get("review_id") if "review_id" in run
                          else project.get("search_version", 1) > 1)
        run["sources_changed"] = earlier_review or run.get("evidence_fingerprint") != virtual_mouse._key([records, calibration])
        if "cohort_preview" not in run:
            run["cohort_preview"] = _saved_cohort_preview(path, run)
    return {"version": version, "records": records, "last_run": run, "calibration": calibration,
            "benchmark": simulation_benchmark(version)}


def _int(value, name, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{name} must be a whole number between {low} and {high}.")
    return value


def _number(value, name, high):
    if type(value) not in (int, float) or not 0 <= value <= high:
        raise ValueError(f"Enter a finite nonnegative {name}, at most {high}.")
    return value


def _csv_bytes(rows):
    out = io.StringIO(newline="")
    columns = list(rows[0])
    writer = csv.writer(out)
    writer.writerow([_csv_cell(key) for key in columns])
    for row in rows:
        writer.writerow([_csv_cell(row[key]) for key in columns])
    return out.getvalue().encode("utf-8")


def _cohort_preview(rows, run, *, from_csv=False):
    """Show the first twelve animals per group from this run's actual one-visit cohort."""
    # Generated animal IDs distinguish original group names even when CSV quoting makes them identical.
    groups = [run["control"], *sorted(run["predictions"])]
    wanted = {f"SIM-{index}-{i}": group for index, group in enumerate(groups, 1)
              for i in range(1, min(run["n"], 12) + 1)}
    column = _csv_cell(run["endpoint"]) if from_csv else run["endpoint"]
    preview = []
    for row in rows:
        group = wanted.pop(row.get("animal_id"), None)
        if group is None or row.get("group") != (_csv_cell(group) if from_csv else group):
            continue
        try:
            value = float(row[column])
        except (KeyError, TypeError, ValueError):
            continue
        if math.isfinite(value):
            preview.append({"group": group, "value": value})
        if not wanted:
            break
    return preview


def _saved_cohort_preview(path, run):
    if not run["cohort_count"]:
        return []
    csv_path = path.with_name("SIMULATED-" + path.stem + ".csv")
    try:
        with csv_path.open(encoding="utf-8", newline="") as stream:
            return _cohort_preview(csv.DictReader(stream), run, from_csv=True)
    except (FileNotFoundError, csv.Error, UnicodeDecodeError):
        return []


def _simulation_scenario(store, project, payload):
    if not study_types.for_project(project)["simulate"]:
        raise ValueError("Virtual mouse simulation is available for lab experiments.")
    versions = experiment_design.state(store, project["id"])["versions"]
    if not versions or payload.get("fingerprint") != versions[-1]["fingerprint"]:
        raise ValueError("Open the current locked design before running the virtual mouse.")
    version = versions[-1]
    design = version["design"]
    endpoint = payload.get("endpoint")
    if endpoint not in [design["primary_outcome"], *design["secondary_outcomes"]]:
        raise ValueError("Choose a preregistered outcome from this design.")
    day = _number(payload.get("day"), "observation day", 100000)
    index = _int(payload.get("arm", 1), "Intervention arm", 1, len(design["arms"]) - 1)
    arm = design["arms"][index]
    include_coexposure = payload.get("include_coexposure", True)
    if type(include_coexposure) is not bool:
        raise ValueError("Select whether to include the locked arm’s co-exposure.")
    dose = payload.get("dose")
    dose = arm["cumulative_dose_mg_kg"] if dose is None else _number(dose, "cumulative dose", 1e7)
    query = _arm_query(design, arm, endpoint, day, dose, arm["coexposure"] if include_coexposure else "")
    return version, index, query


def _fitted_ef(design, arm, query):
    """Point forecast and nearby fitted settings for the bundled drug-alone model."""
    scope = dox_ef_model.scope()
    if (virtual_mouse._norm(query["species"]) != scope["species"]
            or virtual_mouse._endpoint(query["endpoint"]) not in scope["endpoints"]
            or virtual_mouse._norm(arm["intervention"]) not in scope["exposures"]):
        return None, "", []
    if arm["coexposure"]:
        return None, "The fitted EF model covers the drug alone. Select a drug-only group to check its scope.", []
    control = design["arms"][0]
    vehicle = virtual_mouse._norm(control["intervention"])
    reference_name = re.sub(r"[()]", "", virtual_mouse._norm(control["name"]))
    if (control["coexposure"] or vehicle not in ("", "saline", "vehicle")
            or not (vehicle or re.fullmatch(r"(?:control )?(?:saline|vehicle)(?: control| only| group)?", reference_name))):
        return None, "The fitted EF model needs a saline or vehicle control group.", []
    route = re.sub(r"[.\s]", "", virtual_mouse._norm(arm.get("route")))
    if route not in ("ip", "ipinjection", "intraperitoneal", "intraperitonealinjection", "intraperitoneal(ip)"):
        return None, "The fitted EF model needs a documented intraperitoneal route in the locked design.", []
    locked_total = arm["cumulative_dose_mg_kg"]
    per_dose = arm.get("dose_mg_kg")
    days = dox_ef_model.administration_days(arm.get("schedule", ""), locked_total, per_dose)
    if not days or (per_dose is not None and locked_total is not None
                    and not math.isclose(len(days) * per_dose, locked_total)):
        return None, "The fitted EF model needs an unambiguous administration schedule starting on day zero.", []
    dose, day = query["dose_mg_kg"], query["day"]
    if dose is None or dose <= 0:
        return None, "The fitted EF model needs a positive cumulative dose.", []
    summary = dox_ef_model.report()
    support = dox_ef_model.schedule_support(summary, days)
    if not support:
        return None, "The locked administration schedule is outside the fitted EF model’s training support.", []
    if virtual_mouse._inside_observed_settings(support, query):
        return dox_ef_model.fitted_forecast(summary, day, dose, days), "", []
    settings = {(row["day"], row["dose_mg_kg"]) for row in support}
    nearby = sorted(settings, key=lambda setting: (
        abs(setting[0] - day) / max(day, 1) + abs(setting[1] - dose) / max(dose, 1), setting,
    ))
    return None, "The requested day and dose are outside the fitted EF model’s joint support for this schedule.", [
        {"day": visit, "dose": total, "kind": "fitted", "studies": summary["studies"], "observations": []}
        for visit, total in nearby[:2]
    ]


def preview_simulation(store, project, payload):
    """Check one what-if with the same locked design and evidence as a saved run."""
    version, index, query = _simulation_scenario(store, project, payload)
    folder, rows = current_evidence(store, project)
    records = virtual_mouse.records(folder, rows)
    calibration = virtual_mouse.calibrated_context(store.root)
    design = version["design"]
    arm = design["arms"][index]
    prediction = virtual_mouse.predict(records, query, calibration)
    observations, options = virtual_mouse.preview_settings(records, prediction, calibration)
    model_note = ""
    if prediction["status"] != "predicted":
        fitted, model_note, fitted_options = _fitted_ef(design, arm, query)
        if fitted:
            prediction["model_forecast"] = fitted
        if fitted_options:
            known = {(option["day"], option["dose"]) for option in options}
            options.extend(option for option in fitted_options if (option["day"], option["dose"]) not in known)
            options.sort(key=lambda option: abs(option["day"] - query["day"]) / max(query["day"], 1) +
                         abs((option["dose"] or 0) - (query["dose_mg_kg"] or 0)) / max(query["dose_mg_kg"] or 0, 1))
    return {"data_kind": virtual_mouse.STAMP, "arm": index, "arm_name": arm["name"],
            "endpoint": query["endpoint"], "day": query["day"], "prediction": prediction,
            "observations": observations, "options": options, "model_note": model_note}


def simulate(store, project, payload):
    version, index, selected_query = _simulation_scenario(store, project, payload)
    review_id = project.get("review_id")
    design = version["design"]
    endpoint, day = selected_query["endpoint"], selected_query["day"]
    n = _int(payload.get("n"), "Virtual animals per arm", 2, 500)
    seed = _int(payload.get("seed"), "Seed", 0, 2**32 - 1)
    arms = design["arms"]
    include_coexposure = payload.get("include_coexposure", True)
    folder, rows = current_evidence(store, project)
    records = virtual_mouse.records(folder, rows)
    calibration = virtual_mouse.calibrated_context(store.root)
    predictions = {}
    for i, arm in enumerate(arms[1:], start=1):
        query = selected_query if i == index else _arm_query(
            design, arm, endpoint, day, arm["cumulative_dose_mg_kg"], arm["coexposure"])
        prediction = virtual_mouse.predict(records, query, calibration)
        if prediction["status"] != "predicted":
            fitted, _, _ = _fitted_ef(design, arm, query)
            if fitted:
                prediction["model_forecast"] = fitted
        predictions[arm["name"]] = prediction
    selected = predictions[arms[index]["name"]]
    planned_days = {x for t in design["time_points"] if (x := virtual_mouse._day(t)) is not None}
    planned_settings = (day in planned_days and
                        selected_query["dose_mg_kg"] == arms[index]["cumulative_dose_mg_kg"] and
                        (include_coexposure or not arms[index]["coexposure"]))
    days = planned_days.copy()
    query = selected["query"]
    if query:
        days |= {r["day"] for r in records["quantitative"] if r.get("day") is not None and virtual_mouse._comparable(r, query)}
    curve = []
    for visit in sorted(days | {day})[:60]:
        point = virtual_mouse.predict(records, {**query, "day":visit}, calibration) if query and day != visit else selected
        curve.append({"day":visit, "effect":point["effect"], "interval":point["prediction_interval"], "status":point["status"]})
    cohort = None
    try:
        cohort = virtual_mouse.cohort(predictions, n, seed, control_label=arms[0]["name"])
        explanation = ""
    except ValueError as error:
        explanation = str(error)
    try:
        scenario_inputs = _forecast_inputs(design, predictions)
        saved = (design.get("power") or {}).get("inputs", {})
        if design["layout"] == "repeated":
            first = virtual_mouse._day(design["time_points"][0]) if design["time_points"] else None
            if first is None or first >= day:
                raise ValueError("Paired-change power requires a supported baseline and a later observation day.")
            baseline = {name: virtual_mouse.predict(records, {**p["query"], "day":first}, calibration)
                        for name,p in predictions.items()}
            scenario_inputs = _paired_inputs(_forecast_inputs(design, baseline), scenario_inputs, saved.get("correlation"), False)
            scenario_inputs["correlation"] = saved["correlation"]
        calculation = _power_estimate(design, dict(scenario_inputs, target_power=saved.get("target_power", .8),
                                      attrition=0, unpowered_n=None), scenario_n=n)
        probability = calculation.get("scenario_power")
        chance = {k: calculation.get(k) for k in ("scenario_power", "scenario_n", "method", "source", "effect", "alpha")}
        chance["message"] = (f"At {n} animals per arm, the conditional chance of detecting the planned contrast "
                             f"is {probability:.1%}, using forecast means and within-arm variability."
                             if probability is not None else calculation["message"])
    except ValueError as error:
        chance = {"message": str(error)}
    result = {"id":uuid4().hex[:16], "fingerprint":version["fingerprint"], "version":version["version"], "created":utc_now(),
              "endpoint":endpoint, "day":day, "n":n, "seed":seed, "arm":index, "control":arms[0]["name"],
              "predictions":predictions, "time_course":curve, "cohort_count":len(cohort or []), "cohort_message":explanation, "power":chance,
              "data_kind":virtual_mouse.STAMP, "review_id":review_id, "evidence_fingerprint":virtual_mouse._key([records, calibration]),
              "scenario":{"dose":payload.get("dose"), "include_coexposure":include_coexposure, "preregistered":planned_settings}}
    result["cohort_preview"] = _cohort_preview(cohort, result) if cohort else []
    with file_lock(folder / "project.lock", blocking=True):
        project = lifecycle.load(store, project["id"])
        if project.get("review_id") != review_id:
            raise ValueError("The evidence search changed during simulation. Reopen Simulate and run it again.")
        if experiment_design.state(store, project["id"])["versions"][-1]["fingerprint"] != version["fingerprint"]:
            raise ValueError("A new version was locked during simulation. Open it and run again.")
        for arm in arms[1:]:
            prediction = predictions[arm["name"]]
            observed = prediction["query"]
            if (prediction["status"] == "predicted" and day in planned_days
                    and observed["dose_mg_kg"] == arm["cumulative_dose_mg_kg"]
                    and observed["exposure"] == (arm["intervention"] or arm["coexposure"])
                    and observed["coexposure"] == (arm["coexposure"] if arm["intervention"] else "")):
                prediction["forecast_id"] = virtual_mouse.freeze_prediction(store.root, project["id"], version["fingerprint"], prediction)
        target = folder / "simulations"
        if cohort:
            write_bytes(target / ("SIMULATED-" + result["id"] + ".csv"), _csv_bytes(cohort))
        write_json(target / (result["id"] + ".json"), result)
        project["last_simulation"] = {k:result[k] for k in ("id","fingerprint")}
        if planned_settings and endpoint == design["primary_outcome"]:
            project["stages"]["simulate"] = {"status":"done" if cohort else "needs attention",
                "summary":f"Version {version['version']} checked for {endpoint} on day {day:g}. " +
                          (f"{len(cohort)} simulated rows available." if cohort else "The available measurements cannot support a full virtual cohort.")}
        elif project["stages"]["simulate"]["status"] == "not started":
            project["stages"]["simulate"] = {"status":"in progress", "summary":"Exploratory run saved. Check the locked primary outcome at a planned visit."}
        write_json(folder / "project.json", project)
    return result


def dataset(folder, identifier):
    if not re.fullmatch("[a-f0-9]{16}", identifier):
        raise ValueError("Choose a saved simulated cohort.")
    return (folder / "simulations" / ("SIMULATED-" + identifier + ".csv")).read_bytes()
