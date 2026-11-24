"""Animal-level analyses selected by an immutable study design."""

from collections import defaultdict
from itertools import combinations
import math
import warnings

import numpy as np
from scipy import optimize, special, stats

from . import delong, reviewer, study_types
from .experiment_design import FIGURE_SUMMARIES
from .storage import VIRTUAL_MOUSE_STAMP

DATA_LABELS = {
    "real": "Measured animal data",
    "synthetic": "SYNTHETIC – demonstration data",
    "simulated": VIRTUAL_MOUSE_STAMP,
}
LEGACY_METHODS = {
    "Welch two-sample t-test": "welch_t",
    "Welch one-way ANOVA with Games–Howell pairwise comparisons": "welch_anova_games_howell",
    "Ordinary one-way ANOVA with Tukey pairwise comparisons": "anova_tukey",
    "Two-way ANOVA with the interaction tested first": "factorial_anova",
    "Two-way ANOVA with a prespecified marginal main-effect contrast for factor A": "factorial_anova",
    "Two-way ANOVA with a prespecified marginal main-effect contrast for factor B": "factorial_anova",
    "Linear mixed model with categorical visit, a group-by-visit interaction and an experimental-unit random intercept":
        "linear_mixed_model",
    "Linear model with treatment and prespecified replication block": "blocked_linear_model",
}
METHOD_LAYOUT = {
    "welch_t": "two_group", "blocked_linear_model": "two_group",
    "welch_anova_games_howell": "one_way", "anova_tukey": "one_way",
    "factorial_anova": "factorial_2x2", "linear_mixed_model": "repeated",
}
CONFIDENCE = .95
ANIMAL_UNITS = {"animal", "animals", "individual animal", "individual animals", "single animal", "one animal",
                "mouse", "mice", "individual mouse", "individual mice", "single mouse", "one mouse",
                "rat", "rats", "individual rat", "individual rats", "single rat", "one rat"}


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def animal_level_supported(design):
    """Check that the locked unit matches the animal-level independence assumption."""
    unit = design.get("experimental_unit")
    return isinstance(unit, str) and " ".join(unit.casefold().split()) in ANIMAL_UNITS


def _plan(design, allowed):
    outcome_order = [design["primary_outcome"], *design.get("secondary_outcomes", [])]
    values = design.get("analysis_plan", [])
    if [p.get("outcome") for p in values] != outcome_order or len(outcome_order) != len(set(outcome_order)):
        raise ValueError("The locked analysis plan does not match the planned outcomes.")
    visits = design.get("time_points", [])
    for index, row in enumerate(values):
        method = row.get("method_id", LEGACY_METHODS.get(row.get("test")))
        if method not in allowed or METHOD_LAYOUT.get(method) != design["layout"]:
            raise ValueError(f"The locked method is unavailable for {row['outcome']} and this design.")
        if row.get("role") != ("secondary" if index else "primary") or row.get("alpha") != design["alpha"]:
            raise ValueError("The locked analysis plan's primary outcome or threshold changed.")
        if row.get("summary_statistic", "mean_sd") not in FIGURE_SUMMARIES:
            raise ValueError(f"The locked figure summary is unavailable for {row['outcome']}.")
        if method == "linear_mixed_model" and len(visits) < 2:
            raise ValueError("Lock at least two assessment visits before analysing repeated measurements.")
        if method != "linear_mixed_model" and (not visits or row.get("assessment_time") not in visits):
            raise ValueError("Lock an explicit assessment visit before running the analysis.")
        longitudinal = row.get("longitudinal")
        if longitudinal and (longitudinal.get("method_id") != "linear_mixed_model"
                             or "linear_mixed_model" not in allowed or len(visits) < 2
                             or design.get("assays", {}).get(row["outcome"], "continuous") != "continuous"):
            raise ValueError("The locked secondary trajectory does not match the planned visits or measurement.")
        yield row, method


def _points(rows, assay, control):
    """Build one value per animal and visit. Explicit technical replicates are averaged first."""
    cells = defaultdict(list)
    excluded, problems = [], []
    for row in rows:
        if row.get("exclude_reason"):
            excluded.append({key: row.get(key, "") for key in
                             ("animal_id", "group", "time_point", "replicate", "exclude_reason")})
        else:
            cells[row["animal_id"], row["time_point"]].append(row)
    points = []
    for (animal, visit), members in sorted(cells.items()):
        row = members[0]
        if len(members) > 1:
            reps = [x.get("replicate") for x in members]
            if (assay == "continuous" or not all(reps) or len(set(reps)) != len(reps)
                    or any(len({x.get(key) for x in members}) > 1 for key in
                           ("group", "sex", "cage", "block", "unit", "reference_name"))):
                problems.append(f"{animal} at {visit} has ambiguous repeated rows. Count the animal only once after resolving them.")
                continue
        point = {k: row.get(k, "") for k in ("animal_id", "group", "time_point", "sex", "cage", "block", "unit")}
        if assay in ("qpcr", "western"):
            if not all(_finite(r.get(k)) for r in members for k in ("target", "reference")):
                problems.append(f"{animal} at {visit} is missing a usable target or reference measurement. Check both values.")
                continue
            target, reference = (float(np.mean([r[k] for r in members])) for k in ("target", "reference"))
            if assay == "western" and (target <= 0 or reference <= 0):
                problems.append(f"{animal} at {visit} needs positive band intensities for the locked log-ratio analysis.")
                continue
            value = (target - reference) if assay == "qpcr" else math.log(target) - math.log(reference)
            point.update(reference=reference, target=target, reference_name=row.get("reference_name", ""),
                         analysis_value=value, technical_replicates=len(members))
        elif _finite(row.get("value")):
            point["analysis_value"] = point["value"] = float(row["value"])
        else:
            problems.append(f"{animal} at {visit} has no finite measurement. Check the uploaded value.")
            continue
        points.append(point)

    if assay in ("qpcr", "western"):
        for visit in {p["time_point"] for p in points}:
            at_visit = [p for p in points if p["time_point"] == visit]
            reference_names = {p["reference_name"] for p in at_visit if p["reference_name"]}
            if len(reference_names) > 1:
                problems.append(f"{visit} uses several reference markers for one outcome. Use the locked reference marker.")
            reference_values = [p["analysis_value"] for p in at_visit if p["group"] == control]
            if not reference_values:
                for point in at_visit:
                    point["value"] = None
                continue
            if assay == "qpcr":
                for point in at_visit:
                    point["value"] = _exponential(-(point["analysis_value"] - np.mean(reference_values)) * math.log(2))
            else:
                # Normalize for display using the arithmetic mean of individual control ratios.
                denominator = special.logsumexp(reference_values) - math.log(len(reference_values))
                for point in at_visit:
                    point["value"] = _exponential(point["analysis_value"] - denominator)
    return points, excluded, problems


