"""Aggregate analyses for a locked retrospective chart-review protocol."""

from collections import Counter
import math
import warnings

import numpy as np
from scipy import optimize, stats
from scipy.stats.contingency import odds_ratio, relative_risk
from statsmodels.discrete.discrete_model import Logit
from statsmodels.stats.proportion import proportion_confint
from statsmodels.tools.sm_exceptions import ConvergenceWarning, PerfectSeparationError, PerfectSeparationWarning, HessianInversionWarning

from .clinical_schema import ROBUST_LOGISTIC_CHECK
from .statistics_core import CONFIDENCE, _interval, holm_adjust

GROUPS = ("exposed", "comparison")
GROUP_LABELS = {"exposed": "Exposed", "comparison": "Comparison"}
DATA_LABELS = {"real": "Observed chart-review data", "synthetic": "SYNTHETIC – demonstration data"}
ALPHA = round(1 - CONFIDENCE, 2)
RELATIVE_DATES = {"followup_date": ("followup_days", "Days from index to last follow-up"),
                  "event_date": ("event_days", "Days from index to outcome")}


def _number(value):
    return float(value) if math.isfinite(value) else None


def _rate(events, total):
    return {
        "events": events, "total": total, "rate": events / total if total else None,
        "interval": [float(v) for v in proportion_confint(events, total, alpha=ALPHA, method="wilson")] if total else None,
        "method": "Wilson score interval", "confidence_level": 95,
    }


def _by_group(rows):
    return {group: [row for row in rows if row["group"] == group] for group in GROUPS}


def _table_and_missing(rows, fields):
    table, missingness = [], []
    for field in fields:
        key, label = field["key"], field["label"]
        if key in RELATIVE_DATES:
            key, label = RELATIVE_DATES[key]
        elif field.get("role") == "temporary":
            continue
        valid_rows = rows
        if key == "event_days":
            valid_rows = {group: [row for row in items if row.get("outcome_event") == 1] for group, items in rows.items()}
        values = {group: [row[key] for row in items if row.get(key) is not None] for group, items in valid_rows.items()}
        missingness.append({"key": key, "label": label, "groups": {
            group: {"missing": len(valid_rows[group]) - len(values[group]), "total": len(valid_rows[group])}
            for group in GROUPS
        }})
        if key != "age" and field.get("role") not in ("confounder", "baseline"):
            continue
        kind = field["type"]
        summaries = {}
        for group, sample in values.items():
            summary = {"n": len(sample), "total": len(valid_rows[group])}
            if kind == "binary":
                summary.update(positive=sum(sample), proportion=sum(sample) / len(sample) if sample else None)
            else:
                summary.update(_distribution(sample))
                if key == "age":
                    summary["age_90_plus"] = sum(bool(row.get("age_90_plus")) for row in valid_rows[group])
            summaries[group] = summary
        table.append({"key": key, "label": label, "type": kind, "unit": field.get("unit", ""), "groups": summaries})
    return table, missingness


def _distribution(values):
    if len(values) == 0:
        return {key: None for key in ("mean", "sd", "median", "q1", "q3", "whisker_low", "whisker_high")}
    sample = np.asarray(values, dtype=float)
    q1, median, q3 = np.percentile(sample, [25, 50, 75])
    iqr = q3 - q1
    return {
        "mean": float(sample.mean()), "sd": float(sample.std(ddof=1)) if len(sample) >= 2 else None,
        "median": float(median), "q1": float(q1), "q3": float(q3),
        "whisker_low": float(min(q1, np.min(sample[sample >= q1 - 1.5 * iqr]))),
        "whisker_high": float(max(q3, np.max(sample[sample <= q3 + 1.5 * iqr]))),
    }


def _flow(dataset, groups, incidence):
    raw = dataset.get("flow", {})
    included = sum(map(len, groups.values()))
    return {
        "submitted": raw.get("submitted", included), "excluded": raw.get("excluded", 0),
        "duplicates": raw.get("duplicates", 0), "included": included,
        "groups": {group: {"included": len(groups[group]), "analysed": incidence[group]["total"],
                           "missing_outcome": len(groups[group]) - incidence[group]["total"]} for group in GROUPS},
        "reason": "Flow counts cover datasets imported into EvoLab. Document eligibility exclusions before import separately.",
    }


