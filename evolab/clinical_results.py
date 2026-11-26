"""The browser's disclosure boundary and the server's independent clinical package validator.

The wire format only has protocol-planned slots. Text and plot markup never come from
records. Counts that occur in several views share a disclosure decision.
"""

from datetime import date
from functools import lru_cache
import math
import re

from . import clinical_schema


VERSION = 2
CODE_VERSION = "clinical-browser-2"
DIRECTIONS = ("higher", "lower", "unchanged")
P_BANDS = ("p<0.001", "p<0.01", "p<0.05", "p≥0.05")
UNREPORTED = "not reported"
GROUPS = ("exposed", "comparison")
PRIMARY_CELLS = tuple(g + "/" + key for g in GROUPS for key in ("events", "non_events"))
MAX_RECORDS = 25_000
MAX_BINS = 260
HIDDEN = "suppressed"
WITHHELD = "withheld"
SMALL_NOTICE = "not shown (small numbers)"
DATES = {"followup_date": ("followup_days", "Days from index to last follow-up"),
         "event_date": ("event_days", "Days from index to outcome")}
TESTS = ("Fisher’s exact test", "Pearson chi-square test")
RR_METHODS = ("Katz log interval", "Conservative ratio of simultaneous exact binomial intervals")
OR_METHOD = "Exact conditional odds ratio and interval"
CHECKS = ("Events and non-events in both groups", "Full-rank design", "No complete or quasi-complete separation",
          "Events per predictor", "Numerical conditioning", "Model convergence", "Curvature in continuous confounders",
          clinical_schema.ROBUST_LOGISTIC_CHECK)
ADJUSTMENT_REASONS = (
    "The locked plan specifies an unadjusted analysis.",
    "No confounders were locked; specify confounders in Design before collecting new data.",
    "One or both groups lack events or non-events among complete records; add records with the outcome and all locked confounders.",
    "Locked confounders are constant or redundant in the complete records; check the source fields for variation and duplicates.",
    "Separation or an inconclusive check prevents adjustment; the model needs better overlap between event and non-event records.",
    "The locked model did not converge with finite intervals; check the complete-case counts and locked confounder values.",
    "The curvature screen was inconclusive; check the range of the locked continuous confounders.",
    "The curvature screen flagged the locked linear model; review the model assumptions before interpreting adjustment.",
    "The adjusted interval is too wide to estimate reliably; check the complete-case group counts and confounder overlap.",
)
INVALID = "The clinical result package includes unsupported fields, counts or values. Run the analysis in your browser again."


def _require(valid):
    if not valid:
        raise ValueError(INVALID)


def _keys(obj, expected):
    _require(type(obj) is dict and obj.keys() == set(expected))


def _finite(value, low=-1e100, high=1e100):
    return type(value) in (float, int) and low <= value <= high and math.isfinite(value)


def _number(value, low=-1e100, high=1e100):
    _require(value is None or _finite(value, low, high))


def _interval(value, low=-1e100, high=1e100, *, open_bounds=False):
    if value is None:
        return
    _require(type(value) is list and len(value) == 2)
    for bound in value:
        _require(open_bounds and bound is None or _finite(bound, low, high))
    _require(None in value or value[0] <= value[1])


def _threshold(k):
    _require(type(k) is int and 2 <= k <= MAX_RECORDS)
    return f"<{k}"


def _published(value):
    # Quantiles can equal an individual measurement. Report three significant figures
    # in the shared package; the exact quantiles remain available in the tab.
    return None if value is None else float(format(value, ".3g"))