def _exponential(value):
    try:
        return math.exp(value)
    except OverflowError:
        return None


def _summaries(points, groups, visits, field):
    result = []
    for visit in visits:
        for group in groups:
            values = [p[field] for p in points if p["group"] == group and p["time_point"] == visit and p[field] is not None]
            quartiles = list(map(float, np.percentile(values, [25, 50, 75]))) if values else [None] * 3
            result.append({"group": group, "time_point": visit, "n": len(values),
                           "mean": float(np.mean(values)) if values else None,
                           "sd": float(np.std(values, ddof=1)) if len(values) > 1 else None,
                           "q1": quartiles[0], "median": quartiles[1], "q3": quartiles[2]})
    return result


def _groups(points, groups):
    return [np.asarray([p["analysis_value"] for p in points if p["group"] == group]) for group in groups]


def _test(label, method, statistic=None, p=None, *, effect=None, interval=None, role="secondary", **details):
    return {"label": label, "test": method, "role": role,
            "statistic": float(statistic) if _finite(statistic) else None,
            "p": float(p) if _finite(p) else None, "p_adjusted": None,
            "effect": float(effect) if _finite(effect) else None, "interval": interval, "confidence_level": 95, **details}


def _interval(estimate, se, distribution):
    if not _finite(se) or se <= 0:
        return None
    width = float(distribution.isf((1 - CONFIDENCE) / 2)) * se
    return [float(estimate - width), float(estimate + width)]


def _minimum_animals(counts):
    fewest = min(counts)
    if fewest == 0:
        return "A planned group has no usable animals at this visit. Include at least 2 per group."
    if all(count == 1 for count in counts):
        return "Only 1 animal per group. At least 2 needed."
    return "A planned group has only 1 usable animal at this visit. Include at least 2 per group."


def _welch(a, b, label, role, **details):
    counts = [len(a), len(b)]
    if min(counts) < 2:
        return _test(label, "Welch t-test", role=role, unavailable_reason=_minimum_animals(counts), **details)
    effect = a.mean() - b.mean()
    va, vb = a.var(ddof=1) / len(a), b.var(ddof=1) / len(b)
    if va + vb <= 0:
        return _test(label, "Welch t-test", effect=effect, role=role,
                     unavailable_reason="Neither group has variation. Check the measurements for repeats or rounding.", **details)
    df = (va + vb)**2 / (va**2 / (len(a) - 1) + vb**2 / (len(b) - 1))
    se = math.sqrt(va + vb)
    t = effect / se
    return _test(label, "Welch t-test", t, 2 * stats.t.sf(abs(t), df), effect=effect,
                 interval=_interval(effect, se, stats.t(df)), role=role, df=float(df), **details)


def _bootstrap(samples, statistic):
    """Stratified percentile interval, resampling animals independently within groups."""
    if min(map(len, samples)) < 2:
        return None
    rng = np.random.default_rng(1)
    estimates = np.concatenate([
        statistic([rng.choice(sample, size=(min(64, 999 - offset), len(sample))) for sample in samples])
        for offset in range(0, 999, 64)
    ])
    supported = estimates[np.isfinite(estimates)]
    return list(map(float, np.quantile(supported, [.025, .975]))) if len(supported) >= 900 else None


def _hedges(a, b):
    if min(len(a), len(b)) < 2:
        return None
    df = len(a) + len(b) - 2
    j = math.exp(special.gammaln(df / 2) - .5 * math.log(df / 2) - special.gammaln((df - 1) / 2))

    def standardized(groups):
        first, second = groups
        sd = np.sqrt(((len(a) - 1) * first.var(axis=-1, ddof=1)
                      + (len(b) - 1) * second.var(axis=-1, ddof=1)) / df)
        with np.errstate(divide="ignore", invalid="ignore"):
            return j * (first.mean(axis=-1) - second.mean(axis=-1)) / sd

    point = standardized([a, b])
    if not _finite(point):
        return None
    return {"name": "Hedges’ g", "value": float(point), "interval": _bootstrap([a, b], standardized),
            "method": "Pooled-SD standardization with small-sample correction and a stratified animal bootstrap interval. "
                      "With few mice or unequal standard deviations, give more weight to the raw difference and Welch interval."}


