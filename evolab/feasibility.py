"""Planning estimates based on a confirmed local cost sheet or hospital planning facts."""
from calendar import isleap, monthrange
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import math
import re

from . import clinical_design, experiment_design, lifecycle, study_types
from .storage import file_lock, read_json, write_json


# Rates are editable USD examples. Site capacity, bookings and workloads need local confirmation.
# The accompanying source notes specify the units and which numbers are illustrative allowances.
LAB_FIELDS = {
    "mouse_usd": ("Purchase per mouse (US dollars)", 45.62),
    "housing_usd": ("Housing per mouse-day (US dollars)", 1.19),
    "drug_usd": ("Drug per mg (US dollars)", 1.015),
    "echo_usd": ("Echo fee per mouse session (US dollars)", 71.97),
    "qpcr_usd": ("qPCR fee per plate (US dollars)", 99.84),
    "western_usd": ("Western blot fee per blot (US dollars)", 550),
    "staff_usd": ("Project staff per hour (US dollars)", 60),
    "acclim_hours": ("Acclimatisation staff hours per work unit", 0.25),
    "dosing_hours": ("Dosing staff hours per work unit", 0.1),
    "stress_hours": ("Stress protocol staff hours per work unit", 0.25),
    "echo_hours": ("Project staff hours per echo session", 0.25),
    "qpcr_hours": ("Project staff hours per qPCR plate", 0.5),
    "western_hours": ("Project staff hours per blot", 0.5),
    "analysis_hours": ("Analysis staff hours per work unit", 1),
    "animal_count": ("Total mice required when the experimental unit is a cage, litter or other unit", None),
    "housing_days": ("Days housed per mouse, including acclimatisation", None),
    "drug_mg": ("Total mg of drug to purchase, including wastage", None),
    "echo_capacity": ("Echo sessions available per scanner day", None),
    "echo_available": ("Echo equipment available", None),
    "qpcr_available": ("qPCR equipment available", None),
    "western_available": ("Western blot equipment available", None),
    "budget": ("Available research funding (US dollars)", None),
    "staff_capacity": ("Project staff hours available each week", None),
}
CLINICAL_FIELDS = {
    "admissions": ("Eligible admissions per year before filtering on exposure", None),
    "exposure_fraction": ("Fraction of eligible admissions with the exposure (0 to 1)", None),
    "years": ("Years of usable records in the protocol period", None),
    "minutes": ("Abstraction minutes per chart", None),
    "single_group": ("Source for a single-proportion target", None),
}
PHASES = {"acclim": "Acclimatisation", "dosing": "Dosing", "stress": "Stress protocol",
          "echo": "Echo assessments", "qpcr": "qPCR assessments", "western": "Western blots", "analysis": "Analysis"}
INTEGERS = {"animal_count", "housing_days", "echo_capacity", "admissions"}
AVAILABILITY = {"echo_available", "qpcr_available", "western_available"}


def _period_years(protocol):
    """Inclusive period expressed in calendar years from the first eligible day."""
    try:
        start, end = (date.fromisoformat(protocol[key]) for key in ("study_start", "study_end"))
    except (KeyError, TypeError, ValueError):
        return None
    if end < start:
        return None
    def anniversary(year):
        return date(year, start.month, min(start.day, monthrange(year, start.month)[1])).toordinal()
    stop = end.toordinal() + 1
    year = end.year
    if anniversary(year) > stop:
        year -= 1
    # The leap day in an anniversary-to-anniversary interval falls in the
    # current year for Jan/Feb starts through Feb 28, and the next year otherwise.
    leap_year = year if (start.month, start.day) <= (2, 28) else year + 1
    # Resolve to a millionth of a year, rounding down. This also keeps the
    # projected aggregate within the gateway's digit limits.
    whole = year - start.year
    fraction = (stop - anniversary(year)) * 1_000_000 // (365 + int(isleap(leap_year)))
    return (whole * 1_000_000 + fraction) / 1_000_000


