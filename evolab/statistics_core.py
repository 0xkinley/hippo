"""Statistical helpers shared by clinical and animal studies."""

import math


CONFIDENCE = .95


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _interval(estimate, se, distribution):
    if not _finite(se) or se <= 0:
        return None
    width = float(distribution.isf((1 - CONFIDENCE) / 2)) * se
    return [float(estimate - width), float(estimate + width)]


def holm_adjust(p_values):
    """Holm adjusted p-values in input order, counting every planned site in the family."""
    adjusted = [None] * len(p_values)
    ordered = sorted((p, i) for i, p in enumerate(p_values) if p is not None)
    previous = 0.
    for rank, (p, index) in enumerate(ordered):
        previous = max(previous, min(1., (len(p_values) - rank) * p))
        adjusted[index] = previous
    return adjusted