def _risk_ratio(observed):
    counts = [(int(row[0]), int(row.sum())) for row in observed]
    rr = relative_risk(*counts[0], *counts[1])
    if min(row[0] for row in counts) == 0 or all(events == total for events, total in counts):
        # At the boundary, combine simultaneous exact binomial intervals. Their
        # ratio interval has at least the requested coverage by Bonferroni.
        exposed, other = [proportion_confint(events, total, alpha=ALPHA / 2, method="beta")
                          for events, total in counts]
        return _ratio(rr.relative_risk, (exposed[0] / other[1], exposed[1] / other[0] if other[0] else math.inf),
                      "Conservative ratio of simultaneous exact binomial intervals")
    return _ratio(rr.relative_risk, rr.confidence_interval(CONFIDENCE), "Katz log interval")


def outcome_p_value(a, n_exposed, c, n_comparison, rule):
    """The locked test, shared with the sparse-table disclosure check."""
    observed = np.array([[a, n_exposed - a], [c, n_comparison - c]], dtype=int)
    if min(observed.sum(axis=1)) == 0 or min(observed.sum(axis=0)) == 0:
        return None
    return _outcome_test(observed, rule)["p"]


def _outcome_test(observed, rule):
    test_result = {"rule": rule, "method": None, "p": None}
    expected = stats.contingency.expected_freq(observed)
    test_result["expected"] = expected.tolist()
    sparse = bool(np.min(np.minimum(observed, expected)) < 5)
    if rule == "fisher" or (rule == "auto" and sparse):
        test = stats.fisher_exact(observed, alternative="two-sided")
        test_result.update(method="Fisher’s exact test", statistic=None, p=float(test.pvalue))
    elif sparse:
        test_result["reason"] = "Some cells are sparse; the locked Pearson test needs at least 5 observed and 5 expected per cell."
    else:
        test = stats.chi2_contingency(observed, correction=False)
        test_result.update(method="Pearson chi-square test", statistic=float(test.statistic), p=float(test.pvalue))

    return test_result


def _comparison(incidence, rule, cohort):
    observed = np.array([[item["events"], item["total"] - item["events"]] for item in incidence.values()], dtype=int)
    result = {"table": observed.tolist(), "risk_ratio": None, "odds_ratio": None,
              "test": {"rule": rule, "method": None, "p": None}}
    if cohort and min(observed.sum(axis=1)) > 0 and observed[:, 0].sum() > 0:
        result["risk_ratio"] = _risk_ratio(observed)
    if min(observed.sum(axis=1)) == 0 or min(observed.sum(axis=0)) == 0:
        result["reason"] = ("One or both groups have no evaluable outcomes; record outcomes in both groups."
                            if min(observed.sum(axis=1)) == 0 else
                            "All evaluable records have the same outcome; the comparison needs events and non-events.")
        return result
    result["test"] = _outcome_test(observed, rule)

    # Keep the original counts for the test and report unbounded limits explicitly
    # when a zero cell makes a ratio non-finite.
    or_result = odds_ratio(observed, kind="conditional")
    or_interval = or_result.confidence_interval(CONFIDENCE)
    result["odds_ratio"] = _ratio(or_result.statistic, or_interval, "Exact conditional odds ratio and interval")
    return result


def _ratio(value, interval, method):
    return {"estimate": _number(value), "interval": [_number(bound) for bound in interval],
            "unbounded": {"estimate": math.isinf(value), "lower": math.isinf(interval[0]), "upper": math.isinf(interval[1])},
            "method": method, "confidence_level": 95}


def _check(name, passed, detail):
    return {"name": name, "passed": bool(passed), "detail": detail}


def _has_no_separation(design, outcomes):
    # A bounded separation search also detects quasi-separation when some
    # observations lie exactly on the separating hyperplane.
    signed = design * (outcomes * 2 - 1)[:, None]
    check = optimize.linprog(-signed.sum(axis=0), A_ub=-signed, b_ub=np.zeros(len(outcomes)),
                             bounds=(-1, 1), method="highs")
    return check.success and -check.fun <= 1e-7


def _fit(design, outcomes):
    try:
        with warnings.catch_warnings():
            for warning in (ConvergenceWarning, PerfectSeparationWarning, HessianInversionWarning, RuntimeWarning):
                warnings.simplefilter("error", warning)
            model = Logit(outcomes, design).fit(disp=False, maxiter=100)
    except (ValueError, ArithmeticError, np.linalg.LinAlgError, PerfectSeparationError,
            ConvergenceWarning, PerfectSeparationWarning, HessianInversionWarning, RuntimeWarning):
        return None
    if model.mle_retvals["converged"] and np.isfinite(model.conf_int()).all():
        return model
    return None