def _design(project):
    clinical = project["study_type"] == study_types.CLINICAL
    state = clinical_design._verified(project) if clinical else experiment_design._verified(project)
    source = state.get("draft") or (state["versions"][-1] if state["versions"] else {})
    basis = {"kind": "clinical" if clinical else "lab", "design_revision": state["revision"],
             "design_status": "draft" if state.get("draft") else "locked" if source else "absent"}
    if clinical:
        power = source.get("power") or {}
        method = power.get("method")
        basis.update(target_total=power.get("n_total"), target_per_group=power.get("n_per_group"),
                     protocol_period_years=_period_years(source.get("protocol") or {}),
                     target_method=method if method in ("one_proportion", "two_proportions") else None)
    else:
        design = source.get("design", source)
        species = design.get("species", "").strip().casefold()
        unit = design.get("experimental_unit", "").strip().casefold()
        assays = design.get("assays") or {}
        required = set(assays.values()) & {"qpcr", "western"}
        outcomes = [design.get("primary_outcome", ""), *design.get("secondary_outcomes", [])]
        if any(re.search(r"\becho\b|echocardio", s, re.I) for s in outcomes):
            required.add("echo")
        phases = set()
        for arm in design.get("arms", []):
            doses = (arm.get("dose_mg_kg"), arm.get("cumulative_dose_mg_kg"))
            if any(type(dose) in (int, float) and dose > 0 for dose in doses):
                phases.add("dosing")
            protocol = (arm.get("stressor_protocol") or "").strip().casefold()
            if ((protocol and not re.search(r"\b(?:no|none|not|without|sham|control|tbd|unknown)\b|^n/?a$", protocol))
                    or (arm.get("coexposure") or "").strip().casefold() in ("stress", "stressor")):
                phases.add("stress")
        grouped = bool(re.fullmatch(r"(?:(?:an?|each|single|individual) )?(?:cages?|litters?)(?:\s*(?:/|or|and)\s*(?:cages?|litters?))?", unit))
        basis.update(groups=len(design.get("arms", [])), per_group=design.get("n_per_group"),
                     mouse_study=species in ("mouse", "mice", "mus musculus"), required_assays=sorted(required),
                     grouped_housing_unit=grouped, required_procedures=sorted(phases),
                     individual_unit=unit in ("animal", "mouse", "individual animal", "individual mouse", "individual"))
    return basis


def _fields(basis):
    return CLINICAL_FIELDS if basis["kind"] == "clinical" else LAB_FIELDS


def _read(folder, basis):
    path = folder / "feasibility.json"
    saved = read_json(path) if path.exists() else {}
    defaults = {key: fallback for key, (_, fallback) in _fields(basis).items()}
    if basis["kind"] == "lab":
        defaults["schedule"] = {phase: {"units": None, "days": []} for phase in PHASES}
    return {"revision": saved.get("revision", 0), "design_revision": basis["design_revision"],
            "confirmed": saved.get("confirmed") is True and saved.get("design_revision") == basis["design_revision"],
            "values": _values(saved["values"], basis) if saved else defaults}


def _number(value, key):
    if (type(value) not in (int, float) or value < 0 or value > 999999 or not math.isfinite(value)
            or (key in INTEGERS and type(value) is not int)
            or (key == "exposure_fraction" and value > 1)):
        raise ValueError("Enter a valid planning value for " + key.replace("_", " ") + ".")
    return value


def _schedule(raw):
    if not isinstance(raw, dict) or raw.keys() != PHASES.keys():
        raise ValueError("Supply the schedule for each planning phase.")
    result = {}
    for key in PHASES:
        entry = raw[key]
        if not isinstance(entry, dict) or set(entry) != {"units", "days"}:
            raise ValueError("Enter work units per day and the planned days.")
        units, days = entry["units"], entry["days"]
        if units is not None and (type(units) is not int or not 0 <= units <= 99999):
            raise ValueError("Use a whole number of work units per scheduled day.")
        if (not isinstance(days, list) or len(days) > 366 or
                any(type(d) is not int or not 1 <= d <= 99999 for d in days) or len(days) != len(set(days))):
            raise ValueError("Supply up to 366 distinct project days per phase, using whole days from 1 to 99999.")
        if units == 0 and days:
            raise ValueError("Clear the dates for an unused phase.")
        result[key] = {"units": units, "days": sorted(days)}
    return result


def _values(raw, basis):
    fields = _fields(basis)
    if not isinstance(raw, dict) or raw.keys() - (fields.keys() | ({"schedule"} if basis["kind"] == "lab" else set())):
        raise ValueError("Use only the fields from this project's planning sheet.")
    result = {}
    for key in fields:
        value = raw.get(key)
        if value is not None:
            if key in AVAILABILITY:
                if type(value) is not bool:
                    raise ValueError("Choose yes or no for equipment availability.")
            elif key == "single_group":
                if value not in ("all", "exposed"):
                    raise ValueError("Choose all eligible admissions or the exposed subgroup.")
            else:
                value = _number(value, key)
        result[key] = value
    if basis["kind"] == "lab":
        result["schedule"] = _schedule(raw.get("schedule"))
    return result


def _result(verdict, questions=(), changes=(), **details):
    return {"verdict": verdict, "questions": list(questions), "changes": list(changes), **details}


