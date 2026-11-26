"""Group-mean mouse EF after doxorubicin alone. All times are days from the first dose."""
import hashlib
import json
import math
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path
from statistics import mean

from .storage import VIRTUAL_MOUSE_STAMP

DATA = Path(__file__).parent / "data"
TRAIN_FILES = ("dox_ef_training.json", "dox_ef_training_extra.json")


@lru_cache(maxsize=1)
def scope():
    return json.loads((DATA / "dox_ef_scope.json").read_text())


VALIDATION_STUDY = scope()["held_out_study"]
VERSION = "dose-onset-v1"
# Prespecified candidate onset times in days. Ties prefer the shorter onset.
ONSET_DAYS = (1, 2, 4, 7, 14, 28, 56)
PROTOCOL = {
    "version": VERSION, "held_out": VALIDATION_STUDY, "onset_candidates_days": ONSET_DAYS,
    "target": scope()["target"],
    "curve": "Loss = slope × sum of earlier doses × (1 − exp(−elapsed days since each dose / onset time)). "
             "Each term uses its own elapsed time. The effect starts at zero. Loss accumulates without recovery.",
    "fit": "Choose nonnegative slope and onset time by least squares on training contrasts. Each publication "
           "has the same total weight, split equally across its visits. Reference EF is the training-study "
           "average of control means, with the same weights. Displayed EF is bounded to 0–100%.",
    "test": "Freeze the complete fit before revealing the reserved study outcomes. Score every reserved visit. "
            "Primary metric is mean absolute error of the treated-minus-control difference. Compare with predicting "
            "zero difference. Also report absolute EF error using the training-only control reference.",
}

def _digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _number(x):
    if type(x) not in (int, float):
        return False
    try:
        return math.isfinite(x)
    except OverflowError:
        return False


def _check(rows):
    if not rows:
        raise ValueError("No EF measurements supplied.")
    for row in rows:
        if {"verification_status", "extractor_run", "verifier_run"}.intersection(row):
            raise ValueError("The frozen EF benchmark accepts its researcher-transcribed studies only.")
        if not all(row.get(k) for k in ("study", "url", "locator", "title")):
            raise ValueError("Every measurement needs a study, link and source location.")
        if not all(_number(row.get(k)) and 0 <= row[k] <= 100 for k in ("treated", "control")):
            raise ValueError("Expected measured EF group means in percent.")
        if not _number(row.get("day")) or row["day"] < 0 or not _number(row.get("dose")) or row["dose"] < 0:
            raise ValueError("Invalid study visit or cumulative dose.")
        doses = row["doses"]
        if any(len(pair) != 2 or not all(_number(x) for x in pair) or not 0 <= pair[0] <= row["day"]
               or pair[1] <= 0 for pair in doses):
            raise ValueError("Dose history must end by the observation day.")
        if not math.isclose(sum(mg for _, mg in doses), row["dose"], abs_tol=1e-5):
            raise ValueError("Dose history does not match the cumulative dose.")


def exposure(day, doses, onset):
    return sum(mg * -math.expm1(-(day - start) / onset) for start, mg in doses if start <= day)


def fit(rows):
    _check(rows)
    counts = Counter(row["study"] for row in rows)
    if VALIDATION_STUDY.casefold() in {study.casefold() for study in counts}:
        raise ValueError("Reserved validation study appeared in training.")
    if len(counts) < 2:
        raise ValueError("At least two independent training studies are required.")
    w = [1 / counts[row["study"]] for row in rows]
    losses = [r["control"] - r["treated"] for r in rows]
    candidates = []
    for onset in ONSET_DAYS:
        x = [exposure(r["day"], r["doses"], onset) for r in rows]
        denom = sum(a * b*b for a,b in zip(w,x))
        if not denom:
            raise ValueError("Training requires observations after exposure.")
        slope = max(0., sum(a*b*c for a,b,c in zip(w,x,losses)) / denom)
        error = sum(a*(slope*b-c)**2 for a,b,c in zip(w,x,losses))
        candidates.append((error, onset, slope))
    _, onset, slope = min(candidates)
    return {"onset": onset, "slope": slope,
            "reference": sum(a*r["control"] for a,r in zip(w, rows)) / sum(w)}