def _two_groups(samples, groups, role):
    a, b = samples[1], samples[0]
    label = f"{groups[1]} versus {groups[0]}"
    comparison = {"group": groups[1], "control": groups[0]}
    primary = _welch(a, b, label, role, effect_size=_hedges(a, b), **comparison)
    if not len(a) or not len(b):
        return [primary]
    # Small samples with ties use exact enumeration when feasible and a fixed permutation sample otherwise.
    pooled = np.concatenate([a, b])
    fewest = min(len(a), len(b))
    ties = len(np.unique(pooled)) != len(pooled)
    if ties and fewest < 2:
        reason = "Tied measurements need at least 2 animals per group for the permutation check. Include another usable animal."
        return [primary, _test(label, "Mann–Whitney U", role="sensitivity", unavailable_reason=reason, **comparison)]
    method = (stats.PermutationMethod(n_resamples=9999, batch=64, rng=np.random.default_rng(11))
              if ties and fewest <= 8 else "auto")
    rank = stats.mannwhitneyu(a, b, alternative="two-sided", method=method)

    def rank_effect(samples):
        rank_sum = stats.rankdata(np.concatenate(samples, axis=-1), axis=-1)[..., :len(a)].sum(axis=-1)
        return 2 * (rank_sum - len(a) * (len(a) + 1) / 2) / (len(a) * len(b)) - 1

    size = {"name": "Rank-biserial correlation", "value": float(2 * rank.statistic / (len(a) * len(b)) - 1),
            "interval": _bootstrap([a, b], rank_effect),
            "method": "Animal bootstrap interval for the difference in pairwise ordering probabilities."}
    return [primary, _test(label, "Mann–Whitney U", rank.statistic, rank.pvalue,
                           role="sensitivity", effect_size=size, **comparison)]


def _one_way(samples, groups, role, equal_var):
    method = "Ordinary one-way ANOVA" if equal_var else "Welch one-way ANOVA"
    counts = list(map(len, samples))
    if min(counts) < 2:
        return [_test("Overall group comparison", method, role=role, unavailable_reason=_minimum_animals(counts))]
    variances = [sample.var(ddof=1) for sample in samples]
    if not any(variances) or (not equal_var and not all(variances)):
        reason = ("None of the groups has variation. Check the measurements for repeats or rounding." if not any(variances)
                  else "Welch ANOVA needs variation in every group. Check the measurements for repeats or rounding.")
        return [_test("Overall group comparison", method, role=role, unavailable_reason=reason)]
    test = stats.f_oneway(*samples, equal_var=equal_var)

    def eta2(arrays):
        all_values = np.concatenate(arrays, axis=-1)
        center = all_values.mean(axis=-1)
        total = np.sum((all_values - np.expand_dims(center, -1))**2, axis=-1)
        between = sum(arr.shape[-1] * (arr.mean(axis=-1) - center)**2 for arr in arrays)
        with np.errstate(divide="ignore", invalid="ignore"):
            return between / total

    size = {"name": "Descriptive η²", "value": float(eta2(samples)), "interval": _bootstrap(samples, eta2),
            "method": "Between-group share of observed variance with a stratified animal bootstrap interval."}
    main = _test("Overall group comparison", method, test.statistic, test.pvalue, role=role, effect_size=size)
    pair = stats.tukey_hsd(*samples, equal_var=equal_var)
    ci = pair.confidence_interval(CONFIDENCE)
    pairwise = []
    for j, i in combinations(range(len(groups)), 2):
        comparison = {"group": groups[i], "control": groups[j]}
        p_adj = float(pair.pvalue[i, j])
        pair_method = "Tukey HSD/Tukey–Kramer" if equal_var else "Games–Howell"
        pairwise.append(_test(f"{groups[i]} versus {groups[j]}", pair_method, pair.statistic[i, j],
                              effect=pair.statistic[i, j], interval=[float(ci.low[i, j]), float(ci.high[i, j])],
                              **comparison))
        pairwise[-1].update(p_adjusted=p_adj, adjustment=pair_method, interval_adjustment="simultaneous")
    planned = []
    for index, name in enumerate(groups[1:], 1):
        label = f"Planned contrast · {name} versus {groups[0]}"
        if equal_var:
            df = sum(len(sample) - 1 for sample in samples)
            variance = sum((len(sample) - 1) * var for sample, var in zip(samples, variances, strict=True)) / df
            se = math.sqrt(variance * (1 / len(samples[0]) + 1 / len(samples[index])))
            effect = samples[index].mean() - samples[0].mean()
            t = effect / se
            planned.append(_test(label, "Pooled one-way model contrast", t, 2 * stats.t.sf(abs(t), df), effect=effect,
                                 interval=_interval(effect, se, stats.t(df)), group=name, control=groups[0]))
        else:
            planned.append(_welch(samples[index], samples[0], label, "secondary", group=name, control=groups[0]))
    _holm(planned, "Holm across prespecified control contrasts")
    return [main, *planned, *pairwise]


def _holm(tests, label):
    for test, adjusted in zip(tests, delong.holm_adjust([t["p"] for t in tests]), strict=True):
        test.update(p_adjusted=adjusted, adjustment=label, interval_adjustment="unadjusted")


def _eta(f, df, n):
    """Invert the noncentral F and express its noncentrality on the partial eta-squared scale."""
    def bound(proportion):
        def difference(noncentrality):
            return stats.ncf.cdf(f, 1, df, noncentrality) - proportion
        if difference(0) <= 0:
            return 0.
        high = max(f, 1)
        while difference(high) > 0:
            high *= 2
        value = optimize.brentq(difference, 0, high)
        return value / (value + n)
    interval = [bound(.975), bound(.025)]
    return {"name": "Partial η²", "value": f / (f + df), "interval": interval,
            "method": "Noncentral F interval for the between-animal design."}