def _adjusted(rows, confounders, plan):
    result = {"method": "Complete-case logistic regression", "confounders": [
        {"key": item["key"], "label": item["label"]} for item in confounders
    ], "estimate": None, "checks": []}
    if not plan.get("adjust", True):
        result["reason"] = "The locked plan specifies an unadjusted analysis."
        return result
    if not confounders:
        result["reason"] = "No confounders were locked; specify confounders in Design before collecting new data."
        return result
    keys = [item["key"] for item in confounders]
    complete = [row for row in rows if row.get("outcome_event") is not None and all(row.get(key) is not None for key in keys)]
    events = sum(row["outcome_event"] for row in complete)
    result.update(n=len(complete), events=events, excluded=len(rows) - len(complete))
    results_by_group = _by_group(complete)
    overlap = all({row["outcome_event"] for row in group} == {0, 1} for group in results_by_group.values())
    result["checks"].append(_check("Events and non-events in both groups", overlap,
                                   "Checked on the records with every planned adjustment variable."))
    if not overlap:
        result["reason"] = "One or both groups lack events or non-events among complete records; add records with the outcome and all locked confounders."
        return result
    outcomes = np.array([row["outcome_event"] for row in complete], dtype=float)
    columns = np.array([[row["group"] == "exposed", *(row[key] for key in keys)] for row in complete], dtype=float)
    scales = columns.std(axis=0)
    # Standardise confounders for numerical stability while keeping the exposure
    # coefficient on its original exposed-versus-comparison scale.
    columns[:, 1:] = (columns[:, 1:] - columns[:, 1:].mean(axis=0)) / np.where(scales[1:] > 0, scales[1:], 1)
    design = np.column_stack((np.ones(len(complete)), columns))
    rank = np.linalg.matrix_rank(design) == design.shape[1]
    result["checks"].append(_check("Full-rank design", rank, "Checks for constant or exactly redundant fields."))
    if not rank:
        result["reason"] = "Locked confounders are constant or redundant in the complete records; check the source fields for variation and duplicates."
        return result
    separation_clear = _has_no_separation(design, outcomes)
    result["checks"].append(_check("No complete or quasi-complete separation", separation_clear,
                                   "Checks whether some linear combination of the locked predictors perfectly orders outcomes."))
    if not separation_clear:
        result["reason"] = "Separation or an inconclusive check prevents adjustment; the model needs better overlap between event and non-event records."
        return result
    ample_events = min(events, len(complete) - events) >= 10 * (design.shape[1] - 1)
    result["checks"].append(_check("Events per predictor", ample_events,
                                   "Fewer than ten events or non-events per predictor can make the estimate unstable."))
    max_condition = np.linalg.cond(design)
    result["checks"].append(_check("Numerical conditioning", max_condition <= 30,
                                   "Condition numbers above 30 on scaled predictors indicate possible multicollinearity."))
    fitted = _fit(design, outcomes)
    result["checks"].append(_check("Model convergence", fitted is not None,
                                   "Requires a converged fit and finite coefficient intervals."))
    if fitted is None:
        result["reason"] = "The locked model did not converge with finite intervals; check the complete-case counts and locked confounder values."
        return result

    continuous = [i + 2 for i, field in enumerate(confounders)
                  if field["type"] != "binary" and len(np.unique(design[:, i + 2])) > 2]
    if continuous:
        curved = np.column_stack((design, design[:, continuous] ** 2))
        expanded = _fit(curved, outcomes) if np.linalg.matrix_rank(curved) == curved.shape[1] else None
        p_curvature = float(stats.chi2.sf(max(0, 2 * (expanded.llf - fitted.llf)), len(continuous))) if expanded else None
        passed = p_curvature is not None and p_curvature >= ALPHA
        result["checks"].append({**_check("Curvature in continuous confounders", passed,
                                          "Likelihood-ratio screen for added quadratic terms. This screen does not establish linearity."),
                                 "p": p_curvature})
        if not passed:
            result["reason"] = ("The curvature screen was inconclusive; check the range of the locked continuous confounders."
                                if p_curvature is None else
                                "The curvature screen flagged the locked linear model; review the model assumptions before interpreting adjustment.")
            return result
    try:
        estimate = math.exp(fitted.params[1])
        interval = [math.exp(bound) for bound in fitted.conf_int(alpha=ALPHA)[1]]
    except OverflowError:
        result["reason"] = "The adjusted interval is too wide to estimate reliably; check the complete-case group counts and confounder overlap."
        return result
    result.update(estimate=estimate, interval=interval, p=float(fitted.pvalues[1]), confidence_level=95)
    # An independent empirical sandwich covariance for the same complete-case
    # exposure coefficient. Only decision agreement can enter a released package.
    try:
        predicted = fitted.predict(design)
        bread = np.linalg.inv(design.T @ ((predicted * (1 - predicted))[:, None] * design))
        scores = (outcomes - predicted)[:, None] * design
        variance = (bread @ (scores.T @ scores) @ bread.T)[1, 1]
        if np.isfinite(variance) and variance > 0:
            robust_p = 2 * stats.norm.sf(abs(fitted.params[1]) / math.sqrt(variance))
            result["checks"].append(_check(ROBUST_LOGISTIC_CHECK,
                (robust_p < ALPHA) == (result["p"] < ALPHA),
                "Sensitivity analysis with empirical sandwich uncertainty on the same complete cases."))
    except np.linalg.LinAlgError:
        pass
    return result