def prediction(model, day, doses):
    ef = max(0., model["reference"] - model["slope"] * exposure(day, doses, model["onset"]))
    return {"day": day, "ef": ef, "contrast": ef - model["reference"]}


def training_data():
    rows = []
    for filename in TRAIN_FILES:
        rows.extend(json.loads((DATA / filename).read_text()))
    return rows


def frozen_fit(rows, visits):
    model = fit(rows)
    return {"protocol": PROTOCOL, "training_digest": _digest(rows), "parameters": model,
            "blind_predictions": [{**v, **prediction(model, v["day"], v["doses"])} for v in visits]}


def validate(frozen, validation):
    _check(validation)
    outputs = []
    if len(validation) != len(frozen["blind_predictions"]):
        raise ValueError("Reserved visits differ from the frozen evaluation.")
    for observed, pred in zip(validation, frozen["blind_predictions"]):
        if (observed["study"].casefold() != VALIDATION_STUDY or observed["day"] != pred["day"]
                or observed["doses"] != pred["doses"]):
            raise ValueError("Validation study or schedule differs from the sealed predictions.")
        actual = observed["treated"] - observed["control"]
        outputs.append({**observed, "predicted_ef": pred["ef"], "predicted_contrast": pred["contrast"],
                        "observed_contrast": actual, "error": pred["contrast"] - actual})
    return {"visits": outputs, "mae": mean(abs(r["error"]) for r in outputs),
            "null_mae": mean(abs(r["observed_contrast"]) for r in outputs),
            "absolute_ef_mae": mean(abs(r["predicted_ef"]-r["treated"]) for r in outputs)}


@lru_cache(maxsize=1)
def report():
    rows = training_data()
    frozen = json.loads((DATA / "dox_ef_fit.json").read_text())
    blinded_visits = [{"day": v["day"], "doses": v["doses"]} for v in frozen["blind_predictions"]]
    reproduced = frozen_fit(rows, blinded_visits)
    if (reproduced["training_digest"] != frozen["training_digest"] or _digest(PROTOCOL) != _digest(frozen["protocol"])
            or any(not math.isclose(v, frozen["parameters"][k], rel_tol=1e-12, abs_tol=1e-12)
                   for k,v in reproduced["parameters"].items())
            or any(not math.isclose(actual[key], saved[key], rel_tol=1e-12, abs_tol=1e-12)
                   for actual,saved in zip(reproduced["blind_predictions"],frozen["blind_predictions"])
                   for key in ("ef","contrast"))):
        raise ValueError("Cardiac training data or model changed since held-out predictions were frozen.")
    held_out = json.loads((DATA / "dox_ef_validation.json").read_text())
    studies = sorted({r["study"] for r in rows})
    sensitivity = [fit([r for r in rows if r["study"] != study]) for study in studies] if len(studies) >= 3 else []
    return {"version": VERSION, "fingerprint": _digest(frozen), "protocol": PROTOCOL, "model": frozen["parameters"],
            "training": rows, "studies": len(studies), "sensitivity": sensitivity, "schedules": _schedules(rows),
            "max_day": max(r["day"] for r in rows), "max_dose": max(r["dose"] for r in rows),
            "max_injection": max(mg for r in rows for _,mg in r["doses"]), "validation": validate(frozen,held_out)}


def _schedules(rows):
    schedules = []
    seen = set()
    # Longest real schedules first; shorter observed visits can be prefixes.
    for row in sorted(rows, key=lambda r: -len(r["doses"])):
        if row["dose"] <= 0:
            continue
        template = [(day, round(mg / row["dose"], 8)) for day,mg in row["doses"]]
        key = tuple(template)
        if key in seen:
            continue
        seen.add(key)
        schedules.append({"days": [d for d,_ in template], "fractions": [mg / row["dose"] for _,mg in row["doses"]],
                          "original_dose": row["dose"], "study": row["study"]})
    return schedules


