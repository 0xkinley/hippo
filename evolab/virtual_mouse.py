"""Statistical virtual mouse for reviewed mouse comparisons and reproducible simulated cohorts."""

import hashlib
import json
import math
import re
from collections import defaultdict

import numpy as np

from . import evidence
from .multisite import t975
from .storage import VIRTUAL_MOUSE_STAMP as STAMP, file_lock, read_json, utc_now, write_json


SCALES = {"percentage_points", "percent_change", "log2_fold"}
NUM = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"
WINDOWS = {"dose_relative": 0.20, "day_relative": 0.25, "day_minimum": 1,
           "rule": "Within 20% of the target cumulative dose and 25% of the observation day (minimum one day), inside the observed dose–day region."}


def _text(value, field, *, required=False, limit=250):
    if value is None and not required:
        return ""
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise ValueError(f"Supply a valid {field}.")
    return " ".join(value.split())


def _number(value, field, minimum=-1e12, maximum=1e12):
    if type(value) not in (int, float) or not minimum <= value <= maximum:
        raise ValueError(f"Supply a finite {field} between {minimum:g} and {maximum:g}.")
    return float(value)


def _count(value, field, low=2, high=1000000):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"Supply an integer {field} between {low} and {high}.")
    return value


def _norm(value):
    return " ".join(str(value or "").casefold().split())


def _endpoint(value):
    # Strip only explicit percentage units or a redundant expansion of a cardiac abbreviation.
    name = re.sub(r"\s*\((?:%|percent)\)\s*$", "", _norm(value))
    name = re.sub(r"\b(ejection fraction)\s*\((?:lv)?ef\)", r"\1", name)
    name = re.sub(r"\b(fractional shortening)\s*\(fs\)", r"\1", name)
    return {"ef": "ejection fraction", "lvef": "left ventricular ejection fraction",
            "lv ejection fraction": "left ventricular ejection fraction", "fs": "fractional shortening"}.get(name, name)


def _scale(endpoint):
    name = _endpoint(endpoint)
    if re.search(r"\b(ejection fraction|fractional shortening)$", name):
        return "percentage_points"
    if re.search(r"\b(expression|abundance)\b", name):
        return "log2_fold"
    return "percent_change"