def _layout(locked):
    schema = clinical_schema.describe(locked)
    fields = {}
    for item in schema["fields"]:
        key = item["key"]
        if key in DATES:
            normalized, label = DATES[key]
            fields[normalized] = {**item, "key": normalized, "label": label}
        elif item["role"] != "temporary":
            fields[key] = item
    table = [key for key, f in fields.items() if key == "age" or f["role"] in ("confounder", "baseline")]
    pairs = {f["pair"]: (f, next(v for v in fields.values()
                                  if v.get("pair") == f["pair"] and v["role"] == "followup"))
             for f in fields.values() if f["role"] == "baseline"}
    plan = schema["analysis_plan"]
    days = (date.fromisoformat(locked["protocol"]["study_end"]) - date.fromisoformat(locked["protocol"]["study_start"])).days
    # Follow-up may continue beyond chart accrual. Reserve one open-ended
    # interval, keeping the grid bounded and independent of patient times.
    width = 7 * max(1, math.ceil((days + 1) / (7 * (MAX_BINS - 1))))
    bins = (days // width + 2) if plan["time_to_event"] and plan["sampling"] == "cohort" else 0
    return schema, fields, table, pairs, width, bins


def _count_plan(fields, table, pairs, bins, adjusted):
    """A total and its exhaustive parts. Aliases are joined before presentation."""
    sums = [("submitted", ("included", "excluded")),
            ("included", tuple(g + "/included" for g in GROUPS))]
    for g in GROUPS:
        def add(total, *parts):
            sums.append((g + "/" + total, tuple(g + "/" + key for key in parts)))

        add("included", "analysed", "unknown")
        add("analysed", "events", "non_events")
        for key, field in fields.items():
            if key in ("group", "outcome_event"):
                continue
            denominator = "events" if key == "event_days" else "included"
            add(denominator, key + "/missing", key + "/present")
            if key in table and (field["type"] == "binary" or key == "age"):
                add(key + "/present", key + "/positive", key + "/other")
        for i in range(len(pairs)):
            add("included", f"pair/{i}/n", f"pair/{i}/excluded")
        if bins:
            add("included", "survival/n", "survival/excluded")
            add("survival/n", "survival/events", "survival/censored")
            for what in ("events", "censored"):
                add("survival/" + what, *[f"week/{i}/{what}" for i in range(bins)])
            for i in range(bins):
                after = [f"week/{i+1}/risk"] if i + 1 < bins else []
                add("survival/n" if i == 0 else f"week/{i}/risk", f"week/{i}/events", f"week/{i}/censored", *after)
    if adjusted:
        sums += [("included", ("adjusted/n", "adjusted/excluded")),
                 ("adjusted/n", ("adjusted/events", "adjusted/non_events"))]
    keys = {"duplicates"}
    for total, parts in sums:
        keys.add(total)
        keys.update(parts)
    return keys, sums


def _collect_counts(exact, fields, table, pairs, width, bins):
    flow = exact["flow"]
    counts = {key: flow[key] for key in ("submitted", "excluded", "duplicates", "included")}
    missing = {row["key"]: row for row in exact["missingness"]}
    tab = {row["key"]: row for row in exact["table1"]}
    paired = {(row["pair"], row["group"]): row for row in exact["paired"]}
    for g in GROUPS:
        known = flow["groups"][g]
        rate = exact["incidence"][g]
        group = {"included": known["included"], "analysed": rate["total"], "unknown": known["missing_outcome"],
                 "events": rate["events"], "non_events": rate["total"] - rate["events"]}
        for key, field in fields.items():
            if key in ("group", "outcome_event"):
                continue
            m = missing[key]["groups"][g]
            n = m["total"] - m["missing"]
            group[key + "/present"] = n
            group[key + "/missing"] = m["missing"]
            if key in table and (field["type"] == "binary" or key == "age"):
                cell = tab[key]["groups"][g]
                num = cell["positive"] if field["type"] == "binary" else cell["age_90_plus"]
                group[key + "/positive"] = num
                group[key + "/other"] = n - num
        for i, key in enumerate(pairs):
            for stat in ("n", "excluded"):
                group[f"pair/{i}/{stat}"] = paired[key, g][stat]
        if bins:
            summary = exact["survival"]["groups"][g]
            group.update({"survival/" + key: summary[key] for key in ("n", "events", "censored", "excluded")})
            events, censored = [0] * bins, [0] * bins
            for point in summary["points"]:
                _require(type(point["day"]) is int and point["day"] >= 0)
                index = min(point["day"] // width, bins - 1)
                events[index] += point["events"]
                censored[index] += point["censored"]
            risk = summary["n"]
            for i, (event, censor) in enumerate(zip(events, censored)):
                if i:
                    group[f"week/{i}/risk"] = risk
                group[f"week/{i}/events"], group[f"week/{i}/censored"] = event, censor
                risk -= event + censor
        counts.update({g + "/" + key: val for key, val in group.items()})
    model = exact["comparison"]["adjusted"]
    if "n" in model:
        counts.update({"adjusted/" + key: model[key] for key in ("n", "events", "excluded")})
        counts["adjusted/non_events"] = model["n"] - model["events"]
    return counts


def _suppress(counts, sums, k, *, hidden=()):
    marker = _threshold(k)
    protected = {n for n in counts.values() if 0 < n < k} | set(hidden)
    # Publishing the other group's 2×2 and exact fitted ratios can identify
    # the hidden cell. Suppress positive outcome cells across the entire table.
    outcomes = [n for key, n in counts.items() if key in PRIMARY_CELLS]
    if protected.intersection(outcomes):
        protected.update(n for n in outcomes if n)
    # Numeric aliases also occur across views (e.g. event-day eligibility,
    # known outcomes, and the count entering the first survival interval).
    # A redundant total sometimes needs its own range withheld as well. E.g.
    # four nonzero parts of a "<5" total would otherwise identify four ones.
    withheld = set()

    def release(n):
        if n in withheld:
            return WITHHELD
        if 0 < n < k:
            return marker
        return HIDDEN if n in protected else n

    while True:
        before = len(protected), len(withheld)
        for total, parts in sums:
            numbers = [counts[total], *(counts[key] for key in parts)]
            visible = [n for n in numbers if n and n not in protected]
            if sum(n in protected for n in numbers) == 1 and visible:
                protected.add(min(visible))
            if not _partition_safe(release(numbers[0]), [release(n) for n in numbers[1:]], k):
                if numbers[0] not in protected:
                    protected.add(numbers[0])
                elif numbers[0] not in withheld:
                    withheld.add(numbers[0])
                else:
                    # A cell at the dataset limit can still fix its siblings.
                    withheld.update(n for n in numbers[1:] if n)
                    protected.update(withheld)
        if protected.intersection(outcomes):
            protected.update(n for n in outcomes if n)
        if before != (len(protected), len(withheld)):
            continue
        wire = {key: release(n) for key, n in counts.items()}
        if _linked_bounds_safe(wire, sums, k):
            return wire
        # Several safe-looking partitions can jointly determine an individual
        # small count (e.g. the two group minima exhaust a visible cohort total).
        # Widen linked totals and their aliases before sacrificing cell detail.
        totals = {counts[key] for key, _ in sums if counts[key]}
        if not totals <= withheld:
            withheld.update(totals)
        else:
            withheld.update(n for n in counts.values() if n)
        protected.update(withheld)
        if before == (len(protected), len(withheld)):
            raise ValueError(INVALID)


def _safe_n(value):
    return type(value) is int and value > 0


def _rates_visible(c, g):
    return all(type(c[g + "/" + key]) is int for key in ("analysed", "events", "non_events"))


def _direction(value, reference):
    if value is None:
        return None
    return "higher" if value > reference else "lower" if value < reference else "unchanged"


def _p_band(value):
    if value is None:
        return None
    for limit, band in zip((.001, .01, .05), P_BANDS):
        if value < limit:
            return band
    return P_BANDS[-1]


def _coarse(value, reference, p):
    return {"direction": _direction(value, reference), "p_band": _p_band(p)}


def _validate_coarse(stats):
    _keys(stats, ("direction", "p_band"))
    _require(stats["direction"] in (*DIRECTIONS, None) and stats["p_band"] in (*P_BANDS, None))


def _outcome_protected(counts):
    return any(not _rates_visible(counts, g) for g in GROUPS)


def _two_person_arm(counts, k):
    # With k=2, a protected table in a lone two-person arm would announce
    # exactly one event. Use the same wire format for zero, one and two events.
    totals = tuple(counts[g + "/analysed"] for g in GROUPS)
    return k == 2 and totals in ((0, 2), (2, 0))


def _model_protected(counts, fields):
    if "adjusted/n" not in counts:
        return False
    if _outcome_protected(counts) or counts["adjusted/excluded"] != 0:
        # A subset can have sparse group-specific outcomes even when its pooled
        # event count and both marginal outcome tables look large enough.
        return True
    keys = {key for key, field in fields.items() if field["role"] == "confounder"}
    return (any(type(n) is str for key, n in counts.items() if key.startswith("adjusted/")) or
            any(type(n) is str for key, n in counts.items()
                if len(parts := key.split("/")) == 3 and parts[1] in keys))


def _pairs_protected(counts, pairs):
    if not pairs:
        return False
    keys = {field["key"] for fields in pairs.values() for field in fields}
    # Holm adjustment uses every planned comparison in the family. An exact
    # adjusted p in a different group can be a multiple of a protected p.
    return (_outcome_protected(counts) or
            any(type(n) is str for key, n in counts.items()
                if "/pair/" in key or key.endswith("/included") or (len(key.split("/")) == 3 and key.split("/")[1] in keys)))


def _survival_protected(counts, group):
    return _outcome_protected(counts) or any(
        type(n) is str for key, n in counts.items()
        if key.startswith((group + "/survival/", group + "/week/")))


def _outcome_detail(key):
    # These secondary partitions are linked to event status. Even the number
    # of nonempty time bins can identify an otherwise protected outcome count.
    return (key in {"adjusted/events", "adjusted/non_events"} or
            any(part in key for part in ("/event_days/", "/survival/", "/week/")))


def _isolated_counts(raw, equations, k):
    # In the old shared count map an unrelated baseline count disappeared
    # whenever it happened to equal an outcome cell. Suppress the independent
    # margins separately so their masks cannot identify the protected table.
    margins = {key: n for key, n in raw.items() if key not in PRIMARY_CELLS and not _outcome_detail(key)}
    independent = [(total, parts) for total, parts in equations if total in margins and all(p in margins for p in parts)]
    # Keep the combined cohort size protected when both groups are small.
    small_groups = all(0 < raw[g + "/included"] < k for g in GROUPS)
    counts = _suppress(margins, independent, k, hidden=[raw["included"]] if small_groups else [])
    counts.update({key: raw[key] for key in raw if key not in margins})
    _mask_outcome_counts(counts, k)
    return counts


def _mask_outcome_counts(counts, k):
    marker = _threshold(k)
    for key in counts:
        if _outcome_detail(key):
            counts[key] = UNREPORTED
    for key in PRIMARY_CELLS:
        n = counts[key]
        if type(n) is int and n > 0:
            counts[key] = marker if n < k else HIDDEN
    # Small or masked denominators and k=2 can make a range identify a
    # singleton before an effect is published. Withhold the entire table in
    # this public size class, including the locations of zero cells.
    if (k == 2 or any(type(n := counts[g + "/analysed"]) is not int or n < 2*k for g in GROUPS) or
            any(counts[g + "/analysed"] == 2*k and
                counts[g + "/events"] == counts[g + "/non_events"] == HIDDEN for g in GROUPS) or
            marker not in (counts[key] for key in PRIMARY_CELLS) or
            any(counts[key] in (0, WITHHELD) for key in PRIMARY_CELLS)):
        counts.update(dict.fromkeys(PRIMARY_CELLS, UNREPORTED))


def _event_range(n, events, non_events, k):
    lo, hi = _count_range(events, k)
    other_lo, other_hi = _count_range(non_events, k)
    return range(max(lo, n - other_hi), min(hi, n - other_lo) + 1)


@lru_cache(maxsize=64)
def _safe_signals(totals, cells, k, rule):
    """Partition tables by public inputs only. Omission itself must be ambiguous.

    Retain each qualitative classification only when every protected event
    or non-event count still varies within every resulting class. An expensive
    classification is withheld uniformly for all tables in its public class.
    The cache keys contain only public marker ranges, margins and test rules.
    """
    if UNREPORTED in cells:
        return {}
    left, right = totals
    a_range = _event_range(left, *cells[:2], k)
    c_range = _event_range(right, *cells[2:], k)
    if len(a_range) * len(c_range) > 512:
        return {}
    from .clinical_analysis import outcome_p_value
    by_direction, by_band = {}, {}
    for a in a_range:
        for c in c_range:
            direction = _direction(a * right, c * left)
            band = _p_band(outcome_p_value(a, left, c, right, rule))
            by_direction.setdefault(direction, []).append((a, c))
            by_band.setdefault((direction, band), []).append((a, c))

    def ambiguous(tables):
        # A known zero or known complement fixes an entire group publicly.
        # Check each group that has a primary small count independently.
        for i in (0, 1):
            if _threshold(k) in cells[2*i:2*i+2] and len({pair[i] for pair in tables}) < 2:
                return False
        return len(tables) >= 2

    if not all(ambiguous(tables) for tables in by_direction.values()):
        return {}
    suppress_band = {d for (d, band), tables in by_band.items() if not ambiguous(tables)}
    return {(d, band): (d, None) if d in suppress_band else (d, band) for d, band in by_band}


def _allowed_signals(counts, k, rule):
    return _safe_signals(tuple(counts[g + "/analysed"] for g in GROUPS),
                         tuple(counts[key] for key in PRIMARY_CELLS), k, rule)


def _protect_effects(a, counts, schema, fields, pairs, k, outcome_direction):
    protected = _outcome_protected(counts)
    if protected:
        reported = (outcome_direction, _p_band(a["test"]["p"]))
        allowed = _allowed_signals(counts, k, schema["analysis_plan"]["comparison_test"])
        direction, band = allowed.get(reported, (None, None))
        a.update(test={"direction": direction, "p_band": band},
                 risk_ratio=None, odds_ratio=None, wilson=dict.fromkeys(GROUPS))
    # Independent directions and p bands can intersect and identify the
    # primary table. Retain only its ambiguity-checked comparison in that case.
    if _model_protected(counts, fields):
        model = a["adjusted"]
        a["adjusted"] = _coarse(None, 1, None) if protected else _coarse(model["estimate"], 1, model["p"])
    if _pairs_protected(counts, pairs):
        for groups in a["paired"].values():
            for g, stat in groups.items():
                groups[g] = _coarse(None, 0, None) if protected else _coarse(stat["estimate"], 0, stat["p_adjusted"])


def _quartiles(raw):
    return [_published(raw[key]) for key in ("q1", "median", "q3")]


def _ratio_wire(ratio):
    return None if ratio is None else {key: ratio[key] for key in ("estimate", "interval", "unbounded", "method")}


def make_package(exact, locked, dataset_fingerprint, min_cell):
    """Extract only planned aggregate statistics and build figures after suppression."""
    schema, fields, table, pairs, width, bins = _layout(locked)
    raw = _collect_counts(exact, fields, table, pairs, width, bins)
    _, equations = _count_plan(fields, table, pairs, bins, "adjusted/n" in raw)
    counts = _suppress(raw, equations, min_cell)
    if _outcome_protected(counts) or _two_person_arm(raw, min_cell):
        counts = _isolated_counts(raw, equations, min_cell)
    rates = {}
    for g, item in exact["incidence"].items():
        rates[g] = item["interval"] if _rates_visible(counts, g) else None
    continuous = {r["key"]: {g: _quartiles(r["groups"][g]) if _safe_n(counts[g + "/" + r["key"] + "/present"])
                              else None for g in GROUPS} for r in exact["table1"] if r["type"] != "binary"}
    comparison = exact["comparison"]
    model = comparison["adjusted"]
    adjusted = {"estimate": model["estimate"], "interval": model.get("interval"), "p": model.get("p"),
                "reason": (ADJUSTMENT_REASONS.index(model["reason"]) if model.get("reason") in ADJUSTMENT_REASONS else None),
                "checks": {check["name"]: check["passed"] for check in model["checks"]}}
    slots = {pair: str(i) for i, pair in enumerate(pairs)}
    paired = {slot: {} for slot in slots.values()}
    for item in exact["paired"]:
        slot, g = slots[item["pair"]], item["group"]
        visible = _safe_n(counts[f"{g}/pair/{slot}/n"])
        paired[slot][g] = {**{key: item.get(key) if visible else None for key in ("p", "p_adjusted")},
                           "estimate": _published(item["estimate"]) if visible else None,
                           "interval": ([_published(v) for v in item["interval"]] if visible and item["interval"] else None),
                           "baseline": _quartiles(item["baseline"]) if visible else None,
                           "followup": _quartiles(item["followup"]) if visible else None}
    aggregates = {"counts": counts, "wilson": rates, "quartiles": continuous, "paired": paired, "adjusted": adjusted,
                  "risk_ratio": _ratio_wire(comparison["risk_ratio"]), "odds_ratio": _ratio_wire(comparison["odds_ratio"]),
                  "test": {key: comparison["test"].get(key) for key in ("method", "p")}}
    exposed, other = (exact["incidence"][g] for g in GROUPS)
    direction = (_direction(exposed["events"] * other["total"], other["events"] * exposed["total"])
                 if exposed["total"] and other["total"] else None)
    # Use the exact paired change for direction even when its sample size is suppressed.
    if _pairs_protected(counts, pairs):
        for item in exact["paired"]:
            stat = paired[slots[item["pair"]]][item["group"]]
            stat.update(estimate=item["estimate"], p_adjusted=item["p_adjusted"])
    _protect_effects(aggregates, counts, schema, fields, pairs, min_cell, direction)
    package = {"version": VERSION, "code_version": CODE_VERSION, "protocol_fingerprint": locked["fingerprint"],
               "dataset_fingerprint": dataset_fingerprint, "min_cell": min_cell, "data_kind": exact["data_kind"],
               "aggregates": aggregates}
    package["figures"] = _figures(_materialize(package, locked, schema, fields, table, pairs, width, bins))
    return package


def _count_range(value, k):
    if value == UNREPORTED:
        return 0, MAX_RECORDS
    if type(value) is int:
        return value, value
    if value == HIDDEN:
        return k, MAX_RECORDS
    if value == WITHHELD:
        return 1, MAX_RECORDS
    return 1, k - 1


def _partition_safe(total, parts, k):
    """Check the feasible range of each masked count in total = sum(parts).

    Complementary and primary markers convey different bounds. Counting the
    number of unknowns alone misses, for example, 6 = "<5" + "suppressed".
    """
    if (type(total) is str) + sum(type(x) is str for x in parts) == 1:
        return False
    total_lo, total_hi = _count_range(total, k)
    bounds = [_count_range(x, k) for x in parts]
    lo, hi = sum(a for a, _ in bounds), sum(b for _, b in bounds)
    low, high = max(lo, total_lo), min(hi, total_hi)
    if low > high or total_lo < total_hi and low == high:
        return False
    for start, end in bounds:
        if start < end and max(start, total_lo - (hi - end)) == min(end, total_hi - (lo - start)):
            return False
    return True


def _visible_sum(counts, total, parts, k):
    _require(_partition_safe(counts[total], [counts[key] for key in parts], k))


def _linked_bounds_safe(counts, sums, k):
    """Propagate marker ranges across all partitions until stable, bounded by schema size."""
    bounds = {key: _count_range(val, k) for key, val in counts.items()}
    # A marker can itself declare a singleton at k=2 or k=MAX_RECORDS.
    # The check detects additional information disclosed through subtraction.
    protected = {key for key, (low, high) in bounds.items() if low < high}
    # Alternating directions lets a bound cross a long risk-set sequence
    # in one sweep in either direction. Cap work on inconsistent input.
    for sweep in range(32):
        changed = False
        for total, parts in (reversed(sums) if sweep % 2 else sums):
            total_lo, total_hi = bounds[total]
            lower = sum(bounds[key][0] for key in parts)
            upper = sum(bounds[key][1] for key in parts)
            limits = [(total, lower, upper)]
            for key in parts:
                lo, hi = bounds[key]
                limits.append((key, total_lo - upper + hi, total_hi - lower + lo))
            for key, low, high in limits:
                old = bounds[key]
                new = max(old[0], low), min(old[1], high)
                if new[0] > new[1] or key in protected and new[0] == new[1]:
                    return False
                if new != old:
                    bounds[key] = new
                    changed = True
        if not changed:
            return True
    return False


def _validate_quartiles(value, n):
    if not _safe_n(n):
        _require(value is None)
        return
    _require(type(value) is list and len(value) == 3 and all(_finite(v, -1e12, 1e12) and _published(v) == v for v in value))
    _require(value[0] <= value[1] <= value[2])


def _validate_ratio(value, methods):
    if value is None:
        return
    _keys(value, ("method", "estimate", "interval", "unbounded"))
    _require(value["method"] in methods)
    _number(value["estimate"], 0)
    _require(value["interval"] is not None)
    _interval(value["interval"], 0, open_bounds=True)
    _keys(value["unbounded"], ("estimate", "lower", "upper"))
    for key, number in zip(("estimate", "lower", "upper"), [value["estimate"], *value["interval"]]):
        _require(type(value["unbounded"][key]) is bool and value["unbounded"][key] == (number is None))


def validate_package(package, locked, min_cell):
    """Reject malformed or inferably unsuppressed packages; never echo input on failure."""
    try:
        return _validate_package(package, locked, min_cell)
    except (ArithmeticError, AttributeError, KeyError, IndexError, TypeError, ValueError):
        raise ValueError(INVALID) from None


def _validate_package(package, locked, min_cell, *, legacy=False, archive=False):
    marker = _threshold(min_cell)
    _keys(package, ("version", "code_version", "protocol_fingerprint", "dataset_fingerprint", "min_cell", "data_kind",
                    "aggregates", "figures"))
    version, code = (1, "clinical-browser-1") if legacy else (VERSION, CODE_VERSION)
    _require(type(package["version"]) is int and package["version"] == version and package["code_version"] == code)
    _require(type(package["min_cell"]) is int and package["min_cell"] == min_cell and package["data_kind"] in ("real", "synthetic"))
    _require(package["protocol_fingerprint"] == locked["fingerprint"] and re.fullmatch("[0-9a-f]{64}", package["dataset_fingerprint"]))
    schema, fields, table, pairs, width, bins = _layout(locked)
    a = package["aggregates"]
    _keys(a, ("counts", "wilson", "quartiles", "paired", "adjusted", "risk_ratio", "odds_ratio", "test"))
    c = a["counts"]
    plan = schema["analysis_plan"]
    adjust = plan["adjust"] and any(f["role"] == "confounder" for f in fields.values())
    keys, equations = _count_plan(fields, table, pairs, bins, adjust)
    _keys(c, keys)
    if not legacy and _two_person_arm(c, min_cell):
        _require(all(c[key] == UNREPORTED for key in PRIMARY_CELLS))
    protect_outcome = not legacy and _outcome_protected(c)
    all_withheld = protect_outcome and all(n == UNREPORTED for n in c.values())
    if protect_outcome:
        cells = [c[key] for key in PRIMARY_CELLS]
        if cells != [UNREPORTED] * 4:
            _require(min_cell > 2 and all(type(n := c[g + "/analysed"]) is int and n >= 2*min_cell for g in GROUPS))
            _require(marker in cells and all(n in (HIDDEN, marker) for n in cells))
        _require(all(c[key] == UNREPORTED for key in keys if _outcome_detail(key)))
        equations = [(total, parts) for total, parts in equations
                     if c[total] != UNREPORTED and all(c[p] != UNREPORTED for p in parts)]
    for key, n in c.items():
        if protect_outcome and n == UNREPORTED and (all_withheld or key in PRIMARY_CELLS or _outcome_detail(key)):
            continue
        _require((type(n) is int and (n == 0 or min_cell <= n <= MAX_RECORDS)) or
                 (type(n) is str and n in (marker, HIDDEN, WITHHELD)))
    for total, parts in equations:
        _visible_sum(c, total, parts, min_cell)
    _require(_linked_bounds_safe(c, equations, min_cell))
    cells = [c[g + "/" + key] for g in GROUPS for key in ("events", "non_events")]
    if any(type(n) is str for n in cells):
        _require(all(type(n) is str or n == 0 for n in cells))
    protect_pairs = not legacy and _pairs_protected(c, pairs)
    protect_model = not legacy and _model_protected(c, fields)
    _keys(a["wilson"], GROUPS)
    for g, interval in a["wilson"].items():
        _interval(interval, 0, 1)
        has_rate = not protect_outcome and plan["sampling"] == "cohort" and _rates_visible(c, g) and _safe_n(c[g + "/analysed"])
        _require(has_rate == (interval is not None))
    _keys(a["quartiles"], [key for key in table if fields[key]["type"] != "binary"])
    for key, groups in a["quartiles"].items():
        _keys(groups, GROUPS)
        for g in GROUPS:
            _validate_quartiles(groups[g], c[f"{g}/{key}/present"])
    _keys(a["paired"], [str(i) for i in range(len(pairs))])
    for pair, groups in a["paired"].items():
        _keys(groups, GROUPS)
        for g, stats in groups.items():
            if protect_pairs:
                _validate_coarse(stats)
                _require(not protect_outcome or all(v is None for v in stats.values()))
                continue
            _keys(stats, ("estimate", "interval", "p", "p_adjusted", "baseline", "followup"))
            n = c[f"{g}/pair/{pair}/n"]
            if not _safe_n(n):
                _require(all(v is None for v in stats.values()))
            _validate_quartiles(stats["baseline"], n)
            _validate_quartiles(stats["followup"], n)
            _number(stats["estimate"])
            _interval(stats["interval"])
            for value in (stats["estimate"], *(stats["interval"] or [])):
                _require(value == _published(value))
            for key in ("p", "p_adjusted"):
                _number(stats[key], 0, 1)
    if protect_outcome:
        _require(a["risk_ratio"] is None and a["odds_ratio"] is None)
        summary = a["test"]
        _validate_coarse(summary)
        if any(v is not None for v in summary.values()):
            allowed = _allowed_signals(c, min_cell, plan["comparison_test"])
            _require((summary["direction"], summary["p_band"]) in allowed.values())
    else:
        _validate_ratio(a["risk_ratio"], RR_METHODS)
        _require(plan["sampling"] == "cohort" or a["risk_ratio"] is None)
        _validate_ratio(a["odds_ratio"], (OR_METHOD,))
        test = a["test"]
        _keys(test, ("method", "p"))
        _require(test["method"] in (*TESTS, None))
        _number(test["p"], 0, 1)
        _require((test["p"] is None) == (test["method"] is None))
    if protect_model:
        _validate_coarse(a["adjusted"])
        _require(not protect_outcome or all(v is None for v in a["adjusted"].values()))
    else:
        model = a["adjusted"]
        _keys(model, ("estimate", "interval", "p", "checks", "reason"))
        _number(model["estimate"], 0)
        _interval(model["interval"], 0)
        _number(model["p"], 0, 1)
        fitted = model["estimate"] is not None
        _require((model["interval"] is not None) == fitted and (model["p"] is not None) == fitted)
        if fitted:
            _require(model["interval"][0] <= model["estimate"] <= model["interval"][1] and model["reason"] is None)
        _require(model["reason"] is None or type(model["reason"]) is int and 0 <= model["reason"] < len(ADJUSTMENT_REASONS))
        _require(type(model["checks"]) is dict and model["checks"].keys() <= set(CHECKS)
                 and all(type(v) is bool for v in model["checks"].values()))
        _require(adjust or (model["estimate"] is None and not model["checks"]))
        _require(fitted or clinical_schema.ROBUST_LOGISTIC_CHECK not in model["checks"])
    result = _materialize(package, locked, schema, fields, table, pairs, width, bins, legacy=legacy)
    if archive:
        # The earlier archive format discarded all figure markup on write.
        _require(legacy and package["figures"] == {})
        return result
    # Re-derive every SVG byte from validated aggregates. No client-supplied markup,
    # bitmap, metadata, filename or opaque binary attachment crosses this boundary.
    expected = _figures(result)
    _keys(package["figures"], expected)
    _require(all(type(svg) is str and len(svg) <= 32000 and svg == expected[key] for key, svg in package["figures"].items()))
    return result


def upgrade_package(package, locked, min_cell, *, archive=False):
    """Reproject an authenticated v1 envelope or aggregate archive during offline migration."""
    from copy import deepcopy

    previous = _validate_package(package, locked, min_cell, legacy=True, archive=archive)
    upgraded = deepcopy(package)
    upgraded.update(version=VERSION, code_version=CODE_VERSION)
    schema, fields, table, pairs, width, bins = _layout(locked)
    a = upgraded["aggregates"]
    # Older packages can contain a boundary RR and a finite OR, or only OR
    # under outcome-selected sampling. Both have the same direction.
    ratio = previous["comparison"]["odds_ratio"] or previous["comparison"]["risk_ratio"]
    direction = (_direction(ratio["estimate"], 1) if ratio and ratio["estimate"] is not None else
                 "higher" if ratio and ratio["unbounded"]["estimate"] else None)
    counts = a["counts"]
    if _outcome_protected(counts) or _two_person_arm(counts, min_cell):
        totals = [counts[g + "/analysed"] for g in GROUPS]
        margins = [n for key, n in counts.items() if key not in PRIMARY_CELLS and not _outcome_detail(key)]
        # A v1 baseline margin (or the fact that it was masked) can be an
        # equality clue about a protected cell. Rows do not exist server-side
        # to undo that coupling. Preserve the summary only when every margin
        # lies outside all positive candidate cells. Otherwise keep provenance
        # and the planned slots, withholding their values until a browser rerun.
        if (all(type(n) is int for n in totals) and
                all(type(n) is int and (n == 0 or n >= max(totals)) for n in margins)):
            _mask_outcome_counts(counts, min_cell)
        else:
            counts.update(dict.fromkeys(counts, UNREPORTED))
            for groups in a["quartiles"].values():
                groups.update(dict.fromkeys(GROUPS))
    _protect_effects(a, a["counts"], schema, fields, pairs, min_cell, direction)
    upgraded["figures"] = _figures(_materialize(upgraded, locked, schema, fields, table, pairs, width, bins))
    validate_package(upgraded, locked, min_cell)
    return upgraded


def _dist(quantiles):
    q1, median, q3 = quantiles if quantiles is not None else (None, None, None)
    return {"q1": q1, "median": median, "q3": q3}


def _materialize(package, locked, schema, fields, table, pairs, width, bins, *, legacy=False):
    """Create the presentation model. Labels, group definitions and methods come from code or the lock."""
    a, protocol = package["aggregates"], locked["protocol"]
    c, kind = a["counts"], package["data_kind"]
    flow = {key: c[key] for key in ("submitted", "included", "excluded", "duplicates")}
    flow["reason"] = "Counts describe chart records reviewed in the browser. Protected cells include complementary suppression."
    flow["groups"] = {g: {"included": c[g + "/included"], "analysed": c[g + "/analysed"],
                          "missing_outcome": c[g + "/unknown"]} for g in GROUPS}
    cohort = schema["analysis_plan"]["sampling"] == "cohort"
    incidence = {}
    for g in GROUPS:
        events, total = c[g + "/events"], c[g + "/analysed"]
        interval = a["wilson"][g]
        incidence[g] = {"events": events, "total": total, "rate": events / total if interval else None,
                        "interval": interval, "confidence_level": 95, "method": "Wilson score interval" if interval else None}
        if not _rates_visible(c, g):
            incidence[g]["reason"] = SMALL_NOTICE

    missing, characteristics = [], []
    for key, field in fields.items():
        info, distributions = {}, {}
        for g in GROUPS:
            included = c[g + "/included"]
            total = c[g + "/events"] if key == "event_days" else included
            if key == "group":
                absent = 0
            elif key == "outcome_event":
                absent = c[g + "/unknown"]
            else:
                absent = c[f"{g}/{key}/missing"]
            info[g] = {"total": total, "missing": absent}
            if key in table:
                n = c[f"{g}/{key}/present"]
                item = {"n": n, "total": total}
                if field["type"] == "binary":
                    positive = c[f"{g}/{key}/positive"]
                    show = _safe_n(n) and type(positive) is int and type(c[f"{g}/{key}/other"]) is int
                    item.update(positive=positive, proportion=positive / n if show else None)
                else:
                    item.update(_dist(a["quartiles"][key][g]))
                    if key == "age":
                        item["age_90_plus"] = c[f"{g}/{key}/positive"]
                distributions[g] = item
        missing.append({"key": key, "label": field["label"], "groups": info})
        if distributions:
            characteristics.append({"key": key, "label": field["label"], "type": field["type"],
                                    "unit": field.get("unit", ""), "groups": distributions})

    confounders = [{"key": key, "label": field["label"]} for key, field in fields.items() if field["role"] == "confounder"]
    model = a["adjusted"]
    adjusted = {key: model.get(key) for key in ("estimate", "interval", "p")}
    if "p_band" in model:
        adjusted.update(protected=True, **model)
    adjusted.update(method="Complete-case logistic regression", confounders=confounders, confidence_level=95,
                    checks=[{"check": check, "passed": passed} for check, passed in model.get("checks", {}).items()])
    if "adjusted/n" in c:
        adjusted.update({key: c["adjusted/" + key] for key in ("n", "events", "excluded")})
    if model.get("reason") is not None:
        adjusted["reason"] = ADJUSTMENT_REASONS[model["reason"]]
    comparison = {"test": {**a["test"], "rule": schema["analysis_plan"]["comparison_test"]},
                  "table": [[c[g + "/events"], c[g + "/non_events"]] for g in GROUPS], "adjusted": adjusted}
    for key in ("risk_ratio", "odds_ratio"):
        comparison[key] = None if a[key] is None else {**a[key], "confidence_level": 95}
    if "p_band" in comparison["test"]:
        comparison["test"].update(method=None, p=None, protected=True)
    elif comparison["test"]["method"] is None:
        comparison["test"]["reason"] = "The locked between-group test was not estimable."
    paired = []
    wilcoxon = schema["analysis_plan"]["paired_test"] == "wilcoxon"
    for slot, (pair, (baseline, followup)) in enumerate(pairs.items()):
        for g in GROUPS:
            stat = a["paired"][str(slot)][g]
            n = c[f"{g}/pair/{slot}/n"]
            if "p_band" in stat:
                stat = {**stat, "protected": True, **dict.fromkeys(("p", "p_adjusted", "interval", "estimate", "baseline", "followup"))}
            paired.append({**stat, "pair": pair, "group": g, "n": n, "excluded": c[f"{g}/pair/{slot}/excluded"],
                           "unit": baseline.get("unit", ""), "baseline_label": baseline["label"],
                           "followup_label": followup["label"], "baseline": _dist(stat["baseline"]),
                           "followup": _dist(stat["followup"]), "effect": ("Median" if wilcoxon else "Mean") + " within-patient change",
                           "method": "Wilcoxon signed-rank test" if wilcoxon else "Paired t-test",
                           "reason": SMALL_NOTICE if type(n) is str else "Not estimable" if stat["p"] is None else ""})

    survival = None
    if bins:
        curves = {}
        for g in GROUPS:
            summary = {key: c[g + "/survival/" + key] for key in ("n", "events", "censored", "excluded")}
            protected = not legacy and _survival_protected(c, g)
            probability, points, later = None if protected else 1., [], None
            for i in range(bins):
                risk = summary["n"] if not i else c[f"{g}/week/{i}/risk"]
                events, censored = (c[f"{g}/week/{i}/{x}"] for x in ("events", "censored"))
                if risk == 0 or risk == UNREPORTED:
                    break
                if i == bins - 1:
                    # This interval has no planned upper endpoint. Report the
                    # counts but never assign later events to an invented day.
                    later = {"from_day": i * width, "at_risk": risk, "events": events, "censored": censored}
                    break
                if type(events) is str or type(risk) is str or type(censored) is str:
                    probability = None
                elif probability is not None:
                    probability *= 1 - events / risk
                points.append({"day": (i + 1) * width, "at_risk": risk, "events": events,
                               "censored": censored, "event_free": probability})
            curves[g] = {**summary, "points": points, "later_followup": later}
            if protected:
                curves[g]["protected"] = True
        survival = {"groups": curves, "binned_days": width,
                    "method": "Grouped product-limit event-free probability",
                    "caveat": f"Follow-up is grouped into {width}-day intervals. Within a bin events precede censoring. "
                              "The saved curve stops where a protected count prevents calculation. "
                              f"Follow-up from day {(bins - 1) * width} onward is reported as one open-ended interval "
                              "and is excluded from the plotted curve."}
    return {"source": {"design_fingerprint": locked["fingerprint"], "protocol_version": locked["version"],
                       "dataset_id": package["dataset_fingerprint"][:16], "dataset_fingerprint": package["dataset_fingerprint"],
                       "data_kind": kind, "code_version": CODE_VERSION},
            "design_fingerprint": locked["fingerprint"], "data_kind": kind, "min_cell": package["min_cell"],
            "data_label": "Observed chart-review data" if kind == "real" else "SYNTHETIC – demonstration data",
            "by": "EvoLab · browser calculations", "group_labels": schema["group_labels"], "outcome": protocol["outcome"],
            "outcome_window": protocol["outcome_window"], "missing_data_plan": protocol["missing_data"],
            "flow": flow, "table1": characteristics, "missingness": missing, "incidence": incidence,
            "incidence_notice": "" if cohort else "Incidence, risk ratios and survival are unavailable with outcome-selected sampling.",
            "comparison": comparison, "paired": paired, "survival": survival,
            "literature": {"records": [], "sentence": "No linked rate is available for this comparison.", "caveats": []},
            "suppression_notice": f"Counts below {package['min_cell']} and related totals are protected. "
                                  "Rates and intervals derived from protected cells are not shown (small numbers).",
            "caveats": ["These observational estimates assume independent records and can reflect confounding or incomplete follow-up."]}


def _figures(result):
    """Portable SVG receipts from a fixed vocabulary. Publication exports can re-render these aggregates."""
    from html import escape

    def svg(title, elements, height=180):
        label = "Observed" if result["data_kind"] == "real" else "SYNTHETIC"
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 {height}" role="img">'
                f'<title>{title} · {label}</title><rect width="480" height="{height}" fill="white"/>'
                f'<text x="16" y="25" font-size="18">{title} · {label}</text>{elements}</svg>')

    colours = ("#26588a", "#b35420")
    flow = result["flow"]
    lines = [f"Included: {flow['included']} of {flow['submitted']} reviewed",
             f"Excluded: {flow['excluded']} · duplicates flagged: {flow['duplicates']}"]
    for g in GROUPS:
        d = flow["groups"][g]
        lines.append(f"{g.capitalize()}: {d['included']} included, {d['analysed']} evaluable")
    flow_text = "".join(f'<text x="16" y="{55 + 28*i}">{escape(s)}</text>' for i, s in enumerate(lines))
    figures = {"flow": svg("Participant flow", flow_text)}
    bars = []
    for i, g in enumerate(GROUPS):
        value = result["incidence"][g]
        if value["rate"] is not None:
            y = 55 + i * 45
            bars.append(f'<text x="16" y="{y}">{g.capitalize()}: {value["rate"]:.1%}</text>'
                        f'<rect x="170" y="{y-14}" width="{250 * value["rate"]:.3f}" height="16" fill="{colours[i]}"/>')
    if bars:
        figures["incidence"] = svg("Observed event proportion", "".join(bars))
    # The portable figures include the displayed numerical values. Fixed labels
    # avoid transmitting researcher-supplied strings a second time in the SVG.
    effects = []
    for key, label in (("risk_ratio", "Risk ratio"), ("odds_ratio", "Odds ratio"), ("adjusted", "Adjusted odds ratio")):
        obj = result["comparison"][key]
        if obj is not None and obj["estimate"] is not None and obj.get("interval"):
            low, high = obj["interval"]
            if low is not None and high is not None and low > 0 and high >= low and obj["estimate"] > 0:
                effects.append((label, obj["estimate"], low, high))
    if effects:
        low = min(0., *(math.log(lo) for _, _, lo, _ in effects))
        high = max(0., *(math.log(hi) for _, _, _, hi in effects))
        def x_pos(number):
            return 240 + 215 * (math.log(number) - low) / (high - low) if high > low else 348
        marks = [f'<path d="M{x_pos(1):.2f} 38v98" stroke="gray" stroke-dasharray="3 3"/>']
        for i, (label, estimate, lo, hi) in enumerate(effects):
            y = 56 + 36 * i
            marks.append(f'<text x="16" y="{y}">{label}: {estimate:.3g}</text>'
                         f'<path d="M{x_pos(lo):.2f} {y}H{x_pos(hi):.2f}" stroke="#26588a"/>'
                         f'<circle cx="{x_pos(estimate):.2f}" cy="{y}" r="4" fill="#26588a"/>')
        figures["effects"] = svg("Effects and 95% intervals", "".join(marks))
    boxes = []
    for row in result["paired"]:
        if row["baseline"]["median"] is None:
            continue
        pair = list(dict.fromkeys(r["pair"] for r in result["paired"])).index(row["pair"]) + 1
        for visit in ("baseline", "followup"):
            item = row[visit]
            label = f'{pair} · {row["group"]} · {visit}'
            boxes.append(f'<text x="16" y="{56+24*len(boxes)}">{label}: {item["median"]:.3g} '
                         f'(IQR {item["q1"]:.3g} to {item["q3"]:.3g})</text>')
    if boxes:
        figures["boxes"] = svg("Paired measurements", "".join(boxes), 70 + 24 * len(boxes))
    if result["survival"]:
        visible = [[p for p in result["survival"]["groups"][g]["points"] if p["event_free"] is not None] for g in GROUPS]
        days = max((p["day"] for points in visible for p in points), default=0)
        paths = []
        if days:
            for i, points in enumerate(visible):
                if not points:
                    continue
                path = "M38 45" + "".join(f' H{38 + 410*p["day"]/days:.2f} V{45 + 95*(1-p["event_free"]):.2f}' for p in points)
                paths.append(f'<path d="{path}" fill="none" stroke="{colours[i]}" stroke-width="2"/>'
                             f'<text x="{35+205*i}" y="169" fill="{colours[i]}">{GROUPS[i].capitalize()}</text>')
            figures["survival"] = svg("Binned event-free probability", "".join(paths))
    return figures
