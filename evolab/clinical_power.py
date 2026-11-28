"""Planning estimates for binary outcomes in independent patient records."""

from math import ceil, isfinite, sqrt
import re

from scipy.stats import norm

from . import evidence, know_job, lifecycle


PRECISION_REFERENCE = {
    "title": "NIST Engineering Statistics Handbook · Selecting Sample Sizes",
    "url": "https://www.itl.nist.gov/div898/handbook/ppc/section3/ppc333.htm",
}
TWO_PROPORTION_REFERENCE = {
    "title": "statsmodels · Power for two independent proportions",
    "url": "https://www.statsmodels.org/stable/generated/statsmodels.stats.proportion.power_proportions_2indep.html",
}
MAX_TOTAL = 2**53 - 1  # Keep the integer exact in the browser as well as Python.

_INTEGER = r"(?:\d{1,3}(?:,\d{3})+|\d+)"
_COUNTS = rf"(?<![\w./,+−-])(?P<events>{_INTEGER})\s*(?:\bout\s+of\b|\bof\b|/)\s*(?:the\s+)?(?P<total>{_INTEGER})(?![\w/,]|\.\d)"
_QUALIFIER = r"(?:consecutive|eligible|enrolled|evaluable|treated|untreated|exposed|unexposed|matched|included|randomi[sz]ed|adult|pediatric|hospitali[sz]ed|healthy|critically\s+ill)"
_PATIENT = r"(?:patient\s+records?|patients?|participants?|subjects?|individuals?|people|adults?|children|infants?|neonates?|women|men|cases?|volunteers?)"
_PERCENT = r"\s*\(\s*(?P<percent>\d+(?:\.\d+)?)\s*%\s*\)"
_PATIENT_COUNT = re.compile(rf"{_COUNTS}\s+(?:{_QUALIFIER}\s+){{0,3}}{_PATIENT}\b(?:{_PERCENT})?", re.IGNORECASE)
_PERCENT_COUNT = re.compile(rf"{_COUNTS}{_PERCENT}", re.IGNORECASE)


def _count_value(text):
    digits = text.replace(",", "")
    if len(digits) > 16:
        return None
    value = int(digits)
    return value if value <= MAX_TOTAL else None


def _count_pairs(passage, *, include_boundaries=False):
    """Accept explicit proportions only, including a consistent printed percentage."""
    pairs = set()
    for pattern in (_PATIENT_COUNT, _PERCENT_COUNT):
        for match in pattern.finditer(passage):
            events, total = (_count_value(match[field]) for field in ("events", "total"))
            if (events is None or total is None or not total or not 0 <= events <= total
                    or (not include_boundaries and events in (0, total))):
                continue
            percent = match.groupdict().get("percent")
            if percent is not None:
                digits = len(percent.partition(".")[2])
                if abs(100 * events / total - float(percent)) > .5 * 10**-digits + 1e-10:
                    continue
            pairs.add((events, total))
    return pairs


def sources(store, project, *, include_boundaries=False):
    """Return public human abstracts from the currently accepted Know evidence."""
    accepted = {row["pmid"]: row["digest"] for row in know_job.included_sources(store, project)}
    folder = lifecycle.evidence_dir(store, project)
    available = evidence.eligible_publications(evidence.current_rows(folder, accepted))
    options = []
    for paper in available.values():
        if paper["species"] != "human":
            continue
        abstract = evidence._normal(paper["title"] + "\n" + paper["abstract"])
        quotes = [*paper["key_numbers"], *(item["quote"] for item in paper["findings"] if item["species"] == "human")]
        passages = list(dict.fromkeys(passage for passage in quotes if evidence._normal(passage) in abstract
                                      and _count_pairs(passage, include_boundaries=include_boundaries)))
        if passages:
            options.append({"pmid": paper["pmid"], "title": paper["title"], "digest": paper["digest"], "passages": passages})
    return options


def sources_current(power, options):
    available = {paper["pmid"]: paper for paper in options}
    for receipt in (power or {}).get("refs", {}).values():
        if receipt.get("kind") == "know":
            paper = available.get(receipt["pmid"], {})
            if receipt["digest"] != paper.get("digest") or receipt["passage"] not in paper.get("passages", ()):
                return False
    return True


def _fraction(value, label):
    if type(value) not in (float, int) or not 0 < value < 1:
        raise ValueError(f"Enter {label} between 0% and 100%.")
    return float(value)


