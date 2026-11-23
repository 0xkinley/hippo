"""Prospective, balanced-group power calculations for one primary contrast.

SDs describe individual animals. Study-effect standard errors and prediction
intervals cannot stand in for within-group SDs. All effects are design inputs,
not estimates obtained by looking at the outcome of a proposed experiment.
"""
from math import ceil, isfinite, sqrt

import numpy as np
from scipy import special, stats


MAX_ANALYZABLE = 10_000
SIMULATIONS = 8192


def _number(value, name):
    if type(value) not in (int, float) or abs(value) > 1e12 or not isfinite(value):
        raise ValueError(f"Enter a finite number for {name}.")
    return float(value)


def _integer(value, name, lo, hi):
    if type(value) is not int or not lo <= value <= hi:
        raise ValueError(f"{name} must be a whole number from {lo} to {hi}.")
    return value


def _vector(values, name):
    if not isinstance(values, list) or not 2 <= len(values) <= 24:
        raise ValueError(f"Enter {name} for each of 2–24 groups.")
    return np.array([_number(v, name) for v in values])


def _contrast_power(n, effect, sds, weights, alpha):
    """Noncentral t with design-stage Welch–Satterthwaite degrees of freedom."""
    components = np.square(weights * sds)
    variance = components.sum()
    df = (n - 1) * variance ** 2 / np.square(components).sum()
    ncp = abs(effect) * sqrt(n / variance)
    cutoff = stats.t.isf(alpha / 2, df)
    # The numerator is N(ncp,1), independent of the chi-square denominator.
    # Beyond this bound non-rejection has probability < 2e-15, and Boost's
    # noncentral tail evaluation can fail for extremely large noncentralities.
    if ncp > 8 + cutoff * sqrt(stats.chi2.isf(1e-15, df) / df):
        return 1.0
    return float(stats.nct.sf(cutoff, df, ncp) + stats.nct.cdf(-cutoff, df, ncp))


def _simulator(means, sds, alpha, seed):
    """Draw sufficient statistics of normal virtual groups for a Welch test.

    Each draw has the same joint law as the sample mean and variance of n
    independent animal measurements. For paired changes, the caller supplies
    the SD of a within-animal difference implied by the visit covariance.
    Shared variates across candidate n keep the sample-size search stable.
    """
    groups = len(means)
    rng = np.random.default_rng(seed)
    z = rng.standard_normal((SIMULATIONS, groups))
    p = rng.uniform(size=(SIMULATIONS, groups))

    def at_size(n):
        observed = means + z * sds / sqrt(n)
        variances = 2 * special.gammaincinv((n - 1) / 2, p) * np.square(sds) / (n - 1)
        weights = n / variances
        total = weights.sum(axis=1, keepdims=True)
        center = (weights * observed).sum(axis=1, keepdims=True) / total
        correction = np.square(1 - weights / total).sum(axis=1) / (n - 1)
        denominator_df = (groups ** 2 - 1) / (3 * correction)
        statistic = (weights * np.square(observed - center)).sum(axis=1) / (groups - 1)
        statistic /= 1 + 2 * (groups - 2) * correction / (groups ** 2 - 1)
        critical = special.fdtri(groups - 1, denominator_df, 1 - alpha)
        return float(np.mean(statistic > critical))

    return at_size


def _nearest_effect(value, bounds):
    if not isinstance(bounds, list) or len(bounds) != 2:
        raise ValueError("Conservative power requires both ends of the primary contrast interval.")
    lo, hi = [_number(x, "contrast interval") for x in bounds]
    if not lo <= value <= hi:
        raise ValueError("The contrast interval must cover the specified primary effect.")
    if lo <= 0 <= hi:
        return 0.0
    return lo if lo > 0 else hi