def _factorial(samples, arms, role, choice):
    method = "Two-way ANOVA"
    at_cell = {(a["factor_a"], a["factor_b"]): i for i, a in enumerate(arms)}
    order = [at_cell[0, 0], at_cell[1, 0], at_cell[0, 1], at_cell[1, 1]]
    a_arm, b_arm = arms[order[1]], arms[order[2]]
    factor_a = a_arm.get("intervention") or a_arm["name"]
    factor_b = b_arm.get("coexposure") or b_arm.get("intervention") or b_arm["name"]
    label = f"{factor_a} × {factor_b} interaction"
    planned = {
        "interaction": (label, [1, -1, -1, 1]),
        "main_a": (f"Average effect of {factor_a}", [-.5, .5, -.5, .5]),
        "main_b": (f"Average effect of {factor_b}", [-.5, -.5, .5, .5]),
    }
    contrasts = [(title, weights, role if key == choice else "secondary_outcome", key)
                 for key, (title, weights) in planned.items() if key in ("interaction", choice)]
    def unavailable(reason):
        return [_test(title, method, role=test_role, contrast=key, prespecified=key == choice, unavailable_reason=reason)
                for title, _, test_role, key in contrasts]

    counts = list(map(len, samples))
    if min(counts) < 2:
        return unavailable(_minimum_animals(counts))
    samples = [samples[i] for i in order]
    n = np.asarray([len(s) for s in samples])
    df = int(n.sum() - 4)
    means = np.asarray([s.mean() for s in samples])
    mse = sum(float((len(s) - 1) * s.var(ddof=1)) for s in samples) / df
    if mse <= 0:
        return unavailable("None of the groups has variation. Check the measurements for repeats or rounding.")

    def contrast(title, weights, test_role, **details):
        estimate = float(np.dot(weights, means))
        se = float(np.sqrt(mse * np.dot(np.square(weights), 1 / n)))
        t = estimate / se
        f = t**2
        return _test(title, method, f, stats.f.sf(f, 1, df), effect=estimate,
                     interval=_interval(estimate, se, stats.t(df)), role=test_role,
                     effect_size=_eta(f, df, int(n.sum())), df=df, **details)

    checks = [contrast(title, weights, test_role, contrast=key, prespecified=key == choice)
              for title, weights, test_role, key in contrasts]
    checks[0]["interaction_context"] = {
        "factor_a": factor_a, "factor_b": factor_b, "without": float(means[1] - means[0]),
        "with": float(means[3] - means[2]),
    }
    # These comparisons use the same fitted factorial residual variance. For an interaction-first
    # design they are released only after the interaction test passes its planned threshold.
    slopes = [
        (f"Effect of {factor_a} without {factor_b}", [-1, 1, 0, 0], 1, 0),
        (f"Effect of {factor_a} with {factor_b}", [0, 0, -1, 1], 3, 2),
        (f"Effect of {factor_b} without {factor_a}", [-1, 0, 1, 0], 2, 0),
        (f"Effect of {factor_b} with {factor_a}", [0, -1, 0, 1], 3, 1),
    ]
    simple = [contrast(title, weights, "secondary", group=arms[order[treat]]["name"],
                       control=arms[order[control]]["name"], contingent=choice == "interaction")
              for title, weights, treat, control in slopes]
    _holm(simple, "Holm across simple factorial effects")
    return [*checks, *simple]


def _blocked(points, groups, role):
    label = f"Block-adjusted {groups[1]} versus {groups[0]}"
    method = "Linear model with treatment and replication block"
    details = {"group": groups[1], "control": groups[0]}

    def unavailable(reason, effect=None):
        return [_test(label, method, role=role, effect=effect, unavailable_reason=reason, **details)]

    blocks = sorted({p["block"] for p in points})
    if "" in blocks:
        return unavailable("Some animals have no block label. Enter the replication block for each animal.")
    if len(blocks) < 2:
        return unavailable("Fewer than 2 replication blocks have usable data. Include animals from at least 2 blocks.")
    response = np.asarray([p["analysis_value"] for p in points])
    predictors = np.asarray([[1, int(p["group"] == groups[1]),
                              *(int(p["block"] == block) for block in blocks[1:])] for p in points])
    fit, _, rank, _ = np.linalg.lstsq(predictors, response, rcond=None)
    df = len(response) - rank
    if rank < predictors.shape[1]:
        return unavailable("Group and block effects cannot be separated. Check the assignments and include both groups.")
    if df <= 0:
        return unavailable("Too few animals for the group and block model. Include more usable records within blocks.")
    residual = response - predictors @ fit
    variance = float(np.dot(residual, residual) / df)
    se = math.sqrt(variance * np.linalg.inv(predictors.T @ predictors)[1, 1])
    if not se or np.max(np.abs(residual)) <= 10 * np.finfo(float).eps * np.max(np.abs(response)):
        return unavailable("No variation remains after accounting for the blocks. Check measurements for repeats or rounding.", fit[1])
    t = fit[1] / se
    return [_test(label, method, t, 2 * stats.t.sf(abs(t), df), effect=fit[1],
                  interval=_interval(fit[1], se, stats.t(df)), role=role, df=int(df), **details)]