def _questions(values, keys, labels):
    return [labels[key][0] + "?" for key in keys if values[key] is None]


def _d(value):
    return Decimal(str(value))


def _rounded(value, digits="0.01"):
    return float(value.quantize(Decimal(digits), rounding=ROUND_HALF_UP))


def _clinical(basis, values):
    required = ["admissions", "exposure_fraction", "years", "minutes"]
    if basis["target_method"] == "one_proportion":
        required.append("single_group")
    missing = _questions(values, required, CLINICAL_FIELDS)
    period = basis["protocol_period_years"]
    if period is not None and values["years"] is not None and values["years"] > period:
        missing.append("How many years of usable records fall inside the saved protocol dates?")
    n, per_group, method = basis["target_total"], basis["target_per_group"], basis["target_method"]
    if (type(n) is not int or n <= 0 or method not in ("one_proportion", "two_proportions")
            or method == "two_proportions" and (type(per_group) is not int or per_group <= 0 or n != 2 * per_group)
            or method == "one_proportion" and per_group is not None):
        missing.append("What sample size and allocation does the saved cohort protocol require?")
    if missing:
        return _result("needs_inputs", missing)
    admissions, fraction, years, minutes = (_d(values[k]) for k in required[:4])
    exposed = admissions * fraction
    comparison = admissions * (1 - fraction)
    if per_group:
        limiting_rate, target = min(exposed, comparison), per_group
        eligible_rate = admissions
    else:
        limiting_rate = exposed if values["single_group"] == "exposed" else admissions
        eligible_rate, target = limiting_rate, n
    reachable = limiting_rate * years >= target
    return _result("reachable" if reachable else "not_reachable",
        changes=["Confirm completeness against the protocol inclusion and outcome definitions."] if reachable else
                ["Review the usable period, eligible admissions or allocation with the study statistician."],
        required_charts=n, required_per_group=per_group, expected_eligible_charts=math.floor(eligible_rate * years),
        expected_exposed_charts=math.floor(exposed * years), expected_comparison_charts=math.floor(comparison * years),
        years_to_required=_rounded(_d(target) / limiting_rate, "0.001") if limiting_rate else None,
        hours_for_target=_rounded(n * minutes / 60), hours_for_available=_rounded(math.floor(eligible_rate * years) * minutes / 60),
        reachable=reachable)