def _paired_test(before, after, method):
    name = "Wilcoxon signed-rank test" if method == "wilcoxon" else "Paired t-test"
    result = {"method": name, "p": None, "estimate": None, "interval": None, "n": len(before)}
    if len(before) < 2:
        found = "Only 1 complete pair" if len(before) == 1 else "No complete pairs"
        result["reason"] = f"{found}; at least 2 needed."
        return result
    change = np.asarray(after) - np.asarray(before)
    if method == "wilcoxon":
        result.update(estimate=float(np.median(change)), effect="Median within-patient change")
        result["caveat"] = "The signed-rank test assumes a symmetric distribution of within-patient changes."
        if not change.any():
            result["reason"] = "All recorded changes are zero; the signed-rank test needs at least one nonzero change."
            return result
        test = stats.wilcoxon(change)
    else:
        result.update(estimate=float(change.mean()), effect="Mean within-patient change")
        result["caveat"] = "The paired t-test assumes approximately normal changes for small groups."
        if np.ptp(change) == 0:
            result["reason"] = "All recorded changes are identical; the paired t-test needs variation between complete pairs."
            return result
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="Precision loss occurred", category=RuntimeWarning)
            test = stats.ttest_1samp(change, popmean=0)
        result["interval"] = _interval(change.mean(), stats.sem(change), stats.t(len(change) - 1))
    result.update(statistic=_number(test.statistic), p=_number(test.pvalue))
    return result


def _paired(rows, fields, method):
    result = []
    followups = {field["pair"]: field for field in fields if field.get("role") == "followup"}
    for baseline in (field for field in fields if field.get("role") == "baseline"):
        followup = followups[baseline["pair"]]
        for group in GROUPS:
            pairs = [(row[baseline["key"]], row[followup["key"]]) for row in rows[group]
                     if row.get(baseline["key"]) is not None and row.get(followup["key"]) is not None]
            first, second = zip(*pairs, strict=True) if pairs else ((), ())
            result.append({"pair": baseline["pair"], "group": group, "unit": baseline.get("unit", ""),
                           "baseline_label": baseline["label"], "followup_label": followup["label"],
                           "baseline": _distribution(first), "followup": _distribution(second),
                           "excluded": len(rows[group]) - len(pairs), **_paired_test(first, second, method)})
    # Failed tests retain their place in the prespecified family, conservatively.
    adjusted = holm_adjust([item["p"] if item["p"] is not None else 1 for item in result])
    for item, p_value in zip(result, adjusted, strict=True):
        item["p_adjusted"] = p_value if item["p"] is not None else None
    return result


def _survival(rows):
    result = {}
    for group, items in rows.items():
        events, censors = Counter(), Counter()
        for row in items:
            has_event = row.get("outcome_event")
            time = row.get("event_days" if has_event == 1 else "followup_days")
            if time is not None and has_event in (0, 1):
                (events if has_event else censors)[time] += 1
        total = sum(events.values()) + sum(censors.values())
        at_risk, survival = total, 1.0
        points = []
        for time in sorted(events.keys() | censors.keys()):
            survival *= 1 - events[time] / at_risk
            points.append({"day": time, "at_risk": at_risk, "events": events[time], "censored": censors[time],
                           "event_free": survival})
            # Events precede censors for ties at the precision of the form.
            at_risk -= events[time] + censors[time]
        result[group] = {"n": total, "excluded": len(items) - total, "events": sum(events.values()),
                         "censored": sum(censors.values()), "points": points}
    return {"method": "Kaplan–Meier event-free probability", "groups": result,
            "caveat": "Censoring is assumed to be unrelated to the subsequent event risk within each group."}