def _mixed(points, groups, visits, role, *, trajectory):
    from statsmodels.regression.mixed_linear_model import MixedLM

    method = "Linear mixed model with an animal random intercept"
    label = "Group-by-visit interaction" if trajectory else "Group differences in first-to-final change"

    def unavailable(reason):
        return [_test(label, method, role=role, longitudinal=True, unavailable_reason=reason)], reason

    cells = [(group, visit) for group in groups for visit in visits]
    cell_index = {cell: index for index, cell in enumerate(cells)}
    ia = defaultdict(set)
    count = defaultdict(int)
    for point in points:
        ia[point["animal_id"]].add(point["time_point"])
        count[point["group"], point["time_point"]] += 1
    if len(visits) < 2:
        return unavailable("Fewer than 2 visits were planned. Review the visits in the locked design.")
    if any(count[cell] < 2 for cell in cells):
        return unavailable("A planned group and visit has fewer than 2 usable animals. Include at least 2 in every group at each visit.")
    if sum(len(v) > 1 for v in ia.values()) < 2:
        return unavailable("Fewer than 2 animals have repeated measurements. Match their animal IDs across visits.")
    n_cells = len(cells)
    matrix = np.zeros((len(points), n_cells))
    for index, point in enumerate(points):
        matrix[index, cell_index[point["group"], point["time_point"]]] = 1
    response = [point["analysis_value"] for point in points]
    # One coefficient for each group–visit cell is the full categorical group × visit model.
    # Fitting with a second numerical optimiser uses the same fixed and random effects.
    try:
        with warnings.catch_warnings(record=True) as fit_warnings:
            warnings.simplefilter("always")
            fit = MixedLM(response, matrix, groups=[p["animal_id"] for p in points]).fit(
                reml=True, method="powell", maxiter=300, disp=False)
        params = np.asarray(fit.fe_params)
        covariance = np.asarray(fit.cov_params())[:n_cells, :n_cells]
        diagnostics = [str(item.message).casefold() for item in fit_warnings]
        failed = any("not positive definite" in message or "failed to converge" in message
                     or "optimization failed" in message for message in diagnostics)
        if failed or not fit.converged or not (np.isfinite(params).all() and np.isfinite(covariance).all()):
            return unavailable("The locked mixed model did not converge reliably. Check for missing visits and repeated values.")
        np.linalg.cholesky(covariance)
        random_variance = float(np.asarray(fit.cov_re)[0, 0])
        if not _finite(random_variance) or random_variance < 0 or not _finite(fit.scale) or fit.scale <= 0:
            return unavailable("Animal or measurement variation could not be estimated. Check the repeated measurements and units.")
    except (ValueError, ArithmeticError, np.linalg.LinAlgError):
        return unavailable("The locked mixed model could not fit the planned effects. Check animal IDs, visits and measurement variation.")

    def weights(group, visit, *, change=False):
        result = np.zeros(n_cells)
        result[cell_index[group, visit]], result[cell_index[groups[0], visit]] = 1, -1
        if change:
            result[cell_index[group, visits[0]]] -= 1
            result[cell_index[groups[0], visits[0]]] += 1
        return result

    def compare(title, row, test_role, **details):
        variance = row @ covariance @ row
        estimate = float(row @ params)
        if not _finite(variance) or variance <= 0:
            return _test(title, method, role=test_role, effect=estimate, longitudinal=True,
                         unavailable_reason="The model could not estimate contrast uncertainty. Check visit coverage and variation.", **details)
        se = math.sqrt(variance)
        z = estimate / se
        return _test(title, method, z, 2 * stats.norm.sf(abs(z)), role=test_role, effect=estimate,
                     interval=_interval(estimate, se, stats.norm), longitudinal=True, **details)

    tested_visits = visits[1:] if trajectory else visits[-1:]
    contrasts = np.asarray([weights(group, visit, change=True)
                            for group in groups[1:] for visit in tested_visits])
    delta = contrasts @ params
    if len(contrasts) == 1:
        top = compare(label, contrasts[0], role, group=groups[1], control=groups[0])
    else:
        uncertainty = contrasts @ covariance @ contrasts.T
        try:
            if np.any(np.linalg.eigvalsh(uncertainty) <= 0):
                return unavailable("The planned contrasts have unstable uncertainty. Check visit coverage and variation.")
            wald = float(delta @ np.linalg.solve(uncertainty, delta))
        except np.linalg.LinAlgError:
            return unavailable("The planned contrasts have unstable uncertainty. Check visit coverage and variation.")
        top = _test(label, method, wald, stats.chi2.sf(wald, len(delta)), role=role,
                    df=len(delta), longitudinal=True)
    visits_tests = [compare(f"{group} versus {groups[0]} at {visit}", weights(group, visit), "secondary",
                           group=group, control=groups[0], time_point=visit)
                    for visit in visits for group in groups[1:]]
    change_tests = []
    if len(contrasts) > 1:
        change_tests = [compare(f"{group} versus {groups[0]} · change to {visit}",
                                weights(group, visit, change=True), "secondary",
                                group=group, control=groups[0], time_point=visit)
                        for visit in tested_visits for group in groups[1:]]
    _holm(visits_tests + change_tests, "Holm across the planned visit and change comparisons")
    note = ("Random-intercept estimates use approximate large-sample Wald tests. "
            "These tests and intervals can be unreliable with few animals.")
    top.update(random_intercept_variance=random_variance, residual_variance=float(fit.scale))
    if random_variance < float(fit.scale) * .01 or any(
        "boundary" in message or "singular" in message for message in diagnostics
    ):
        note += " The estimated between-animal variance is near the boundary."
    return [top, *visits_tests, *change_tests], note


def _assumptions(points):
    cells = defaultdict(list)
    for point in points:
        cells[point["group"], point["time_point"]].append(point)
    residuals, variances, flagged = [], [], []
    for (group, visit), members in cells.items():
        y = np.asarray([m["analysis_value"] for m in members])
        residuals.extend(y - y.mean())
        if len(y) < 2:
            continue
        variances.append(float(y.var(ddof=1)))
        if len(y) < 4:
            continue
        center = np.median(y)
        mad = np.median(np.abs(y - center))
        for member, value in zip(members, y, strict=True):
            if abs(value - center) > 3.5 * mad / .67448975:
                flagged.append({"animal_id": member["animal_id"], "group": group, "time_point": visit,
                                "value": float(value), "leave_one_out_mean_change": float((y.mean() - value) / (len(y) - 1))})
    n_animals = len({point["animal_id"] for point in points})
    if n_animals < len(points):
        normality = {"test": "Residual normality across repeated visits", "p": None, "n": n_animals,
                     "note": "Measurements repeat within animals, so an independence-based normality p-value is unavailable."}
    else:
        p = None
        # The Shapiro–Wilk p-value is unreliable beyond 5,000 observations.
        if 3 <= len(residuals) <= 5000 and np.ptp(residuals) > 0:
            p = float(stats.shapiro(residuals).pvalue)
        normality = {"test": "Shapiro–Wilk on within-group and visit residuals", "p": p, "n": n_animals,
                     "note": "This descriptive check has low power with few animals and does not select a different test."}
    return {"normality": normality,
            "variance_ratio": max(variances) / min(variances) if variances and min(variances) > 0 else None,
            "zero_variance_cell": bool(variances and min(variances) == 0),
            "influential_points": flagged, "flag_rule": "Large within-cell median-based residuals. Flagged animals remain in the analysis."}


