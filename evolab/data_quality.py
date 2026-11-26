"""Compute study-level QA indicators locally from the saved, replicate-reduced lab analysis."""
from collections import Counter, defaultdict
from itertools import combinations
import math
from . import experiment_design, lab_workflow

FACTORS = ("cage", "batch", "block")
PATTERNS = ("identical_sd", "digit_preference", "uniform_profile")
PRACTICE = "These are practice data. Observed-data pattern checks do not apply."
STATEMENTS = {
    "identical_sd": "Independent arms have matching nonzero standard deviations at the same visit. Check measurement precision and data processing.",
    "digit_preference": "Values at a visit concentrate on multiples of five. Check the instrument resolution and recording convention.",
    "uniform_profile": "A group has constant measurements or independent arms have identical centered measurement profiles. Verify acquisition and processing.",
    "no_pattern": "The eligible groups showed none of the checked dispersion, rounding or repeated-profile patterns.",
    "insufficient": "Some pattern checks lack enough independent measurements for assessment.",
    "missingness": "At least one disclosed group has missing data for a fifth or more of a recorded variable. Check completeness before interpretation.",
    "clinical_clear": "The disclosed missingness summaries did not cross the review threshold.",
    "suppressed": "Some clinical counts are protected. Quality checks leave those cells unassessed.",
    "clinical_limits": "The saved clinical package cannot support animal allocation, terminal-digit or group standard-deviation checks.",
}
for _factor in FACTORS:
    STATEMENTS[_factor + "_imbalance"] = ("The distribution of " + _factor + " assignments differs substantially between study arms. "
                                               "Review allocation and possible confounding.")
    STATEMENTS[_factor + "_unchecked"] = ("Some " + _factor + " comparisons lack overlapping assessment data or sufficient recorded assignments.")
    STATEMENTS[_factor + "_balanced"] = ("The assessable " + _factor + " distributions did not cross the imbalance threshold.")


def _balance(groups, factor):
    if len(groups) < 2 or min(map(len, groups.values())) < 4:
        return "unchecked"
    counts = [Counter(p[factor] for p in points if p.get(factor)) for points in groups.values()]
    if any(c.total() < .8 * len(points) for c, points in zip(counts, groups.values())):
        return "unchecked"
    # Total variation compares conditional distributions across recorded levels. Different arm sizes
    # alone do not generate an alert. Common single-level measurements have identical distributions.
    for a, b in combinations(counts, 2):
        total_a, total_b = a.total(), b.total()
        difference = sum(abs(a[k] / total_a - b[k] / total_b) for k in a.keys() | b.keys())
        if difference >= 1:   # TV >= 0.5
            return "imbalance"
    return "balanced"


def lab_checks(run):
    facts = {}
    balance = {key: Counter() for key in FACTORS}
    flags = set()
    evaluated, digit_visits, available = 0, 0, 0
    for outcome in run["outcomes"]:
        if outcome.get("issues") or outcome.get("assay_uploaded") is False:
            continue
        visits = defaultdict(lambda: defaultdict(list))
        for point in outcome["plot_points"]:
            if math.isfinite(point["analysis_value"]):
                visits[point["time_point"]][point["group"]].append(point)
        for visit, groups in visits.items():
            for factor in FACTORS:
                balance[factor][_balance(groups, factor)] += 1
            if run["data_kind"] != "real":
                continue
            available += 1
            # Each point already represents one animal and visit after technical-replicate averaging.
            # Compare within visit and assay, never across the serial measurements of the same animal.
            profiles = {}
            sds = {row["group"]:row["sd"] for row in outcome["analysis_summaries"] if row["time_point"] == visit}
            for group, points in groups.items():
                if len(points) < 5:
                    continue
                values = sorted(p["analysis_value"] for p in points)
                if values[0] == values[-1]:
                    flags.add("uniform_profile")
                elif len(set(values)) >= 3:
                    profiles[group] = [v - values[0] for v in values]
            for first, second in combinations((g for g in groups if len(groups[g]) >= 5), 2):
                a, b = sds.get(first), sds.get(second)
                if a is not None and b is not None and a > 0 and b > 0 and math.isclose(a, b, rel_tol=1e-9):
                    flags.add("identical_sd")
                if first in profiles and second in profiles and len(profiles[first]) == len(profiles[second]) and all(
                        math.isclose(x, y, rel_tol=1e-9, abs_tol=1e-12) for x, y in zip(profiles[first], profiles[second])):
                    flags.add("uniform_profile")
            if sum(len(pts) >= 5 for pts in groups.values()) >= 2:
                evaluated += 1
            if outcome["assay"] == "continuous":
                values = [p["analysis_value"] for pts in groups.values() for p in pts]
                if len(values) >= 20 and len(set(values)) >= 4:
                    digit_visits += 1
                    if sum(math.isclose(v, round(v / 5) * 5, rel_tol=0, abs_tol=1e-9) for v in values) >= .8 * len(values):
                        flags.add("digit_preference")
    for factor, counts in balance.items():
        for status in ("imbalance", "unchecked", "balanced"):
            if counts[status] and (status != "balanced" or not counts["imbalance"]):
                facts[factor + "_" + status] = counts[status]
        if not counts:
            facts[factor + "_unchecked"] = 0
    if run["data_kind"] != "real":
        return facts, [PRACTICE]
    for key in sorted(flags):
        facts[key] = True
    if not flags and evaluated and digit_visits:
        facts["no_pattern"] = True
    if not available or evaluated < available or not digit_visits:
        facts["insufficient"] = True
    return facts, []


def clinical_checks(result):
    facts = {}
    protected = bool(result["comparison"]["test"].get("protected"))
    visible = False
    for variable in result["missingness"]:
        for cell in variable["groups"].values():
            missing, total = cell["missing"], cell["total"]
            if type(missing) is not int or type(total) is not int:
                protected = True
            elif total:
                visible = True
                if missing / total >= .2:
                    facts["missingness"] = True
    if visible and "missingness" not in facts:
        facts["clinical_clear"] = True
    if protected:
        facts["suppressed"] = True
    facts["clinical_limits"] = True
    return facts, [] if result["data_kind"] == "real" else [PRACTICE]


def lab_evidence(store, project, identifier, *, literature=False):
    """Project a saved run into quality indicators or public-comparison inputs at the local data boundary."""
    _, run = lab_workflow._get(store, project, "runs", "lab_runs", identifier)
    latest = experiment_design._verified(project)["versions"][-1]
    if run.get("id") != identifier or run.get("fingerprint") != latest["fingerprint"]:
        raise ValueError("The saved result does not match the current locked design.")
    kind = run["data_kind"]
    if literature:
        # Group means only; diagnostics, identifiers, missing/excluded rows and plot points never
        # enter the agent module. Unusable outcomes and single-animal cells are not observations of groups.
        outcomes = [{"outcome": o["outcome"], "plot_unit": o["plot_unit"], "group_summaries": [
                    {key: cell[key] for key in ("group", "time_point", "n", "mean")}
                    for cell in o["group_summaries"] if cell["n"] >= 2 and cell["mean"] is not None]}
                    for o in run["outcomes"] if o["assay"] == "continuous" and not o.get("issues") and o["plot_unit"]]
        return kind, latest["design"], outcomes
    checks, notes = lab_checks(run)
    return kind, checks, notes