def _compare_literature(incidence, sources):
    records = []
    for source in sources:
        group, events, total = (source.get(key) for key in ("group", "events", "total"))
        if group not in GROUPS or type(events) is not int or type(total) is not int or not 0 <= events <= total or not total:
            continue
        published = _rate(events, total)
        measured = incidence[group]
        if measured["rate"] is None:
            relationship = "No measured rate in the matched group"
        elif not source.get("verified_match"):
            relationship = "Group, outcome or follow-up alignment has yet to be checked"
        else:
            measured_low, measured_high = measured["interval"]
            pub_low, pub_high = published["interval"]
            relationship = ("Measured interval lies higher" if measured_low > pub_high else
                            "Measured interval lies lower" if measured_high < pub_low else
                            "The intervals overlap")
        public_fields = ("id", "pmid", "nct_id", "title", "group", "arm", "population", "outcome", "window",
                         "passage", "digest", "citation", "url", "applicability", "verified_match", "caveats",
                         "by", "reviewed_at")
        records.append({**{key: source[key] for key in public_fields if key in source}, **published,
                        "relationship": relationship})
    caveats = [
        "Differences in patient selection, outcome definitions or follow-up can change the measured rates.",
        "A single-centre cohort may differ from other settings. Overlapping intervals do not establish equivalence.",
    ]
    if not records:
        sentence = "No published rate with an eligible group and denominator is linked to this comparison yet."
    elif all(item["rate"] is None for item in incidence.values()):
        sentence = "A measured incidence rate is unavailable for comparison with the literature."
    elif not any(record.get("verified_match") and incidence[record["group"]]["rate"] is not None for record in records):
        sentence = "Check that the cited groups, outcomes and observation windows align before interpreting differences."
    else:
        relationships = Counter(record["relationship"] for record in records if record.get("verified_match"))
        if relationships["Measured interval lies higher"] or relationships["Measured interval lies lower"]:
            sentence = "At least one matched published interval falls entirely above or below the measured interval."
        else:
            sentence = "The measured and published intervals overlap for the available matched comparisons."
    return {"records": records, "sentence": sentence, "caveats": caveats}


def analyse(locked, dataset, *, literature=()):
    """Compute and return aggregate statistics without retaining participant rows."""
    schema = dataset["schema"]
    if schema.get("protocol_fingerprint") != locked["fingerprint"]:
        raise ValueError("This dataset uses a different locked chart-review protocol.")
    kind = dataset["data_kind"]
    if kind not in DATA_LABELS:
        raise ValueError("Choose observed chart-review or synthetic demonstration data.")
    rows, fields = dataset["rows"], schema["fields"]
    grouped = _by_group(rows)
    plan = schema.get("analysis_plan") or {}
    cohort = plan.get("sampling", "cohort") != "outcome_selected"
    incidence = {group: _rate(sum(row.get("outcome_event") == 1 for row in records),
                              sum(row.get("outcome_event") is not None for row in records))
                 for group, records in grouped.items()}
    incidence_notice = ""
    if not cohort:
        incidence_notice = "Incidence, risk ratios and survival are unavailable with outcome-selected sampling."
        for item in incidence.values():
            item.update(rate=None, interval=None, method=None, reason=incidence_notice)
    table, missingness = _table_and_missing(grouped, fields)
    confounders = [field for field in fields if field.get("role") == "confounder"]
    comparison = _comparison(incidence, plan.get("comparison_test", "auto"), cohort)
    comparison["adjusted"] = _adjusted(rows, confounders, plan)
    source = {"dataset_id": dataset["id"], "dataset_fingerprint": dataset["seal"],
              "design_fingerprint": locked["fingerprint"], "protocol_version": locked["version"], "data_kind": kind}
    return {
        "source": source, "data_kind": kind, "data_label": DATA_LABELS[kind], "design_fingerprint": locked["fingerprint"],
        "group_labels": {**GROUP_LABELS, **schema.get("group_labels", {})}, "by": "EvoLab · local calculations",
        "outcome": locked["protocol"]["outcome"], "outcome_window": locked["protocol"]["outcome_window"],
        "missing_data_plan": locked["protocol"]["missing_data"],
        "flow": _flow(dataset, grouped, incidence), "table1": table, "missingness": missingness,
        "incidence": incidence, "incidence_notice": incidence_notice, "comparison": comparison,
        "paired": _paired(grouped, fields, plan.get("paired_test", "paired_t")),
        "survival": _survival(grouped) if cohort and schema.get("time_to_event") else None,
        "literature": _compare_literature(incidence, literature),
        "caveats": [
            "The analyses assume a single independent record per patient. Incidence describes the imported cohort.",
            "Missing values are reported by group. Tests and models use available outcomes or complete pairs or cases as applicable.",
            "If follow-up differs across records, use the prespecified time-to-event analysis to account for censoring.",
            "Retrospective associations can reflect confounding, selection bias or differences in documentation.",
        ],
    }
