"""Independent sensitivity calculations for a saved analysis. Return aggregate results only."""
import math
import warnings

import numpy as np
from scipy import stats
from statsmodels.regression.linear_model import OLS

from . import lab_analysis

LABEL = "Sensitivity analysis · not prespecified"
HC3 = "robust_covariance"
CLASSICAL = "ordinary_covariance"
CHANGE = "paired_change"
EXACT = "exact_table"
SCORE = "score_table"
CONDITIONAL = "independent_exact"
LOGISTIC = "robust_logistic_covariance"
METHODS = (HC3, CLASSICAL, CHANGE, EXACT, SCORE, CONDITIONAL, LOGISTIC)


def flag(code, status, summary, p=None):
    return {"code": code, "status": status, "summary": summary, "p": p}


def _finite(value):
    return value is not None and math.isfinite(value)


def _matches_primary(design, outcome):
    """Legacy runs may contain a different primary estimand for the same layout."""
    plan = design["analysis_plan"][0]
    method = plan.get("method_id", lab_analysis.LEGACY_METHODS.get(plan.get("test")))
    test = lab_analysis._main_test(outcome) or {}
    if (test.get("role") != "primary" or outcome.get("outcome") != design["primary_outcome"]
            or not lab_analysis.animal_level_supported(design)
            or lab_analysis.METHOD_LAYOUT.get(method) != design["layout"]):
        return False
    name, label = test.get("test"), test.get("label")
    if method == "linear_mixed_model":
        return (name == "Linear mixed model with an animal random intercept"
                and label == "Group differences in first-to-final change" and test.get("longitudinal") is True)
    if outcome.get("assessment_time") != plan.get("assessment_time"):
        return False
    if method == "factorial_anova":
        return name == "Two-way ANOVA" and test.get("contrast") == design.get("factorial_contrast", "interaction")
    if method in ("welch_anova_games_howell", "anova_tukey"):
        expected = "Welch one-way ANOVA" if method == "welch_anova_games_howell" else "Ordinary one-way ANOVA"
        return name == expected and label == "Overall group comparison"
    expected = {"welch_t": "Welch t-test", "blocked_linear_model": "Linear model with treatment and replication block"}
    groups = [arm["name"] for arm in design["arms"]]
    return (len(groups) == 2 and name == expected.get(method)
            and (test.get("control"), test.get("group")) == tuple(groups))


def _fit_lab(design, outcome):
    """Use the saved post-exclusion, technical-replicate-reduced analysis scale."""
    if not _matches_primary(design, outcome):
        raise ValueError("The saved primary method or contrast has no compatible independent implementation.")
    groups = [arm["name"] for arm in design["arms"]]
    layout = design["layout"]
    points = outcome["plot_points"]
    if layout == "repeated":
        first, last = design["time_points"][0], design["time_points"][-1]
        animals = {}
        for pt in points:
            if pt["time_point"] in (first, last):
                animals.setdefault((pt["group"], pt["animal_id"]), {})[pt["time_point"]] = pt["analysis_value"]
        entries = [(group, pair[last] - pair[first], None) for (group, _), pair in animals.items()
                   if first in pair and last in pair]
    else:
        entries = [(pt["group"], pt["analysis_value"], pt.get("block")) for pt in points
                   if pt["time_point"] == outcome["assessment_time"]]
    labels = np.asarray([row[0] for row in entries])
    y = np.asarray([row[1] for row in entries], dtype=float)
    if any(sum(labels == group) < 2 for group in groups) or not np.isfinite(y).all():
        raise ValueError("The sensitivity needs independent observations in every locked arm.")
    x = np.column_stack([labels == group for group in groups]).astype(float)
    g = len(groups)
    if layout == "factorial_2x2":
        w = {"interaction": [1., -1., -1., 1.], "main_a": [-.5, .5, -.5, .5],
             "main_b": [-.5, -.5, .5, .5]}[design.get("factorial_contrast", "interaction")]
        contrast = np.array([[w[a["factor_a"] + 2*a["factor_b"]] for a in design["arms"]]])
    else:
        contrast = np.eye(g)[1:] - np.eye(g)[0]
    plan = design["analysis_plan"][0]
    if plan.get("method_id", lab_analysis.LEGACY_METHODS.get(plan.get("test"))) == "blocked_linear_model":
        blocks = [row[2] for row in entries]
        if any(not isinstance(block, str) or not block.strip() for block in blocks):
            raise ValueError("The block-adjusted sensitivity needs every replication block label.")
        levels = sorted(set(blocks))
        if len(levels) < 2 or len(levels) > 128 or len(blocks) * len(levels) > 1_000_000:
            raise ValueError("The block-adjusted sensitivity cannot fit this block structure.")
        indicators = np.column_stack([np.asarray(blocks) == block for block in levels[1:]])
        x = np.column_stack((x, indicators))
        contrast = np.pad(contrast, ((0, 0), (0, indicators.shape[1])))
    if x.shape[0] <= x.shape[1] or np.linalg.matrix_rank(x) != x.shape[1]:
        raise ValueError("The sensitivity design matrix is singular.")
    fit = OLS(y, x).fit()
    return fit, contrast, [fit.resid[labels == grp] for grp in groups]