def _rate(inputs, name, available):
    source = inputs.get("source_" + name)
    label = f"the expected rate for group {name.upper()}"
    if not isinstance(source, dict):
        raise ValueError(f"Choose a source for {label}.")
    kind = source.get("kind")
    if kind == "assumption":
        reason = lifecycle.text_field(source.get("reason"), "Reason for the assumed rate", 1000, 1)
        return _fraction(inputs.get("rate_" + name), label), {"kind": kind, "reason": reason}
    if kind != "know":
        raise ValueError(f"Choose a Know citation or researcher assumption for {label}.")

    pmid = source.get("pmid")
    paper = available.get(pmid) if isinstance(pmid, str) else None
    if paper is None or source.get("digest", paper["digest"]) != paper["digest"]:
        raise ValueError("Choose a current published rate from Know.")
    passage = source.get("passage")
    if not isinstance(passage, str) or passage not in paper["passages"]:
        raise ValueError("Choose the exact passage reporting the event and group counts.")
    events, total = source.get("events"), source.get("total")
    if type(events) is not int or type(total) is not int or (events, total) not in _count_pairs(passage):
        raise ValueError("Enter the event count and group size reported together in the selected passage.")
    applicability = lifecycle.text_field(source.get("applicability"), "Why the published rate fits this group and outcome", 1000, 1)
    return events / total, {"kind": kind, "pmid": pmid, "title": paper["title"], "digest": paper["digest"],
                            "passage": passage, "events": events, "total": total, "applicability": applicability}


def _two_proportion_size(first, second, alpha, target):
    from statsmodels.stats.proportion import power_proportions_2indep

    if first == second:
        raise ValueError("Enter two different expected rates to plan a between-group comparison.")

    def power(per_group):
        return float(power_proportions_2indep(first - second, second, per_group, ratio=1, alpha=alpha,
                                              alternative="two-sided", return_results=False))

    low, high = 0, 1
    limit = MAX_TOTAL // 2
    while power(high) < target and high < limit:
        low, high = high, min(2 * high, limit)
    achieved = power(high)
    if not isfinite(achieved) or achieved < target:
        raise ValueError("The expected rates and target power imply a sample size beyond the supported range.")
    while high - low > 1:
        mid = (high + low) // 2
        if power(mid) < target:
            low = mid
        else:
            high = mid
    return high, power(high)


def estimate(inputs, source_options):
    """Return a paper-traceable or assumption-labelled planning estimate."""
    if not isinstance(inputs, dict):
        raise ValueError("Supply the sample-size planning inputs.")
    method = inputs.get("method")
    if method not in ("one_proportion", "two_proportions"):
        raise ValueError("Choose precision for one proportion or power for two independent proportions.")
    alpha = _fraction(inputs.get("alpha"), "alpha")
    critical = norm.isf(alpha / 2)
    if not isfinite(critical):
        raise ValueError("Enter an alpha within the supported numerical range.")
    available = {paper["pmid"]: paper for paper in source_options}
    groups = ("a",) if method == "one_proportion" else ("a", "b")
    resolved = {group: _rate(inputs, group, available) for group in groups}
    rates = {name: value for name, (value, _) in resolved.items()}
    refs = {name: source for name, (_, source) in resolved.items()}
    clean = {"method": method, "alpha": alpha}
    for name, (value, source) in resolved.items():
        clean.update({"rate_" + name: value, "source_" + name: source})

    if method == "one_proportion":
        margin = _fraction(inputs.get("margin"), "the absolute margin of error")
        proportion = rates["a"]
        required = critical * sqrt(proportion * (1 - proportion)) / margin
        if not isfinite(required) or required > sqrt(MAX_TOTAL):
            raise ValueError("The desired precision implies a sample size beyond the supported range.")
        total = max(1, ceil(required**2))
        group_size = total
        clean["margin"] = margin
        result = {"n_total": total, "n_per_group": None, "confidence_level": 1 - alpha,
                  "reference": dict(PRECISION_REFERENCE),
                  "rationale": "Normal approximation for a two-sided margin of error around one binary proportion. Each patient contributes one independent result."}
    else:
        target = _fraction(inputs.get("power"), "target power")
        if target <= alpha:
            raise ValueError("Target power must be higher than alpha.")
        group_size, achieved = _two_proportion_size(rates["a"], rates["b"], alpha, target)
        clean["power"] = target
        result = {"n_total": 2 * group_size, "n_per_group": group_size, "target_power": target, "achieved_power": achieved,
                  "reference": dict(TWO_PROPORTION_REFERENCE),
                  "rationale": "Two-sided independent-proportions z-test with equal group sizes, pooled variance under the null and separate group variances under the alternative."}

    warnings = ["This estimate counts patients with an evaluable binary outcome. Missing records, clustering and adjusted analyses can change the required sample size."]
    warnings.append("Use these calculations for independent cohort records. Outcome-selected case-control samples cannot estimate a population event rate.")
    if method == "two_proportions":
        warnings.append("Check the expected size of each group. Rare exposures or unequal groups need a calculation for that allocation.")
    reliable = all(group_size * min(rate, 1 - rate) >= 10 for rate in rates.values())
    if not reliable:
        warnings.append("Fewer than 10 expected events or non-events in a group make the normal approximation unreliable. Consider an exact or simulation-based calculation.")
    if any(source["kind"] == "know" for source in refs.values()):
        warnings.append("Check that the cited group, outcome definition and follow-up match your protocol before adopting the published rate.")
    return {**result, "method": method, "rates": rates, "refs": refs, "warnings": warnings,
            "reliable_normal_approximation": reliable, "inputs": clean}