def administration_days(schedule, total, per_dose):
    """Read an explicit day-zero schedule or a uniform daily/weekly schedule."""
    text = " ".join((schedule or "").lower().strip().rstrip(".").split())
    text = re.sub(r",?\s+and\s+", ", ", text)
    if re.fullmatch(r"(?:one|single) (?:dose|injection|administration)(?: on day 0)?", text):
        return (0,)
    explicit = re.fullmatch(r"(?:on )?days? (0(?:\s*,\s*\d+(?:\.\d+)?)+|0)", text)
    if explicit:
        days = tuple(float(value) for value in explicit[1].split(","))
        return days if days == tuple(sorted(set(days))) else ()
    repeating = re.fullmatch(
        r"(?:once )?(daily|weekly)(?: (?:for |[x×]\s*)(\d+)(?: (days?|weeks?|doses?|injections?))?)?",
        text,
    )
    if not repeating or (_number(per_dose) and per_dose <= 0):
        return ()
    cadence, specified, units = repeating.groups()
    if units and units.rstrip("s") in ("day", "week") and (cadence, units.rstrip("s")) not in (
        ("daily", "day"), ("weekly", "week"),
    ):
        return ()
    observed_count = total / per_dose if _number(total) and _number(per_dose) else None
    if specified:
        count = int(specified)
        if observed_count is not None and not math.isclose(observed_count, count):
            return ()
    elif _number(observed_count) and math.isclose(observed_count, round(observed_count)):
        count = round(observed_count)
    else:
        return ()
    interval = 1 if cadence == "daily" else 7
    return tuple(interval * index for index in range(count)) if 1 <= count <= 32 else ()


def schedule_support(summary, days):
    """Use only observations with the complete requested equal-dose history."""
    return [dict(row, dose_mg_kg=row["dose"]) for row in summary["training"]
            if tuple(day for day, _ in row["doses"]) == days
            and all(math.isclose(mg, row["dose"] / len(days)) for _, mg in row["doses"])]


def fitted_forecast(summary, day, total, days):
    """Predict the group contrast from the frozen fit, without a predictive interval."""
    mean_effect = prediction(summary["model"], day, [(visit, total / len(days)) for visit in days])["contrast"]
    check = summary["validation"]
    first = check["visits"][0]
    studies = {row["study"]: {"id": row["study"], "title": row["title"], "url": row["url"]}
               for row in summary["training"]}
    return {"effect": mean_effect, "day": day, "dose_mg_kg": total, "administration_days": days,
            "training_studies": summary["studies"], "sources": list(studies.values()), "fingerprint": summary["fingerprint"],
            "validation": {"mae": check["mae"], "null_mae": check["null_mae"], "visits": len(check["visits"]),
                           "studies": len({row["study"] for row in check["visits"]}),
                           "source": {key: first[key] for key in ("title", "url")}}}


def trajectory(summary, schedule_index, total):
    schedules = summary["schedules"]
    if type(schedule_index) is not int or not 0 <= schedule_index < len(schedules):
        raise ValueError("Choose an available dose schedule.")
    schedule = schedules[schedule_index]
    max_total = min(summary["max_dose"], summary["max_injection"] / max(schedule["fractions"]))
    if not _number(total) or total < 0 or total > max_total + 1e-6:
        raise ValueError(f"The fitted range for this schedule is 0–{max_total:g} mg/kg total.")
    doses = list(zip(schedule["days"], [total * f for f in schedule["fractions"]]))
    points = []
    days = sorted(set(range(math.floor(summary["max_day"])+1)) | {summary["max_day"]} | set(schedule["days"]))
    for day in days:
        point = prediction(summary["model"],day,doses)
        variants = [prediction(m,day,doses)["ef"] for m in summary["sensitivity"]]
        if variants:
            point.update(low=min(variants),high=max(variants))
        point["cumulative"] = sum(mg for start,mg in doses if start <= day)
        points.append(point)
    observations = []
    for row in summary["training"]:
        given = [(t,v) for t,v in doses if t <= row["day"] and v > 0]
        if len(given) == len(row["doses"]) and all(
                t == rt and math.isclose(v,rv,abs_tol=1e-5)
                for (t,v),(rt,rv) in zip(given,row["doses"])):
            observations.append({"day": row["day"], "ef": row["treated"], "study": row["study"]})
    return {"data_kind": VIRTUAL_MOUSE_STAMP, "schedule": schedule_index, "total": total, "doses": doses,
            "points": points, "observations": observations}