def lab_methods(design):
    if design["layout"] == "repeated":
        return [CHANGE]
    return [HC3, CLASSICAL]


def lab_checks(design, outcome):
    if not outcome.get("plot_points") or outcome.get("issues"):
        return [flag("model_fit", "unavailable", "The saved primary endpoint did not supply an analysable design.")]
    if not _matches_primary(design, outcome):
        return [flag("model_fit", "unavailable", "The saved primary method or contrast has no compatible independent implementation.")]
    try:
        fit, _, groups = _fit_lab(design, outcome)
    except (ValueError, np.linalg.LinAlgError):
        return [flag("model_fit", "unavailable", "The locked structure has insufficient coverage for these model diagnostics.")]
    residual = fit.resid
    scope = " Endpoint-change residuals use animals with both locked visits." if design["layout"] == "repeated" else ""
    rows = []
    if design["layout"] == "repeated":
        units = {pt["animal_id"] for pt in outcome["plot_points"]}
        if len(residual) < len(units):
            rows.append(flag("paired_coverage", "flagged",
                "Some animals lack a locked endpoint visit. The change-score sensitivity uses a selected complete-pair subset."))
    with warnings.catch_warnings(), np.errstate(all="ignore"):
        warnings.simplefilter("ignore", RuntimeWarning)
        # Shapiro–Wilk's p-value is calibrated for samples up to 5000.
        p = float(stats.shapiro(residual).pvalue) if 3 <= len(residual) <= 5000 and np.ptp(residual) > 0 else None
        if _finite(p):
            rows.append(flag("residual_normality", "flagged" if p < .05 else "clear",
                ("Residuals depart from the normal reference distribution." if p < .05 else
                 "The residual-normality check did not detect a departure.") + scope, p))
        else:
            rows.append(flag("residual_normality", "unavailable", "Residual-normality inference is unavailable for this sample."))
        p = float(stats.levene(*groups, center="median").pvalue)
        if _finite(p):
            rows.append(flag("heteroscedasticity", "flagged" if p < .05 else "clear",
                "Group variances differ in the median-centred Levene check." if p < .05 else
                "The median-centred Levene check found no clear variance imbalance.", p))
        else:
            rows.append(flag("heteroscedasticity", "unavailable", "Within-group variation could not be compared."))
        influence = fit.get_influence()
        cook = np.asarray(influence.cooks_distance[0])
        student = np.asarray(influence.resid_studentized_internal)
        valid = np.isfinite(cook) & np.isfinite(student)
        if valid.all():
            # Require both a large residual and appreciable influence. A 4/n
            # Cook's rule alone routinely flags observations in well-fitting data.
            influential = bool(np.any((np.abs(student) > 3) & (cook > 4 / len(residual))))
            rows.append(flag("influential_observation", "flagged" if influential else "clear",
                "The influence screen found a large studentized residual with elevated Cook’s distance." if influential else
                "The joint residual and influence screen found no flagged observations."))
        else:
            rows.append(flag("influential_observation", "unavailable", "Leverage or residual scale prevented influence assessment."))
    return rows


def lab_sensitivity(design, outcome, method):
    fit, contrast, _ = _fit_lab(design, outcome)
    if method not in lab_methods(design):
        raise ValueError("Choose a method compatible with the saved primary contrast.")
    robust = method != CLASSICAL
    fitted = fit.get_robustcov_results(cov_type="HC3", use_t=True) if robust else fit
    message = {CHANGE:"A complete-pair change-score model compares first-to-final within-animal change across the locked arms with robust uncertainty.",
               HC3:"An independent cell-means model uses leverage-adjusted heteroscedasticity-robust uncertainty.",
               CLASSICAL:"An independent least-squares model uses common residual variance and the locked contrast."}[method]
    if len(contrast) == 1:
        test = fitted.t_test(contrast)
        effect = float(np.asarray(test.effect).item())
    else:
        test = fitted.f_test(contrast)
        effect = None  # Omnibus hypotheses have no single signed contrast.
    p = float(np.asarray(test.pvalue).item())
    if not _finite(p) or effect is not None and not _finite(effect):
        raise ValueError("The alternative fit has insufficient variation.")
    return effect, p, message