def estimate(inputs):
    """Return power and balanced n per group under the supplied planning assumptions.

    For factorial designs the group order is 00, 10, 01, 11. Repeated designs
    take mean change per group (or one trajectory per group), marginal visit
    SDs, and the baseline/final correlation. scenario_n counts analyzable
    animals. n_per_group and enrolled_total include expected attrition.
    """
    if not isinstance(inputs, dict):
        raise ValueError("Enter the power planning inputs.")
    layout = inputs.get("layout")
    if layout not in ("two_group", "one_way", "factorial_2x2", "repeated"):
        raise ValueError("Choose a supported experimental layout.")
    source = inputs.get("source")
    if not isinstance(source, str) or not source.strip() or len(source) > 1000:
        raise ValueError("Document the source of the effect and variability used for planning.")
    alpha = _number(inputs.get("alpha", .05), "alpha")
    target = _number(inputs.get("target_power", .8), "target power")
    attrition = _number(inputs.get("attrition", 0), "attrition")
    if not .000001 <= alpha <= .25 or not alpha < target < 1 or not 0 <= attrition < 1:
        raise ValueError("Use alpha from 0.000001 to 0.25, target power between alpha and 1, and attrition from 0 to less than 1.")
    scenario = inputs.get("scenario_n")
    alternative = inputs.get("unpowered_n")
    if scenario is not None:
        _integer(scenario, "Evaluable animals per group", 2, MAX_ANALYZABLE)
    if alternative is not None:
        _integer(alternative, "Alternative enrolment per group", 2, 1_000_000)
    sds = _vector(inputs.get("sds"), "individual-animal SDs")
    if np.any(sds < 1e-12):
        raise ValueError("Each group requires a positive individual-animal SD.")
    means = inputs.get("means")
    if layout == "repeated" and isinstance(means, list) and means and isinstance(means[0], list):
        if not all(isinstance(row, list) and 2 <= len(row) == len(means[0]) <= 100 for row in means):
            raise ValueError("Supply the same baseline and follow-up visits for every group.")
        trajectories = [[_number(v, "visit mean") for v in row] for row in means]
        means = [row[-1] - row[0] for row in trajectories]
    means = _vector(means, "expected group means")
    groups = len(means)
    if len(sds) != groups or (layout == "two_group" and groups != 2) or (layout == "factorial_2x2" and groups != 4):
        raise ValueError("Enter exactly one mean and one SD per group for this layout.")
    if layout == "repeated":
        rho = _number(inputs.get("correlation"), "baseline-to-final within-animal correlation")
        if not -1 < rho < 1:
            raise ValueError("Use a paired correlation strictly between −1 and 1.")
        sds *= sqrt(2 * (1 - rho))

    common = {"status": "insufficient", "layout": layout, "source": source.strip(), "alpha": alpha,
              "target_power": target, "attrition": attrition, "n_per_group": None,
              "analyzable_n": None, "enrolled_total": None, "scenario_n": scenario,
              "scenario_power": None, "three_rs": "No animal total has been recommended."}
    weights = None
    if layout == "two_group" or (layout == "repeated" and groups == 2):
        weights = np.array([-1., 1.])
    elif layout == "factorial_2x2":
        contrast = inputs.get("contrast", "interaction")
        contrasts = {"interaction": [1, -1, -1, 1], "main_a": [-.5, .5, -.5, .5],
                     "main_b": [-.5, -.5, .5, .5]}
        if not isinstance(contrast, str) or contrast not in contrasts:
            raise ValueError("Choose the factorial main effect A, main effect B, or interaction.")
        weights = np.array(contrasts[contrast])
    # With equal allocation a single four-cell contrast is a one-df F test.
    # Its heteroscedastic form uses approximate Welch denominator df.
    conservative = inputs.get("conservative", False)
    if type(conservative) is not bool or (conservative and weights is None):
        raise ValueError("Conservative planning needs a signed, prespecified contrast with an effect interval.")
    if weights is not None:
        effect = float(weights @ means)
        if conservative:
            adjusted = _nearest_effect(effect, inputs.get("effect_interval"))
            means = means + weights * ((adjusted - effect) / (weights @ weights))
            effect = adjusted
        common["effect"] = effect
        absent = effect == 0
    else:
        absent = bool(np.all(means == means[0]))

    if absent:
        common["message"] = ("The plausible primary effect includes zero." if conservative else
                             "The specified group means give a zero primary effect.") + " No finite sample size reaches the target power."
        if scenario is not None:
            common["scenario_power"] = alpha
        return common

    simulated = False
    if layout == "repeated":
        method = "Simulated Welch test of baseline-to-final changes with equal marginal SD at both visits within each group."
        simulated = True
    elif layout == "one_way":
        method_choice = inputs.get("method", "welch")
        if method_choice not in ("ordinary", "welch"):
            raise ValueError("Choose ordinary or Welch one-way ANOVA.")
        if method_choice == "ordinary":
            if not np.allclose(sds, sds[0], rtol=1e-10, atol=0):
                raise ValueError("Ordinary one-way ANOVA requires a common within-group SD.")
            method = "Balanced fixed-effects one-way ANOVA, common variance, noncentral F."
            signal = float(np.square((means - means.mean()) / sds[0]).sum())

            def power(n):
                df1, df2 = groups - 1, groups * (n - 1)
                cutoff = stats.f.isf(alpha, df1, df2)
                # Projecting the noncentral numerator vector onto its mean
                # gives a standard-normal fluctuation and a lower norm bound.
                if sqrt(n * signal) > 8 + sqrt(df1 * cutoff * stats.chi2.isf(1e-15, df2) / df2):
                    return 1.0
                return float(stats.ncf.sf(cutoff, df1, df2, n * signal))
        else:
            method = "Simulated Welch one-way ANOVA of independent normal groups."
            simulated = True
    else:
        method = ("Two-sided Welch t approximation for two independent groups." if layout == "two_group" else
                  f"Balanced two-by-two {contrast} contrast, two-sided Welch–Satterthwaite approximation.")

        def power(n):
            return _contrast_power(n, effect, sds, weights, alpha)

    if simulated:
        seed = _integer(inputs.get("seed", 0), "Seed", 0, 2**32 - 1)
        power = _simulator(means - means[0], sds, alpha, seed)
        common.update(seed=seed, simulations=SIMULATIONS)
    common["method"] = method
    if scenario is not None:
        common["scenario_power"] = power(scenario)
    lo, hi = 1, 2
    while power(hi) < target:
        if hi == MAX_ANALYZABLE:
            common["message"] = f"Target power was not reached within {MAX_ANALYZABLE} analyzable animals per group."
            return common
        lo, hi = hi, min(2 * hi, MAX_ANALYZABLE)
    while hi - lo > 1:
        mid = (hi + lo) // 2
        if power(mid) >= target:
            hi = mid
        else:
            lo = mid
    achieved = power(hi)
    enrolled = ceil(hi / (1 - attrition))
    total = groups * enrolled
    three_rs = f"The plan enrols {total} animals across {groups} groups."
    if alternative is not None:
        delta = total - groups * alternative
        comparison = "the same total as" if delta == 0 else f"{abs(delta)} {'more' if delta > 0 else 'fewer'} than"
        three_rs += f" That is {comparison} the alternative of {alternative} per group ({groups * alternative} total)."
    else:
        three_rs += " Enter an alternative group size to compare animal use."
    common.update(status="ok", n_per_group=enrolled, analyzable_n=hi, enrolled_total=total,
                  achieved_power=achieved, three_rs=three_rs,
                  message=f"Enrol {enrolled} animals per group to retain about {hi} for analysis. "
                          f"With {hi} evaluable per group, estimated power is {achieved:.1%} for the specified primary effect.")
    if simulated:
        common["monte_carlo_se"] = sqrt(achieved * (1 - achieved) / SIMULATIONS)
    return common