def _lab(basis, values):
    schedule = values["schedule"]
    missing = []
    if not basis["mouse_study"]:
        missing.append("Does the saved design specify a mouse study for these animal rates?")
    if not basis["groups"] or not basis["per_group"]:
        missing.append("What arm count and experimental units per arm are saved in the design?")
    if not basis["individual_unit"] and not values["animal_count"]:
        missing.append("How many mice are needed across all cages, litters or other experimental units?")
    elif (basis["grouped_housing_unit"] and basis["per_group"]
          and values["animal_count"] < basis["groups"] * basis["per_group"]):
        missing.append("What animal head count covers at least one mouse per planned cage or litter?")
    required = ["mouse_usd", "housing_usd", "housing_days", "drug_mg", "staff_usd", "budget", "staff_capacity"]
    if values["drug_mg"]:
        required.append("drug_usd")
    for phase, entry in schedule.items():
        units, days = entry["units"], entry["days"]
        if units is None:
            missing.append(f"How many work units per scheduled day for {PHASES[phase]} (zero if unused)?")
        elif not units and phase in basis["required_assays"]:
            missing.append(f"What workload is required for the saved {PHASES[phase]} outcome?")
        elif not units and phase in basis["required_procedures"]:
            missing.append(f"What workload is required for {PHASES[phase]} in the saved arms?")
        elif units:
            if not days:
                missing.append(f"Which project days are scheduled for {PHASES[phase]}?")
            required.append(phase + "_hours")
            if phase in ("echo", "qpcr", "western"):
                required.extend((phase + "_available", phase + "_usd"))
            if phase == "echo":
                required.append("echo_capacity")
    missing.extend(_questions(values, required, LAB_FIELDS))
    if values["housing_days"] == 0:
        missing.append("How many positive housing days are required per mouse?")
    if missing:
        return _result("needs_inputs", missing)
    animals = basis["groups"] * basis["per_group"] if basis["individual_unit"] else values["animal_count"]
    costs = {"purchase": animals * _d(values["mouse_usd"]), "housing": animals * values["housing_days"] * _d(values["housing_usd"]),
             "drug": _d(values["drug_mg"]) * _d(values["drug_usd"] or 0)}
    hours, timeline, risks, changes = {}, [], [], []
    for phase, entry in schedule.items():
        units, days = entry["units"], entry["days"]
        if not units:
            continue
        hours_per_day = units * _d(values[phase + "_hours"])
        for day in days:
            week = (day - 1) // 7 + 1
            hours[week] = hours.get(week, Decimal(0)) + hours_per_day
        task = {"phase": PHASES[phase], "start_day": min(days), "end_day": max(days),
                "sessions": len(days), "units_per_session": units}
        if phase in ("echo", "qpcr", "western"):
            costs[phase] = units * len(days) * _d(values[phase + "_usd"])
            if not values[phase + "_available"]:
                risks.append(PHASES[phase] + " equipment is unavailable.")
                changes.append("Secure equipment access for " + PHASES[phase] + ".")
        if phase == "echo":
            capacity = values["echo_capacity"]
            scanner_days = (units + capacity - 1) // capacity if capacity else None
            task["scanner_days_per_session"] = scanner_days
            if scanner_days != 1:
                risks.append("Echo volume exceeds the scanner capacity of a scheduled day.")
                changes.append("Reserve additional scanner days or revise the assessment schedule.")
        if phase in ("echo", "dosing", "stress", "acclim") and max(days) > values["housing_days"]:
            risks.append(PHASES[phase] + " extends beyond funded housing.")
            changes.append("Reconcile the live-animal calendar with the housing period.")
        timeline.append(task)
    costs["staff"] = sum(hours.values(), Decimal(0)) * _d(values["staff_usd"])
    rounded_costs = {k: _rounded(v) for k, v in costs.items()}
    total = sum((_d(v) for v in rounded_costs.values()), Decimal(0))
    if total > _d(values["budget"]):
        risks.append("Estimated expenses exceed the confirmed funding.")
        changes.append("Increase funding or revise the resource plan.")
    if any(v > _d(values["staff_capacity"]) for v in hours.values()):
        risks.append("The planned workload exceeds weekly staff availability.")
        changes.append("Reserve more staff time or redistribute activities.")
    return _result("constrained" if risks else "within_resources", changes=changes or
                   ["Recheck local rates and bookings when the design changes."],
                   animals=animals, total_usd=float(total), costs_usd=rounded_costs,
                   timeline=sorted(timeline, key=lambda task: task["start_day"]),
                   staff_hours_by_week={str(k): _rounded(hours[k]) for k in sorted(hours)}, risks=risks)


def calculate(basis, sheet):
    values = sheet["values"]
    result = _clinical(basis, values) if basis["kind"] == "clinical" else _lab(basis, values)
    if not sheet["confirmed"]:
        return _result("needs_inputs", ["Which local values and scheduling assumptions can you confirm?",
                                       *result["questions"]])
    return result


def quick(study_type, fields):
    """Run the planner against a proposed question before a design or local costs exist."""
    basis = _design({"study_type": study_type})
    values = dict.fromkeys(_fields(basis))
    if basis["kind"] == "lab":
        basis["mouse_study"] = fields.get("species", "").strip().casefold() in ("mouse", "mice", "mus musculus")
        values["schedule"] = {phase: {"units": None, "days": []} for phase in PHASES}
    return calculate(basis, {"confirmed": False, "values": values})


def _present(basis, sheet):
    return {**sheet, "basis": basis, "labels": {k: v[0] for k, v in _fields(basis).items()},
            "defaults": {k: v for k, (_, v) in _fields(basis).items() if v is not None},
            "phases": PHASES if basis["kind"] == "lab" else {}, "result": calculate(basis, sheet)}


def load_sheet(store, project):
    folder = lifecycle.project_dir(store, project["id"])
    basis = _design(project)
    return _present(basis, _read(folder, basis))


def save_sheet(store, project, payload):
    if (not isinstance(payload, dict) or set(payload) != {"revision", "design_revision", "values", "confirmed"}
            or type(payload["revision"]) is not int or type(payload["design_revision"]) is not int
            or type(payload["confirmed"]) is not bool):
        raise ValueError("Open the project's current planning sheet before saving.")
    folder = lifecycle.project_dir(store, project["id"])
    with file_lock(folder / "project.lock", blocking=True):
        project = lifecycle.load(store, project["id"])
        basis = _design(project)
        old = _read(folder, basis)
        if old["revision"] != payload["revision"] or basis["design_revision"] != payload["design_revision"]:
            raise ValueError("The sheet or design changed. Reload the current values before saving.")
        values = _values(payload["values"], basis)
        sheet = {"revision": old["revision"] + 1, "design_revision": basis["design_revision"],
                 "confirmed": payload["confirmed"], "values": values}
        write_json(folder / "feasibility.json", sheet)
    return _present(basis, sheet)