def clinical_checks(result):
    model = result["comparison"]["adjusted"]
    checks = {row["check"]: row["passed"] for row in model["checks"]}
    sep = checks.get("No complete or quasi-complete separation")
    structural = checks.get("Events and non-events in both groups") is False
    if sep is False or structural:
        separation = flag("separation", "flagged",
            "The browser reported separation or inadequate event overlap. The adjusted exposure estimate is unreliable.")
    elif sep is True:
        separation = flag("separation", "clear", "The saved browser check found no complete or quasi-complete separation.")
    else:
        separation = flag("separation", "unavailable", "The package has no released separation assessment for an adjusted model.")
    rows = [separation]
    survival = result.get("survival")
    if survival:
        rows.append(_hazard_check(survival, result["min_cell"]))
    return rows


def _hazard_check(survival, min_cell=5):
    # KM itself does not assume proportional hazards. On released grouped
    # intervals screen a constant discrete hazard ratio; censoring and ties
    # prevent an individual-time Schoenfeld-residual test from this package.
    curves = survival["groups"]
    unavailable = flag("hazard_stability", "unavailable",
        "A hazard-proportionality screen needs enough fully released overlapping follow-up intervals. Kaplan–Meier itself does not require proportional hazards.")
    if any(curve.get("protected") for curve in curves.values()):
        return unavailable
    arms = [{point["day"]: point for point in curves[group]["points"]} for group in ("exposed", "comparison")]
    ratios, precision = [], []
    for day in sorted(arms[0].keys() & arms[1].keys()):
        pairs = [(arm[day]["events"], arm[day]["at_risk"]) for arm in arms]
        if any(type(d) is not int or type(n) is not int for d, n in pairs):
            return unavailable
        if any(d < min_cell or n - d < min_cell for d, n in pairs):
            continue
        (a, n), (b, m) = pairs
        ratios.append(math.log((a/n)/(b/m)))
        precision.append(1/(1/a - 1/n + 1/b - 1/m))
    if len(ratios) < 2:
        return unavailable
    center = np.average(ratios, weights=precision)
    q = np.dot(precision, np.square(ratios - center))
    p = float(stats.chi2.sf(q, len(ratios)-1))
    return flag("hazard_stability", "flagged" if p < .05 else "clear",
        ("The released intervals suggest changing relative hazards." if p < .05 else
         "Released intervals showed no clear change in relative hazards.") +
        " This grouped screen cannot verify continuous-time proportional hazards.", p)


def clinical_methods(result):
    comp = result["comparison"]
    if comp["test"].get("protected") or not _finite(comp["test"].get("p")):
        return []
    table = comp["table"]
    if any(type(n) is not int for row in table for n in row):
        return []
    if comp["test"]["method"] == "Fisher’s exact test":
        expected = stats.contingency.expected_freq(table)
        # A sparse locked Fisher table cannot justify a Pearson approximation.
        return [SCORE] if np.min(expected) >= 5 and min(map(min, table)) >= 5 else [CONDITIONAL]
    return [EXACT]


def clinical_sensitivity(result, method, measure=None):
    comp = result["comparison"]
    if method not in clinical_methods(result):
        raise ValueError("This sensitivity is unavailable for the released comparison.")
    (a, b), (c, d) = comp["table"]
    use_rr = (comp["risk_ratio"] is not None) if measure is None else measure == "risk_ratio"
    if method == EXACT:
        p = stats.fisher_exact(comp["table"], alternative="two-sided").pvalue
        message = "A two-sided conditional exact test checks the saved marginal binary comparison."
    elif method == CONDITIONAL:
        # Enumerate the conditional null distribution at the fixed margins,
        # summing tables no more probable than the observed one.
        total, events, exposed = a+b+c+d, a+c, a+b
        support = np.arange(max(0, exposed - (total-events)), min(events, exposed)+1)
        probabilities = stats.hypergeom.logpmf(support, total, events, exposed)
        observed = stats.hypergeom.logpmf(a, total, events, exposed)
        p = min(1., float(np.exp(probabilities[probabilities <= observed + 1e-10]).sum()))
        message = "Independent enumeration checks the two-sided conditional probability for the released margins."
    else:
        p = stats.chi2_contingency(comp["table"], correction=False).pvalue
        message = "A Pearson score test checks the saved marginal binary comparison with adequate expected frequencies."
    numerator, denominator = (a*(c+d), c*(a+b)) if use_rr else (a*d, b*c)
    effect = numerator / denominator if denominator else None
    return effect, float(p), message