def _reference_check(points, groups, alpha):
    samples = [np.asarray([p["reference"] for p in points if p["group"] == group]) for group in groups]
    means = {name: float(sample.mean()) for name, sample in zip(groups, samples, strict=True) if len(sample)}
    if min(map(len, samples)) < 2:
        return {"p": None, "group_means": means,
                "warning": "The reference Ct check needs at least 2 usable animals in each group. Check the Ct records."}
    if not all(sample.var(ddof=1) > 0 for sample in samples):
        return {"p": None, "group_means": means,
                "warning": "The reference Ct check needs variation in each group. Check the Ct values for repeats or rounding."}
    if len(groups) == 2:
        check = stats.ttest_ind(*samples, equal_var=False)
    else:
        check = stats.f_oneway(*samples, equal_var=False)
    warning = "Reference Ct differs across groups. Review reference gene stability before interpreting the target." if check.pvalue < alpha else ""
    return {"p": float(check.pvalue), "group_means": means, "warning": warning,
            "note": "This exploratory group comparison has low power with few animals. A quiet check does not establish stability."}


def _text_result(test, unit, alpha):
    numbers = {}
    effect = test.get("effect")
    interval = test.get("interval")
    if effect is not None:
        numbers["effect"] = f"{effect:+.4g}"
    if interval:
        numbers["interval"] = [f"{x:+.4g}" for x in interval]
    if test.get("p") is not None:
        numbers["p"] = f"{test['p']:.5g}"
    if test.get("p_adjusted") is not None:
        numbers["p_adjusted"] = f"{test['p_adjusted']:.5g}"
    context = test.get("interaction_context")
    if context:
        numbers["without_factor_b"] = f"{context['without']:+.4g}"
        numbers["with_factor_b"] = f"{context['with']:+.4g}"
    test["display_numbers"] = numbers
    summary = test["label"] + ". "
    if context:
        without, with_factor = context["without"], context["with"]
        visit = f"At {test['time_point']}, " if test.get("time_point") else "In these measurements, "
        if without * with_factor < 0:
            change = "changed direction"
        elif abs(with_factor) > abs(without):
            change = "was larger"
        elif abs(with_factor) < abs(without):
            change = "was smaller"
        else:
            change = "was the same size"
        units = f" {unit}" if unit else ""
        summary = (f"{visit}the estimated effect of {context['factor_a']} {change} with {context['factor_b']}. "
                   f"The estimated effect of {context['factor_a']} was {numbers['without_factor_b']}{units} without "
                   f"{context['factor_b']} and {numbers['with_factor_b']}{units} with it. ")
    if "effect" in numbers:
        summary += f"Estimated difference {numbers['effect']}" + (f" {unit}" if unit else "") + ". "
    if interval:
        adjustment = test.get("interval_adjustment")
        level = f"{test['confidence_level']}%"
        label = f"{adjustment.capitalize()} {level}" if adjustment else level
        summary += f"{label} confidence interval {numbers['interval'][0]} to {numbers['interval'][1]}. "
    if "p_adjusted" in numbers:
        summary += f"Adjusted p = {numbers['p_adjusted']}."
    elif "p" in numbers:
        summary += f"p = {numbers['p']}."
    else:
        summary += test.get("unavailable_reason", "The locked test could not estimate a p-value. Check the measured values and rerun.")
    p = test.get("p_adjusted") if test.get("adjustment") else test.get("p")
    if p is not None and p >= alpha and test["role"] in ("primary", "secondary_outcome"):
        summary += " The result is inconclusive at the locked threshold."
    return summary