def _key(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _day(label):
    if _norm(label) == "baseline":
        return 0.
    match = re.fullmatch(r"(?:day\s+(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*days?|week\s+(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*weeks?)",
                         _norm(label))
    if not match:
        return None
    days, days2, weeks, weeks2 = match.groups()
    return float(days or days2) if days or days2 else 7 * float(weeks or weeks2)


def _mouse_papers(rows):
    return {pmid: r for pmid, r in evidence.eligible_publications(rows).items() if r.get("species") == "mouse" or
            any(f.get("species") == "mouse" for f in r.get("findings", []))}


def _context(data, source_only=False):
    if not isinstance(data, dict):
        raise ValueError("Supply an object with the observation details.")
    result = {field: _text(data.get(field), field, required=field == "endpoint" or
                           (not source_only and field in {"exposure", "comparator"}))
              for field in ("endpoint", "exposure", "comparator", "coexposure", "strain", "sex", "unit")}
    result["day"] = _number(data.get("day"), "observation day", 0, 100000)
    dose = data.get("dose_mg_kg")
    result["dose_mg_kg"] = None if dose is None else _number(dose, "cumulative dose in mg/kg", 0, 1e7)
    result["species"] = _norm(_text(data.get("species", "mouse"), "species", required=True))
    if result["species"] != "mouse":
        raise ValueError("The virtual mouse accepts mouse measurements only.")
    scale = data.get("scale") or _scale(result["endpoint"])
    if not isinstance(scale, str) or scale not in SCALES:
        raise ValueError("Choose a supported effect scale.")
    if _scale(result["endpoint"]) == "percentage_points" and scale != "percentage_points":
        raise ValueError("Enter ejection fraction and fractional shortening as percentage-point differences.")
    result["scale"] = scale
    return result


def _convert(payload, result):
    """Normalize an independent-arm contrast, propagating the uncertainty of both group means."""
    kind, scale = result["record_type"], result["scale"]
    result.update(effect=None, variance=None)
    if kind == "source_only":
        return
    if kind == "arms":
        if not result["unit"]:
            raise ValueError("Supply the measurement unit for both groups.")
        if scale in ("log2_fold", "percent_change") and re.search(r"\b(?:log\d*|ct|cq|threshold cycles?)\b|Δ\s*(?:ct|cq)",
                                                               result["unit"], re.I):
            raise ValueError("Use linear-scale group means, or supply the reported effect and SE on its analysis scale.")
        for arm in ("control", "treated"):
            result[arm + "_mean"] = _number(payload.get(arm + "_mean"), arm + " mean")
            result[arm + "_sd"] = _number(payload.get(arm + "_sd"), arm + " animal-level SD", 0)
            result[arm + "_n"] = _count(payload.get(arm + "_n"), arm + " animal count")
        a, b = result["control_mean"], result["treated_mean"]
        va = result["control_sd"] ** 2 / result["control_n"]
        vb = result["treated_sd"] ** 2 / result["treated_n"]
        if scale == "percentage_points":
            if not (0 <= a <= 100 and 0 <= b <= 100) or _norm(result["unit"]) not in {"%", "percent", "percentage"}:
                raise ValueError("Use percentage means between 0 and 100 and unit %.")
            result["effect"], result["variance"] = b - a, va + vb
        elif a <= 0 or b <= 0:
            raise ValueError("Ratio effects require positive means on a linear measurement scale.")
        elif scale == "log2_fold":
            se_a, se_b = math.sqrt(va) / a, math.sqrt(vb) / b
            result["effect"] = math.log2(b) - math.log2(a)
            result["variance"] = (se_b * se_b + se_a * se_a) / math.log(2)**2
        else:
            ratio = b / a
            se_a, se_b = 100 * ratio * math.sqrt(va) / a, 100 * math.sqrt(vb) / a
            result["effect"] = 100 * (ratio - 1)
            result["variance"] = se_b * se_b + se_a * se_a
    else:
        value = _number(payload.get("value"), "reported contrast")
        se = payload.get("se")
        if se is not None:
            se = _number(se, "sampling standard error", 1e-12)
        result.update(value=value, se=se)
        if payload.get("n") is not None:
            result["n"] = _count(payload["n"], "reported animal count")
        if kind == "fold_change":
            if scale != "log2_fold" or value <= 0:
                raise ValueError("A reported fold change must be positive and use the log2 fold scale.")
            result["effect"] = math.log2(value)
            log_se = se / value / math.log(2) if se is not None else None
            result["variance"] = None if log_se is None else log_se * log_se
        else:
            if kind == "percent_change" and scale != "percent_change":
                raise ValueError("A relative percentage has a different scale from a percentage-point difference.")
            if scale == "percentage_points" and not -100 <= value <= 100:
                raise ValueError("A percentage-point difference must lie within −100 to 100.")
            if scale == "percent_change" and value < -100:
                raise ValueError("A relative change from a positive baseline must be at least −100%.")
            result["effect"], result["variance"] = value, None if se is None else se**2
    if any(v is not None and not math.isfinite(v) for v in (result["effect"], result["variance"])):
        raise ValueError("The reported measurements exceed the numerical range.")
    # An observed zero variance gives no reliable study precision.
    if result["variance"] == 0:
        result["variance"] = None


def _measurement_identity(rec):
    return _key([rec["pmid"], _norm(rec["locator"]), _endpoint(rec["endpoint"]), rec["day"], _norm(rec["exposure"]),
                 _norm(rec["comparator"]), _norm(rec["coexposure"]), rec["dose_mg_kg"], rec["cohort_id"],
                 _norm(rec["sex"]), _norm(rec["strain"])])


def save_measurement(folder, rows, payload):
    """Researcher transcriptions carry a publication, exact location and digest of the included source."""
    if not isinstance(payload, dict):
        raise ValueError("Supply a measurement.")
    kind = payload.get("record_type")
    if not isinstance(kind, str) or kind not in {"source_only", "arms", "percent_change", "fold_change", "effect"}:
        raise ValueError("Choose a source citation, group summaries, or a reported contrast.")
    pmid = _text(payload.get("pmid"), "included PMID", required=True)
    paper = _mouse_papers(rows).get(pmid)
    if not paper:
        raise ValueError("Choose a current, eligible mouse publication from Know.")
    locator = _text(payload.get("locator"), "figure, table or passage", required=True, limit=500)
    rec = _context(payload, source_only=kind == "source_only")
    dose_status = payload.get("dose_status", "not applicable" if "dose_mg_kg" in payload else "unreported")
    if rec["dose_mg_kg"] is None and dose_status not in ("unreported", "not applicable"):
        raise ValueError("For an empty dose, choose unreported or not applicable.")
    rec["dose_status"] = "reported" if rec["dose_mg_kg"] is not None else dose_status
    rec.update(pmid=pmid, digest=paper["digest"], locator=locator, record_type=kind,
               cohort_id=_text(payload.get("cohort_id"), "shared cohort identifier") or pmid,
               by="Researcher transcription", pubmed_url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/")
    _convert(payload, rec)
    identity = _measurement_identity(rec)
    path = folder / "mouse-measurements.json"
    with file_lock(folder / "mouse-measurements.lock", blocking=True):
        saved = read_json(path) if path.exists() else {}
        existing = next((k for k, r in saved.items() if _measurement_identity(r) == identity), None)
        target = payload.get("id")
        if target is not None and (not isinstance(target, str) or target not in saved):
            raise ValueError("This measurement no longer exists. Reload the publication entries.")
        if target and existing and target != existing:
            raise ValueError("Another entry already describes the edited measurement.")
        rec["id"] = target or existing or identity
        previous = saved.get(rec["id"])
        if previous and previous["revision"] != payload.get("revision"):
            if all(previous.get(k) == v for k, v in rec.items()):
                return {k: v for k, v in previous.items() if k != "history"}
            raise ValueError("This measurement already exists. Reload its revision before correcting it.")
        rec.update(revision=_key(rec), saved_at=utc_now())
        prior = [] if not previous else [*previous.get("history", []), {k:v for k,v in previous.items() if k != "history"}]
        saved[rec["id"]] = {**rec, "history": prior}
        write_json(path, saved)
    return rec


def _from_finding(row, finding):
    """Only automatically read explicitly labelled arm summaries or endpoint-specific relative changes."""
    endpoint, passage = finding["endpoint"], finding.get("quote", "")
    dose_match = re.search(r"(?:cumulative|total) dose (?:of )?(" + NUM + r")\s*mg/kg\b", finding.get("intervention", ""), re.I)
    result = {"pmid": row["pmid"], "endpoint": endpoint, "exposure": finding.get("intervention", ""),
              "comparator": finding.get("comparator", ""), "coexposure": "", "species": finding.get("species"),
              "strain": row.get("strain", ""), "sex": row.get("sex", ""), "direction": finding.get("direction", ""),
              "locator": "Title/abstract", "quote": passage, "by": row["by"], "digest": row["digest"],
              "day": _day(finding.get("time_point")), "time_point": finding.get("time_point", ""),
              "dose_mg_kg": float(dose_match[1]) if dose_match else None, "dose_status": "reported" if dose_match else "unreported",
              "cohort_id": row["pmid"],
              "pubmed_url": f"https://pubmed.ncbi.nlm.nih.gov/{row['pmid']}/", "record_type": "direction_only",
              "scale": _scale(endpoint), "effect": None, "variance": None, "unit": ""}
    # A single AI reading can describe reported direction, but cannot establish
    # the quantitative inputs for a forecast or a forecast-based power estimate.
    if (row.get("status") != "checked" or not evidence.usable(row) or evidence.bundled_endpoint(endpoint)
            or not passage or finding.get("species") != "mouse"):
        return result
    # Unlabelled “±” or a total study n must never turn into independent group SDs and counts.
    arm = r"(" + NUM + r")\s*(%|[a-zA-Zµ/]+)\s*\(SD\s+(" + NUM + r")\s*,\s*n\s*=\s*(\d+)\)"
    pair = re.search(re.escape(endpoint) + r"\s*:\s*control\s+" + arm + r"\s*[;,]\s*treated\s+" + arm, passage, re.I)
    abstract = row.get("abstract") or ""
    if isinstance(abstract, list):
        abstract = " ".join(abstract)
    paired = re.search(r"\b(?:paired[- ](?:sample|design|comparison)|cross[- ]?over|same (?:mice|animals)|within[- ](?:subject|animal))s?\b",
                       " ".join([row.get("title", ""), abstract, passage]), re.I)
    if pair and not paired and _norm(pair[2]) == _norm(pair[6]):
        result.update(record_type="arms", control_mean=float(pair[1]), unit=pair[2], control_sd=float(pair[3]),
                      control_n=int(pair[4]), treated_mean=float(pair[5]), treated_sd=float(pair[7]), treated_n=int(pair[8]))
        try:
            _convert(result, result)
        except (ValueError, OverflowError):
            result.update(record_type="direction_only", effect=None, variance=None)
        return result
    # Require the same endpoint and comparator in the sentence itself.
    comparison = finding.get("comparator", "")
    if not comparison:
        return result
    compared = (r"\s*(?:\(n\s*=\s*\d+\)\s*)?(?:versus|vs\.?|compared (?:with|to)|relative to|that of)\s+(?:the\s+)?" +
                re.escape(comparison) + r"(?!\w)")
    change = re.search(re.escape(endpoint) + r"\s+(?:was |is )?(increased|decreased) by\s+(" + NUM + r")\s*%" + compared, passage, re.I)
    fold = re.search(re.escape(endpoint) + r"\s+was\s+(" + NUM + r")[ -]fold" + compared, passage, re.I)
    if change and result["scale"] == "percent_change" and float(change[2]) >= 0:
        result.update(record_type="percent_change", value=float(change[2]) * (1 if _norm(change[1]) == "increased" else -1))
    elif fold and result["scale"] == "log2_fold" and float(fold[1]) > 0:
        result.update(record_type="fold_change", value=float(fold[1]))
    if "value" in result:
        try:
            _convert(result, result)
        except (ValueError, OverflowError):
            result.update(record_type="direction_only", effect=None, variance=None)
    if result["record_type"] == "percent_change":
        n = re.search(r"\bn\s*=\s*(\d+)", passage, re.I)
        if n:
            result["n"] = int(n[1])
    return result


def records(folder, rows, *, include_calibration=True):
    papers = _mouse_papers(rows)
    result = {"quantitative": [], "direction_only": [], "measurement_sources": [], "eligible_pmids": sorted(papers)}
    for paper in papers.values():
        findings = [f for f in paper.get("findings", []) if f.get("species") == "mouse"]
        comparisons = defaultdict(set)
        for f in findings:
            comparisons[(_endpoint(f["endpoint"]), f.get("quote"))].add(
                (f.get("intervention"), f.get("comparator"), f.get("time_point")))
        for finding in findings:
            entry = _from_finding(paper, finding)
            if len(comparisons[(_endpoint(finding["endpoint"]), finding.get("quote"))]) > 1:
                # A passage assigned to several contrasts cannot uniquely identify which animals supplied its numbers.
                entry.update(record_type="direction_only", effect=None, variance=None)
            result["direction_only" if entry["effect"] is None else "quantitative"].append(entry)
    path = folder / "mouse-measurements.json"
    for saved in (read_json(path).values() if path.is_file() else []):
        item = {k:v for k,v in saved.items() if k != "history"}
        paper = papers.get(item["pmid"])
        if paper and paper.get("digest") == item["digest"]:
            result["measurement_sources"].append(item)
            if item["effect"] is not None:
                result["quantitative"].append(item)
    from .agents.extraction import mouse_records
    verified = mouse_records(folder, papers)
    result["quantitative"].extend(verified)
    result["measurement_sources"].extend(verified)
    calibration = folder.parent.parent / "virtual-mouse" / "calibration.json"
    if include_calibration and calibration.is_file():
        result["quantitative"].extend(check["measurement"] for check in read_json(calibration).values()
                                       if check["project_id"] == folder.name)
    return result


def pool_effects(effects, variances, relevance=None):
    """DerSimonian–Laird tau² with modified Hartung–Knapp mean SE and a t(k−1) prediction range."""
    # Cochrane Handbook, section 10.10.4.3, for the new-study interval on the effect scale.
    y, v = np.asarray(effects, dtype=float), np.asarray(variances, dtype=float)
    if y.ndim != 1 or y.shape != v.shape or len(y) < 2 or not np.isfinite(y).all() or not np.isfinite(v).all() or (v <= 0).any():
        raise ValueError("Pooling needs at least two independent effects with positive sampling variances.")
    k = len(y)
    fixed = 1 / v
    q = float(np.sum(fixed * (y - np.average(y, weights=fixed))**2))
    # Sum over off-diagonal products divided by sum(w); this form avoids subtracting near-equal values.
    c = float(2 * np.sum(fixed[1:] * np.cumsum(fixed[:-1])) / np.sum(fixed))
    tau2 = max(0., (q - k + 1) / c)
    weights = 1 / (v + tau2)
    if relevance is not None:
        relevance = np.asarray(relevance, dtype=float)
        if relevance.shape != v.shape or not np.all((relevance > 0) & (relevance <= 1)):
            raise ValueError("Relevance weights must be between zero and one.")
        # Study sampling variances determine heterogeneity, independently of target-specific soft matching.
        weights *= relevance
    mean = float(np.average(y, weights=weights))
    q_random = float(np.sum(weights * (y - mean)**2))
    mean_var = float(max(1., q_random / (k - 1)) / weights.sum())
    critical = t975(k - 1)
    ci_half = critical * math.sqrt(mean_var)
    predictive_sd = math.sqrt(mean_var + tau2)
    pi_half = critical * predictive_sd
    return {"effect": mean, "confidence_interval": [mean-ci_half, mean+ci_half],
            "prediction_interval": [mean-pi_half, mean+pi_half], "tau2": tau2,
            "i2": 100 * max(0., 1 - (k - 1) / q) if q else 0.,
            "mean_variance": mean_var, "predictive_sd": predictive_sd, "df": k - 1}


def _comparable(record, query):
    return (record.get("species") == "mouse" and _endpoint(record["endpoint"]) == _endpoint(query["endpoint"])
            and record.get("scale") == query["scale"]
            and all(_norm(record.get(f)) == _norm(query[f]) for f in ("exposure", "comparator", "coexposure")))


def _penalty(record, query):
    # Explicit sensitivity weighting. A missing or different requested animal attribute halves precision.
    return 2 ** sum(bool(query[a]) and _norm(record.get(a)) != _norm(query[a]) for a in ("strain", "sex"))


def _identity_groups(candidates):
    """Linked PMIDs and shared animal cohort IDs each induce dependence, including transitive links."""
    parents = {}

    def root(key):
        parents.setdefault(key, key)
        while key != parents[key]:
            parents[key] = parents[parents[key]]
            key = parents[key]
        return key

    for rec in candidates:
        a = root(("paper", rec["pmid"]))
        b = root(("cohort", rec["cohort_id"]))
        parents[b] = a
    groups = defaultdict(list)
    for rec in candidates:
        groups[root(("paper", rec["pmid"]))].append(rec)
    return groups.values()


def _calibration_key(query):
    return _key([_endpoint(query["endpoint"]), query["scale"], _norm(query["species"]), _norm(query["exposure"]),
                 _norm(query["coexposure"]), _norm(query["comparator"])])


def _inside_observed_settings(records, query):
    """For a drug, require joint dose/day support (convex hull), including degenerate lines or a single point."""
    if query["dose_mg_kg"] is None:
        return min(r["day"] for r in records) <= query["day"] <= max(r["day"] for r in records)
    points = sorted({(r["dose_mg_kg"], r["day"]) for r in records})
    target = (query["dose_mg_kg"], query["day"])
    if target in points:
        return True
    if not points[0][0] <= target[0] <= points[-1][0] or not min(p[1] for p in points) <= target[1] <= max(p[1] for p in points):
        return False

    def cross(a, b, c):
        return (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0])

    def boundary(seq):
        hull = []
        for point in seq:
            while len(hull) >= 2 and cross(hull[-2], hull[-1], point) <= 0:
                hull.pop()
            hull.append(point)
        return hull

    hull = boundary(points)[:-1] + boundary(reversed(points))[:-1]
    return all(cross(a, b, target) >= -1e-12 for a, b in zip(hull, hull[1:] + hull[:1]))


def _source_trace(records):
    """Snapshot the reported inputs with their normalized contrast, even when no forecast is possible."""
    fields = ("pmid", "locator", "by", "digest", "revision", "effect", "variance", "day", "dose_mg_kg", "cohort_id", "strain", "sex")
    reported = ("record_type", "endpoint", "scale", "unit", "species", "exposure", "coexposure", "comparator",
                "dose_status", "control_mean", "control_sd", "control_n", "treated_mean", "treated_sd", "treated_n",
                "value", "se", "n", "verification_status", "extractor_run", "verifier_run", "citations")
    return [{**{k: r.get(k) for k in fields}, **{k: r[k] for k in reported if k in r}} for r in records]


def _shell(query, status, reason, candidates=()):
    return {"status": status, "reason": reason, "query": query, "scale": query.get("scale"),
            "effect": None, "prediction_interval": None, "confidence_interval": None,
            "tau2": None, "i2": None, "windows": WINDOWS, "warnings": [],
            "studies": sorted({r["pmid"] for r in candidates}), "records": _source_trace(candidates),
            "unit": None, "control_mean": None, "control_sd": None, "treated_sd": None}


def _arm_stats(result, chosen):
    """Keep between-study effect uncertainty separate from animal-level standard deviations."""
    arms = [r for r in chosen if r["record_type"] == "arms"]
    if not arms or len({_norm(r["unit"]) for r in arms}) != 1:
        result["warnings"].append("Individual animal draws need arm means and within-arm SDs in a common unit.")
        return
    raw_weights = [r["control_n"] for r in arms]
    result["control_mean"] = float(np.average([r["control_mean"] for r in arms], weights=raw_weights))
    for arm in ("control", "treated"):
        result[arm + "_sd"] = math.sqrt(float(np.average([r[arm + "_sd"]**2 for r in arms],
                                                         weights=[r[arm + "_n"] - 1 for r in arms])))
    result["unit"] = arms[0]["unit"]
    result["animal_sd_sources"] = [r["pmid"] for r in arms]
    result["control_sources"] = [{key: r[key] for key in
                                  ("pmid", "cohort_id", "control_mean", "control_n", "control_sd")} for r in arms]
    result["cohort_assumptions"] = (
        "One uncertain new-study contrast per intervention arm against a common control baseline. "
        "Conditional independent animal values use within-arm SDs and a bounded beta model for percentages "
        "or a positive lognormal model for ratio outcomes. New-study draws are conditioned on physical bounds.")


def _single_prediction(data, query, calibration):
    records_for_context = [r for r in data.get("quantitative", []) if _comparable(r, query)]
    eligible = [r for r in records_for_context if r.get("variance") is not None and r["variance"] > 0 and r.get("dose_status") != "unreported"
                and r.get("day") is not None and (r.get("dose_mg_kg") is None) == (query["dose_mg_kg"] is None)]
    if not eligible:
        pointers = [r for r in data.get("measurement_sources", []) if r.get("effect") is None and _comparable(r, query)]
        return _shell(query, "too little evidence", "No comparable mouse effect has a usable dose, observation day and sampling uncertainty.",
                      records_for_context + pointers)
    for attr in ("day", "dose_mg_kg"):
        target = query[attr]
        if target is not None:
            lo, hi = min(r[attr] for r in eligible), max(r[attr] for r in eligible)
            if not lo <= target <= hi:
                count = len(_identity_groups(eligible))
                label = "observation day" if attr == "day" else "cumulative dose (mg/kg)"
                span = f"{lo:g}" if lo == hi else f"{lo:g}–{hi:g}"
                reason = (f"Requested {label} {target:g}. The observed range is {span} across {count} independent "
                          f"{'study' if count == 1 else 'studies'}.")
                return _shell(query, "outside the evidence", reason, eligible)
    day_window = max(WINDOWS["day_minimum"], WINDOWS["day_relative"] * query["day"])
    dose = query["dose_mg_kg"]
    dose_window = WINDOWS["dose_relative"] * (dose or 0)
    candidates = [r for r in eligible if abs(r["day"] - query["day"]) <= day_window and
                  (dose is None or abs(r["dose_mg_kg"] - dose) <= dose_window)]
    def distance(rec):
        dose_distance = abs(rec["dose_mg_kg"] - dose) / dose_window if dose_window else 0
        # Pre-specified closest context; never select a study's most extreme or most precise estimate.
        return (abs(rec["day"] - query["day"]) / day_window + dose_distance, _penalty(rec, query),
                rec.get("by") != "Researcher transcription", rec["pmid"], rec.get("locator", ""), rec.get("id", ""))

    chosen = [min(group, key=distance) for group in _identity_groups(candidates)]
    if len(chosen) < 2:
        return _shell(query, "too little evidence", "Fewer than two independent mouse studies have comparable effects within the stated windows.", chosen)
    # The final independent sample must itself cover the target, without counting discarded visits.
    if not _inside_observed_settings(chosen, query):
        days = [r["day"] for r in chosen]
        doses = [r["dose_mg_kg"] for r in chosen if r["dose_mg_kg"] is not None]
        dose_span = f", doses {min(doses):g}–{max(doses):g} mg/kg" if doses else ""
        target_dose = f" at {dose:g} mg/kg" if dose is not None else ""
        reason = (f"Requested day {query['day']:g}{target_dose}. The paired settings in {len(chosen)} independent studies "
                  f"(days {min(days):g}–{max(days):g}{dose_span}) do not cover that combination.")
        return _shell(query, "outside the evidence", reason, chosen)
    result = _shell(query, "predicted", "Approximate 95% range for the underlying effect in a similar new study.", chosen)
    result.update(pool_effects([r["effect"] for r in chosen], [r["variance"] for r in chosen],
                               [1 / _penalty(r, query) for r in chosen]))
    result.update(method="DerSimonian–Laird random effects, modified Hartung–Knapp mean SE, Student t with k−1 df",
                  assumption="Direct evidence for this exposure and comparator.", case="direct",
                  records=_source_trace(chosen))
    if len(chosen) < 5:
        result["warnings"].append("Few independent studies. Heterogeneity and prediction interval coverage are uncertain.")
    if any(_penalty(r, query) != 1 for r in chosen):
        result["warnings"].append("Strain or sex differs or is unreported. Each unmatched requested attribute halves the study's input precision.")
    if len(chosen) < len(candidates):
        result["warnings"].append("Only one estimate per publication or shared animal cohort contributes.")
    _arm_stats(result, chosen)
    return _calibrate(result, calibration)


def _calibrate(result, calibration):
    from .forecast_scores import group_key
    group = (calibration or {}).get("groups", {}).get(_calibration_key(result["query"]), {})
    key, _, _ = group_key(result["query"], result.get("case"))
    performance = (calibration or {}).get("performance", {}).get(key, {})
    intrinsic = result.get("uncalibrated_predictive_sd", result["predictive_sd"])
    inherited = result["predictive_sd"] / intrinsic if intrinsic > 0 else 1.
    width_factor = max(inherited, math.sqrt(group.get("variance_inflation", 1.)), performance.get("width_factor", 1.))
    factor = width_factor ** 2
    result["variance_inflation"] = factor
    if factor > 1:
        result["predictive_sd"] = intrinsic * width_factor
        width = t975(result["df"]) * result["predictive_sd"]
        result["prediction_interval"] = [result["effect"] - width, result["effect"] + width]
        result["warnings"].append("Matched real-data checks widened this prediction interval.")
    return result


def predict(data, query, calibration=None):
    try:
        context = _context(query)
    except ValueError as error:
        return _shell({}, "missing inputs", str(error))
    # M1 extraction can establish that combined exposures were studied even without a numeric contrast.
    # Do not replace such direct evidence with an additive estimate.
    extra = context["coexposure"]
    direct = _single_prediction(data, context, calibration)
    if not extra or direct["status"] == "predicted":
        return direct
    def direct_documented(rec):
        if _comparable(rec, context):
            return True
        components = sorted(_norm(s) for s in rec.get("exposure", "").split(" + "))
        return (rec.get("species") == "mouse" and _endpoint(rec["endpoint"]) == _endpoint(context["endpoint"])
                and components == sorted((_norm(context["exposure"]), _norm(extra)))
                and _norm(rec.get("comparator")) == _norm(context["comparator"]))
    if any(direct_documented(rec) for key in ("quantitative", "measurement_sources", "direction_only") for rec in data.get(key, [])):
        direct["assumption"] = "Direct evidence exists for the combination. Its measurements determine eligibility."
        return direct
    # Component-specific evidence checks still apply. Score-based interval feedback
    # is applied once, for the model whose final contrast is being predicted.
    component_calibration = {"groups": (calibration or {}).get("groups", {})}
    first = _single_prediction(data, dict(context, coexposure=""), component_calibration)
    second = _single_prediction(data, dict(context, exposure=extra, dose_mg_kg=None, coexposure=""), component_calibration)
    result = _shell(context, "too little evidence", "Both component effects need comparable independent evidence within the stated windows.")
    result["assumption"] = "Assumption: no interaction, no published data for this combination in the reviewed evidence."
    result["case"] = "additive"
    result["studies"] = sorted(set(first["studies"] + second["studies"]))
    result["components"] = [first, second]
    if first["status"] != "predicted" or second["status"] != "predicted":
        if "outside the evidence" in {first["status"], second["status"]}:
            result["status"] = "outside the evidence"
        return result
    # Adding interval half widths corresponds to maximal positive covariance of component errors.
    # The unknown interaction is a structural assumption; no data identify its variance.
    mean = first["effect"] + second["effect"]
    df = min(first["df"], second["df"])
    width = sum(c["prediction_interval"][1] - c["effect"] for c in (first, second))
    result.update(status="predicted", effect=mean, df=df, predictive_sd=width / t975(df),
                  uncalibrated_predictive_sd=sum((c["prediction_interval"][1] - c["effect"]) /
                      math.sqrt(c["variance_inflation"]) for c in (first, second)) / t975(df),
                  prediction_interval=[mean-width, mean+width],
                  reason="Conditional additive estimate with the sum of component interval widths.",
                  warnings=["An unmeasured interaction could move the effect outside this range."],
                  records=first["records"] + second["records"])
    # Component-specific animal variability cannot identify response variation in a combination arm.
    result["warnings"].append("Measuring within-arm variability in the combination is necessary to draw individual animals.")
    return _calibrate(result, calibration)


def preview_settings(data, prediction, calibration=None):
    """Locate published observations and nearby settings without treating one paper as a forecast."""
    query = prediction["query"]
    if not query:
        return [], []
    observed = defaultdict(list)
    settings = set()
    published = set(data.get("eligible_pmids", ()))
    component = dict(query, coexposure="") if prediction.get("case") == "additive" else None
    for record in data.get("quantitative", ()):
        if (record.get("pmid") not in published or record.get("day") is None
                or record.get("dose_status") == "unreported" or record.get("effect") is None):
            continue
        key = record["day"], record.get("dose_mg_kg")
        if _comparable(record, query):
            observed[key].append(record)
            settings.add(key)
        elif component and _comparable(record, component):
            settings.add(key)
    target = query["day"], query["dose_mg_kg"]
    settings.discard(target)

    def distance(key):
        day, dose = key
        original = target[1]
        dose_distance = abs(dose - original) / max(original, 1) if dose is not None and original is not None else 0
        day_distance = abs(day - target[0]) / max(target[0], 1)
        return (dose is None) != (original is None), dose_distance + day_distance, abs(day - target[0]), day, dose or 0

    options = []
    for day, dose in sorted(settings, key=distance)[:12]:
        match = predict(data, {**query, "day": day, "dose_mg_kg": dose}, calibration)
        forecast = match["status"] == "predicted"
        actual = observed[day, dose]
        if forecast or actual:
            options.append({"day": day, "dose": dose, "kind": "forecast" if forecast else "measured",
                            "studies": len(match["studies"]) if forecast else len(_identity_groups(actual)),
                            "observations": _source_trace(actual), "effect": match["effect"], "case": match.get("case"),
                            "prediction_interval": match["prediction_interval"]})
        if len(options) == 4:
            break
    return _source_trace(observed[target]), options


def _absolute_mean(effect, scale, baseline):
    if scale == "percentage_points":
        return baseline + effect
    if scale == "percent_change":
        return baseline * (1 + effect / 100)
    try:
        return baseline * 2**effect
    except OverflowError:
        return math.inf


def _animal_draws(rng, mean, sd, n, scale):
    if sd == 0:
        return np.full(n, mean)
    if scale == "percentage_points":
        p = mean / 100
        precision = p * (1 - p) / (sd / 100)**2 - 1
        if precision <= 0:
            raise ValueError("The supplied mean and animal SD do not define a bounded percentage distribution.")
        return 100 * rng.beta(p * precision, (1-p) * precision, n)
    # A lognormal distribution preserves positivity and the source mean and SD on the original scale.
    spread = math.log1p((sd / mean)**2)
    return rng.lognormal(math.log(mean) - spread / 2, math.sqrt(spread), n)


def shared_control(predictions_by_arm):
    """Estimate the common baseline from compatible, nonduplicated reference-arm distributions."""
    if not isinstance(predictions_by_arm, dict) or not 1 <= len(predictions_by_arm) <= 32:
        raise ValueError("Supply one or more supported design arms.")
    predictions = list(predictions_by_arm.values())
    if any(not isinstance(p, dict) or p.get("status") != "predicted"
           or p.get("control_mean") is None or p.get("control_sd") is None or p.get("treated_sd") is None
           for p in predictions):
        raise ValueError("A common baseline needs a supported prediction and animal-level group measurements for every arm.")
    first = predictions[0]
    def visit(p):
        q = p["query"]
        return (_endpoint(q["endpoint"]), q["day"], _norm(q["species"]), _norm(q["sex"]), _norm(q["strain"]),
                _norm(q["comparator"]), q["scale"], _norm(p["unit"]))
    if any(visit(p) != visit(first) for p in predictions):
        raise ValueError("A shared cohort requires the same outcome, units, visit, comparator and animal population in every arm.")
    # Each animal cohort contributes only once to the common comparator distribution across matched arms.
    controls = []
    for group in _identity_groups([r for p in predictions for r in p.get("control_sources", [])]):
        reference = group[0]
        if any(r[k] != reference[k] for r in group for k in ("control_mean", "control_sd", "control_n")):
            raise ValueError("The reported control summaries for a shared animal cohort differ across arms.")
        controls.append(reference)
    if not controls:
        raise ValueError("The matched sources lack a checked control distribution.")
    baseline = float(np.average([r["control_mean"] for r in controls], weights=[r["control_n"] for r in controls]))
    baseline_sd = math.sqrt(float(np.average([r["control_sd"]**2 for r in controls],
                                             weights=[r["control_n"]-1 for r in controls])))
    for p in predictions:
        mean = _absolute_mean(p["effect"], p["scale"], baseline)
        if not math.isfinite(mean) or mean < 0 or (p["scale"] == "percentage_points" and mean > 100):
            raise ValueError("The shared baseline and pooled effect give an impossible arm mean on the measured scale.")
    return baseline, baseline_sd


def cohort(predictions_by_arm, n, seed, control_label=None):
    """One visit and outcome. One new-study effect draw per arm, then independent animal residuals."""
    n = _count(n, "virtual animal count per arm", low=1, high=10000)
    seed = _count(seed, "simulation seed", low=0, high=2**32-1)
    baseline, baseline_sd = shared_control(predictions_by_arm)
    if control_label is not None:
        control_label = _text(control_label, "control arm label", required=True)
        if control_label in predictions_by_arm:
            raise ValueError("Use distinct control and intervention arm names.")
    rng = np.random.default_rng(seed)
    query = next(iter(predictions_by_arm.values()))["query"]
    name = query["endpoint"]
    if _norm(name) in {"animal_id", "group", "time_point", "sex", "cage", "data_kind"}:
        raise ValueError("The outcome name collides with an animal data column.")
    groups = list(sorted(predictions_by_arm))
    if control_label:
        groups.insert(0, control_label)
    output = []
    for index, label in enumerate(groups):
        _text(label, "group label", required=True)
        mean, sd = baseline, baseline_sd
        if label != control_label:
            pred = predictions_by_arm[label]
            sd = pred["treated_sd"]
            # Conditional physical support, with no clipping of simulated raw measurements at a boundary.
            for _attempt in range(1000):
                effect = pred["effect"] + rng.standard_t(pred["df"]) * pred["predictive_sd"]
                mean = _absolute_mean(float(effect), query["scale"], baseline)
                if query["scale"] == "percentage_points":
                    if 0 < mean < 100 and sd**2 < mean * (100-mean):
                        break
                elif 0 < mean < 1e12:
                    break
            else:
                raise ValueError("The new-study range and within-arm variability cannot support physical animal values.")
        values = _animal_draws(rng, mean, sd, n, query["scale"])
        if not np.isfinite(values).all():
            raise ValueError("The source values exceed the finite cohort range.")
        for i, val in enumerate(values):
            output.append({"animal_id": f"SIM-{index+1}-{i+1}", "group": label, "sex": query["sex"],
                           "cage": "", "time_point": query["day"], name: float(val), "data_kind": STAMP})
    return output


def calibrated_context(root):
    """Coverage on independent, prospectively recorded checks. Inflation is specific to the matched effect."""
    path = root / "virtual-mouse" / "calibration.json"
    checks = read_json(path) if path.is_file() else {}
    groups = defaultdict(list)
    for row in checks.values():
        groups[row["context"]].append(row)
    summary = {}
    for key, observations in groups.items():
        covered = sum(r["covered"] for r in observations)
        ratios = [abs(r["observed"] - r["predicted"]) / r["raw_half_width"] for r in observations]
        # At least five independent real cohorts before adjusting. Never reduce model uncertainty.
        factor = 1.
        if len(ratios) >= 5 and sum(r <= 1 for r in ratios) < .95 * len(ratios):
            factor = max(1., float(np.quantile(ratios, .95, method="higher"))**2)
        summary[key] = {"checked": len(ratios), "covered": covered, "variance_inflation": factor}
    from . import forecast_scores
    result = {"checked": len(checks), "covered": sum(c["covered"] for c in checks.values()), "groups": summary}
    scores = forecast_scores.summary(root, checks.values())
    if scores:  # Preserve older evidence fingerprints until a real forecast has been scored.
        result["performance"] = scores
    return result


def registered_forecast(directory, forecast_id, frozen):
    fields = ("project_id", "design_hash", "prediction")
    if (not isinstance(frozen, dict) or not all(key in frozen for key in fields)
            or not isinstance(frozen["prediction"], dict) or not isinstance(frozen["prediction"].get("query"), dict)
            or frozen["prediction"].get("case") not in (None, "direct", "additive")
            or _key({k: frozen[k] for k in fields}) != forecast_id):
        return False
    slot = _key([frozen["project_id"], frozen["design_hash"], frozen["prediction"]["query"]])
    path = directory / ("registered-" + slot + ".json")
    return path.is_file() and read_json(path).get("forecast_id") == forecast_id


def freeze_prediction(root, project_id, design_hash, prediction):
    """First forecast per preregistered design setting. The caller verifies the arm and visit against the lock."""
    if not re.fullmatch(r"[a-f0-9]{12}", project_id) or not re.fullmatch(r"[a-f0-9]{64}", design_hash):
        raise ValueError("A forecast must identify its project and locked design.")
    if prediction.get("status") != "predicted":
        raise ValueError("Only a supported prediction can be registered for calibration.")
    value = {"project_id": project_id, "design_hash": design_hash, "prediction": prediction}
    key = _key(value)
    folder = root / "virtual-mouse" / "forecasts"
    path = folder / (key + ".json")
    with file_lock(folder / "forecasts.lock", blocking=True):
        slot_path = folder / ("registered-" + _key([project_id, design_hash, prediction["query"]]) + ".json")
        if slot_path.is_file() and read_json(slot_path)["forecast_id"] != key:
            return None
        if not path.is_file():
            write_json(path, {**value, "saved_at": utc_now()})
        if not slot_path.is_file():
            write_json(slot_path, {"forecast_id": key})
    return key


def record_calibration(root, forecast_id, observation, *, measurement_id):
    """M3 supplies the path and digest of its checked real analysis artifact, which contains the measurements."""
    from datetime import datetime, timezone

    if not isinstance(forecast_id, str) or not re.fullmatch(r"[a-f0-9]{64}", forecast_id):
        raise ValueError("Supply the registered forecast fingerprint.")
    measurement_id = _text(measurement_id, "unique lab cohort identifier", required=True)
    path = root / "virtual-mouse" / "forecasts" / (forecast_id + ".json")
    frozen = read_json(path)
    if not registered_forecast(path.parent, forecast_id, frozen):
        raise ValueError("Only the unchanged first registered forecast can be checked against observed effects.")
    if not isinstance(observation, dict):
        raise ValueError("Supply the measured analysis artifact.")
    project = (root / "research" / frozen["project_id"]).resolve()
    artifact = (project / _text(observation.get("artifact"), "real analysis artifact", required=True)).resolve()
    if not artifact.is_relative_to(project) or "simulations" in artifact.relative_to(project).parts or not artifact.is_file():
        raise ValueError("Choose a checked real analysis artifact in this project.")
    raw = artifact.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != observation.get("data_digest"):
        raise ValueError("The real analysis artifact digest does not match.")
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get("data_kind") != "real" or data.get("checked") is not True:
        raise ValueError("Calibration requires a checked real analysis.")
    if data.get("design_fingerprint") != frozen["design_hash"]:
        raise ValueError("The real analysis must identify the same locked design as the forecast.")
    measurements = [m for m in data.get("measurements", []) if m.get("measurement_id") == measurement_id]
    if len(measurements) != 1:
        raise ValueError("Choose one independent real measurement from this analysis.")
    observation = measurements[0]
    if observation.get("data_kind", "real") != "real":
        raise ValueError("The selected measurement must come from real animals.")
    try:
        observed_at = datetime.fromisoformat(observation["observed_at"])
        registered = datetime.fromisoformat(frozen["saved_at"])
        if not registered < observed_at <= datetime.now(timezone.utc):
            raise ValueError
    except (KeyError, ValueError, TypeError, OverflowError):
        raise ValueError("Use a real observation timestamp after the forecast was registered.") from None
    prediction = frozen["prediction"]
    query = _context(observation)
    if any(_norm(query[k]) != _norm(prediction["query"][k]) for k in
           ("endpoint", "exposure", "coexposure", "comparator", "species", "sex", "strain", "scale")) or any(
            query[k] != prediction["query"][k] for k in ("day", "dose_mg_kg")):
        raise ValueError("The observed group and visit do not match the registered forecast.")
    source = _text(observation.get("locator"), "real analysis result reference", required=True)
    record = {**query, "record_type": "arms", "by": "Your lab (checked real data)", "locator": source,
              "digest": digest, "pmid": "lab:" + measurement_id, "cohort_id": "lab:" + measurement_id}
    _convert(observation, record)
    if record["variance"] is None:
        raise ValueError("The observed independent groups need estimable variability.")
    if record["pmid"] in prediction["studies"] or any(
            r["cohort_id"] == record["cohort_id"] for r in prediction.get("records", [])):
        raise ValueError("This forecast already used the observation's cohort.")
    lo, hi = prediction["prediction_interval"]
    covered = lo <= record["effect"] <= hi
    calibration_key = _calibration_key(query)
    entry = {"project_id": frozen["project_id"], "forecast_id": forecast_id, "measurement_id": measurement_id,
             "context": calibration_key, "covered": covered, "observed": record["effect"],
             "predicted": prediction["effect"], "raw_half_width": (hi - lo) / (2 * math.sqrt(prediction.get("variance_inflation", 1.))),
             "measurement": record, "observed_at": observation["observed_at"]}
    members = observation.get("cohort_members", [])
    if not isinstance(members, list) or any(not isinstance(member, str) or not re.fullmatch("[a-f0-9]{64}", member)
                                             for member in members):
        raise ValueError("Use the animal cohort recorded in the checked lab analysis.")
    if members:
        entry["cohort_members"] = members
    # One prospective calibration vote per independent cohort for a given intervention/endpoint.
    key = _key([measurement_id, calibration_key])
    folder = root / "virtual-mouse"
    store_path = folder / "calibration.json"
    with file_lock(folder / "calibration.lock", blocking=True):
        rows = read_json(store_path) if store_path.is_file() else {}
        if key in rows and rows[key] != entry:
            raise ValueError("This animal cohort has already contributed to calibration for this comparison.")
        cohort = set(members)
        overlap = any(existing["project_id"] == entry["project_id"] and existing["context"] == calibration_key
                      and cohort.intersection(existing.get("cohort_members", [])) for existing in rows.values())
        if key not in rows and not overlap:
            rows[key] = entry
            write_json(store_path, rows)
    return calibrated_context(root)