def _outcome(plan, method, design, groups, rows, uploaded):
    outcome = plan["outcome"]
    role = "primary" if plan["role"] == "primary" else "secondary_outcome"
    assay = design.get("assays", {}).get(outcome, "continuous")
    assay_uploaded = assay in uploaded if uploaded is not None else None
    visits = design["time_points"]
    assessment = visits[-1] if method == "linear_mixed_model" else plan["assessment_time"]
    points, exclusions, problems = _points(rows, assay, groups[0])
    unit = next((p["unit"] for p in points if p["unit"]), "")
    plot_unit, analysis_unit = {"qpcr": ("Fold change relative to control", "ΔCt"),
                                "western": ("Ratio relative to control", "log ratio")}.get(assay, (unit, unit))
    effect_unit = "percentage points" if assay == "continuous" and unit.casefold() in {
        "%", "pct", "percent", "percentage"
    } else analysis_unit
    if assay == "continuous" and len({p["unit"] for p in points}) > 1:
        problems.append("Measurements use inconsistent units. Resolve them before running the locked analysis.")
    selected = [p for p in points if p["time_point"] == assessment]
    assumptions = _assumptions(points if method == "linear_mixed_model" else selected)
    tests = []
    if assay_uploaded is not False and not problems:
        samples = _groups(selected, groups)
        if method == "welch_t":
            tests = _two_groups(samples, groups, role)
        elif method in ("welch_anova_games_howell", "anova_tukey"):
            tests = _one_way(samples, groups, role, method == "anova_tukey")
        elif method == "factorial_anova":
            tests = _factorial(samples, design["arms"], role, design.get("factorial_contrast", "interaction"))
        elif method == "blocked_linear_model":
            tests = _blocked(selected, groups, role)
        else:
            tests, assumptions["mixed_model"] = _mixed(points, groups, visits, role, trajectory=False)
        for test in tests:
            if not test.get("longitudinal"):
                test["time_point"] = assessment
        if plan.get("longitudinal"):
            trajectory, assumptions["mixed_model"] = _mixed(points, groups, visits, "secondary_outcome", trajectory=True)
            assumptions["mixed_model"] += " The normality check shown here applies to the primary assessment visit."
            tests.extend(trajectory)
        if assay == "qpcr" and selected:
            assumptions["reference_gene"] = _reference_check(selected, groups, plan["alpha"])
    methods = {"locked_test": plan["test"], "comparison": plan["comparison"], "assessment_time": plan["assessment_time"],
               "alpha": plan["alpha"], "multiplicity": plan["multiplicity"]}
    if assay == "qpcr":
        methods["transformation"] = ("Average labelled technical Ct replicates within each animal and visit. "
                                     "Subtract reference Ct, then analyse ΔCt. Plot 2 raised to minus ΔΔCt relative to the control mean ΔCt.")
    elif assay == "western":
        methods["transformation"] = ("Average labelled technical intensities within each animal and visit. "
                                     "Analyse the natural log of target divided by loading control. Plot the animal ratio divided by the arithmetic control mean ratio.")
    if plan.get("longitudinal"):
        methods["longitudinal"] = plan["longitudinal"]
    return {"outcome": outcome, "role": plan["role"], "assay": assay, "assay_uploaded": assay_uploaded, "assessment_time": assessment,
            "plot_unit": plot_unit, "analysis_unit": analysis_unit, "effect_unit": effect_unit,
            "plot_points": points, "summary_statistic": plan.get("summary_statistic", "mean_sd"),
            "group_summaries": _summaries(points, groups, visits, "value"),
            "analysis_summaries": _summaries(points, groups, visits, "analysis_value"),
            "tests": tests, "assumptions": assumptions, "exclusions": exclusions, "issues": problems, "methods": methods}


def _findings(outcomes, design, dataset, rules):
    findings = []
    def add(code, severity, message):
        if code in rules:
            findings.append({"code": code, "severity": severity, "message": message})

    if dataset["data_kind"] != "real":
        add("simulation_only_claim", "blocker",
            "This analysis uses generated data. Conclusions about measured animals require independently observed data.")
    if not outcomes[0]["plot_points"]:
        add("changed_primary_outcome", "blocker", "The locked primary outcome has no usable measurements in this dataset.")
    for result in outcomes:
        outcome = result["outcome"]
        primary = _main_test(result)
        if not primary or primary["p"] is None:
            add("test_design_mismatch", "major", f"{outcome} has insufficient or incompatible measurements for its locked test.")
        if any("ambiguous repeated rows" in i for i in result["issues"]):
            add("pseudoreplication", "blocker", f"{outcome} contains repeated rows that cannot be assigned to distinct animals or labelled technical replicates.")
        planned_n = design.get("n_per_group")
        below = [s["group"] for s in result["analysis_summaries"]
                 if s["time_point"] == result["assessment_time"] and planned_n and s["n"] < planned_n]
        if below:
            add("below_planned_sample_size", "major", f"{outcome} falls below the planned {planned_n} animals per group in {', '.join(below)}.")
            p = primary.get("p_adjusted") if primary and primary.get("adjustment") else primary.get("p") if primary else None
            if p is not None and p >= design["alpha"]:
                add("underpowered_null_claim", "major", f"{outcome} is inconclusive and fewer animals were analysed than planned. Report the interval and avoid claims of no effect.")
        for test in result["tests"]:
            if test["role"] == "secondary_outcome" and test["p_adjusted"] is None and test["p"] is not None:
                add("uncorrected_multiple_tests", "major", f"{outcome} includes a secondary result without the planned multiplicity adjustment.")
            effect_size = test.get("effect_size") or {}
            p = test.get("p_adjusted") if test.get("adjustment") else test.get("p")
            if (p is not None and p < design["alpha"] and effect_size.get("name") == "Hedges’ g"
                    and abs(effect_size["value"]) < .2):
                add("tiny_effect", "minor", f"{outcome} has a small standardized effect. Check its practical meaning using the raw difference and interval.")
    missing = [item["item"] for item in design.get("arrive", []) if item["status"] == "missing"]
    if missing:
        add("incomplete_arrive", "major", "The prespecified ARRIVE checklist is missing " + ", ".join(missing) + ".")
    return findings


def _main_test(result):
    tests = result["tests"]
    role = "primary" if result["role"] == "primary" else "secondary_outcome"
    chosen = next((t for t in tests if t.get("prespecified")), None)
    return chosen or next((t for t in tests if t["role"] == role), None)


def outcome_unavailable_reason(outcome):
    if outcome.get("assay_uploaded") is False or outcome.get("status") != "unavailable":
        return ""
    if outcome.get("issues"):
        return outcome["issues"][0]
    if not outcome.get("plot_points"):
        if outcome.get("exclusions"):
            return "Every available measurement was excluded. Review the recorded exclusions."
        return "No usable measurements for this outcome. Include rows mapped to the locked outcome."
    primary = _main_test(outcome)
    if primary and (reason := primary.get("unavailable_reason")):
        return reason
    # Old saved runs carry group counts and method names even when the failed guard was not recorded.
    if primary and primary["test"] in {"Welch t-test", "Ordinary one-way ANOVA", "Welch one-way ANOVA", "Two-way ANOVA"}:
        counts = [row["n"] for row in outcome["analysis_summaries"] if row["time_point"] == outcome["assessment_time"]]
        if counts and min(counts) < 2:
            return _minimum_animals(counts)
        if outcome.get("assumptions", {}).get("zero_variance_cell"):
            return "The locked test could not estimate variation. Check the measurements for repeats or rounding."
    if note := outcome.get("assumptions", {}).get("mixed_model"):
        return f"{note.rstrip('.')}. Review the repeated measurements and planned visits."
    return "The locked test could not estimate a p-value. Check group coverage and measurement variation."


def uploaded_assays(dataset):
    files = dataset.get("files")
    if files and all(isinstance(file, dict) and file.get("kind") for file in files):
        return {file["kind"] for file in files}
    return None


def qpcr_readout(outcome):
    """Describe the displayed qPCR contrast on the expression scale without changing the test."""
    if outcome.get("assay") != "qpcr" or outcome.get("assay_uploaded") is False:
        return None

    primary = next((test for test in outcome["tests"] if test.get("contrast") == "interaction"), None) or _main_test(outcome)
    visit = outcome["assessment_time"]
    context = primary.get("interaction_context") if primary else None
    if context:
        comparison = context["factor_a"]
        factor = context["factor_b"]
        contrasts = [(f"without {factor}", context["without"]), (f"with {factor}", context["with"])]
    elif primary and _finite(primary.get("effect")):
        comparison = primary["label"]
        contrasts = [("", primary["effect"])]
        if primary.get("longitudinal"):
            visit = None
    else:
        groups = [row for row in outcome.get("analysis_summaries", []) if row["time_point"] == visit]
        if not groups or not _finite(groups[0].get("mean")):
            return None
        reference = groups[0]
        comparison = f"relative to {reference['group']}"
        contrasts = [(f"in {row['group']}", row["mean"] - reference["mean"]) for row in groups[1:]
                     if _finite(row.get("mean"))]

    estimates = []
    for label, contrast in contrasts:
        fold = _exponential(-contrast * math.log(2)) if _finite(contrast) else None
        if fold is None or fold <= 0:
            return None
        estimates.append({"label": label, "value": fold})
    return {"comparison": comparison, "visit": visit, "estimates": estimates} if estimates else None


def analyse(design, dataset, *, study_type="lab_animal", design_fingerprint=None):
    """Analyse one provenance class at a time and preserve the locked outcome and method order."""
    registry = study_types.get(study_type)
    if not animal_level_supported(design):
        raise ValueError("The locked analysis requires an individual animal as the experimental unit. "
                         "Cages, litters, cells and other grouped units need an analysis that accounts for their dependence.")
    plan = list(_plan(design, registry["allowed_analyses"]))
    data_kind = dataset.get("data_kind")
    if data_kind not in DATA_LABELS:
        raise ValueError("Choose an explicit measured, synthetic or simulated dataset.")
    groups = [group["name"] for group in design["arms"]]
    rows = defaultdict(list)
    assignments = defaultdict(set)
    outcome_names = {p["outcome"] for p, _ in plan}
    for row in dataset["rows"]:
        if row.get("data_kind", data_kind) != data_kind:
            raise ValueError("Measured and generated data must be analysed separately.")
        if row["group"] not in groups or row["time_point"] not in design["time_points"] or row["outcome"] not in outcome_names:
            raise ValueError("A measurement uses a group, visit or outcome outside the locked design.")
        if row["kind"] != design.get("assays", {}).get(row["outcome"], "continuous"):
            raise ValueError("A measurement uses a different assay from the locked design.")
        assignments[row["animal_id"]].add(row["group"])
        rows[row["outcome"]].append(row)
    if any(len(value) != 1 for value in assignments.values()):
        raise ValueError("An animal is assigned to multiple groups. Check the identifiers before analysis.")
    uploaded = uploaded_assays(dataset)
    outcomes = [_outcome(p, method, design, groups, rows[p["outcome"]], uploaded) for p, method in plan]
    secondary = [t for outcome in outcomes for t in outcome["tests"] if t["role"] == "secondary_outcome"]
    # Missing prespecified secondary analyses still count toward the family size.
    planned = sum(p["role"] == "secondary" for p, _ in plan) + sum(bool(p.get("longitudinal")) for p, _ in plan)
    if design["layout"] == "factorial_2x2" and design.get("factorial_contrast", "interaction") != "interaction":
        planned += len(plan)
    adjusted = delong.holm_adjust([test["p"] for test in secondary] + [None] * max(0, planned - len(secondary)))
    for test, value in zip(secondary, adjusted):
        test.update(p_adjusted=value, adjustment="Holm across secondary outcomes and trajectories",
                    interval_adjustment="unadjusted")
    for result, (p, _) in zip(outcomes, plan, strict=True):
        tests = result["tests"]
        interaction = next((t for t in tests if t.get("contrast") == "interaction"), None)
        if interaction:
            interaction_p = interaction["p_adjusted"] if interaction.get("adjustment") else interaction["p"]
            if interaction_p is None or interaction_p >= p["alpha"]:
                result["tests"] = tests = [test for test in tests if not test.get("contingent")]
        for test in tests:
            test["text"] = _text_result(test, result["effect_unit"], p["alpha"])
        primary = _main_test(result)
        result["status"] = "analysed" if primary and primary["p"] is not None else "unavailable"
        if reason := outcome_unavailable_reason(result):
            result["unavailable_reason"] = reason
    findings = _findings(outcomes, design, dataset, registry["reviewer_rules"])
    return {"data_kind": data_kind, "data_label": DATA_LABELS[data_kind], "groups": groups,
            "time_points": design["time_points"], "design_fingerprint": design_fingerprint, "outcomes": outcomes,
            "reviewer": {"by": "EvoLab deterministic lab rules", "verdict": reviewer.rule_verdict(findings),
                         "findings": findings}}
