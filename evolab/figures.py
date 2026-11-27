"""Publication figures derived from locked lab analysis results."""

from collections import defaultdict
from hashlib import sha256
from io import BytesIO
import math
from textwrap import fill
from threading import Lock

from .storage import VIRTUAL_MOUSE_STAMP
from .virtual_mouse import _day


# Use the same colour and marker for each group in its locked order.
_COLOURS = ("#0072B2", "#E69F00", "#009E73", "#CC79A7", "#D55E00", "#56B4E9", "#A68B00", "#444444")
_MARKERS = ("o", "s", "^", "D", "P", "v", "X", "h")
_STAMP = {"real": "Observed lab data", "synthetic": "SYNTHETIC – practice data", "simulated": VIRTUAL_MOUSE_STAMP}
_RENDER_LOCK = Lock()


def _number(value):
    return type(value) in (int, float) and -math.inf < value < math.inf


def _jitter(point, width):
    # Stable across panels, visits and export formats. Never spread points vertically.
    identity = (point["group"] + "\0" + point["animal_id"]).encode()
    bucket = int.from_bytes(sha256(identity).digest()[:4])
    return width * (2 * bucket / (2**32 - 1) - 1)


def _centre(summary, median):
    if median:
        return summary.get("median"), summary.get("q1"), summary.get("q3")
    mean, sd = summary.get("mean"), summary.get("sd")
    if _number(mean) and _number(sd):
        return mean, mean - sd, mean + sd
    return mean, None, None


def _error(ax, x, centre, lower, upper):
    if _number(lower) and _number(upper):
        ax.errorbar(x, centre, yerr=[[centre - lower], [upper - centre]], fmt="none",
                    ecolor="#252733", elinewidth=1.0, capsize=3, zorder=4)
    ax.plot(x, centre, marker="_", color="#252733", markersize=12, markeredgewidth=1.1, zorder=5)


def _test_text(test):
    label = test.get("label") or test.get("test") or "Planned comparison"
    name = test.get("test")
    text = f"{label} ({name})" if name and name != label else label
    raw, adjusted = test.get("p"), test.get("p_adjusted")
    if _number(raw):
        text += f", p = {raw!r}"
    if _number(adjusted):
        text += f", adjusted p = {adjusted!r}"
    if not _number(raw) and test.get("reason"):
        text += f". {test['reason'].rstrip('.')}"
    return text + "."


def _panel_data(outcome, all_times, groups):
    data = defaultdict(list)
    for point in outcome.get("plot_points", []):
        if point["group"] in groups and _number(point.get("value")):
            data[point["group"], point["time_point"]].append(point)
    visits = [visit for visit in all_times if any((group, visit) in data for group in groups)]
    if not visits:
        raise ValueError(f"{outcome['outcome']} has no animal values to plot.")
    longitudinal = outcome["assay"] == "continuous" and len(visits) > 1
    if longitudinal:
        visits = list(all_times)
    else:
        assessment = outcome.get("assessment_time")
        if assessment not in visits:
            raise ValueError(f"{outcome['outcome']} has no animal values at its planned assessment.")
        visits = [assessment]
    summaries = {(row["group"], row["time_point"]): row for row in outcome.get("group_summaries", [])}
    return data, visits, longitudinal, summaries


def _time_positions(visits):
    days = [_day(visit) for visit in visits]
    if all(day is not None for day in days) and all(b > a for a, b in zip(days, days[1:])):
        shortest_gap = min(b - a for a, b in zip(days, days[1:]))
        return [(day - days[0]) / shortest_gap for day in days]
    return list(range(len(visits)))


def _plot_panel(ax, outcome, groups, all_times, letter, annotate):
    data, visits, longitudinal, summaries = _panel_data(outcome, all_times, groups)
    median = outcome.get("summary_statistic") == "median_iqr"
    bars = outcome["assay"] == "qpcr"
    offset = min(.12, .55 / len(groups)) if longitudinal else 0
    ticks = _time_positions(visits) if longitudinal else list(range(len(groups)))
    for index, group in enumerate(groups):
        color = _COLOURS[index % len(_COLOURS)]
        marker = _MARKERS[(index + index // len(_COLOURS)) % len(_MARKERS)]
        positions = [x + offset * (index - (len(groups) - 1) / 2) for x in ticks] if longitudinal else [index]
        if longitudinal and any(data.get((group, visit)) for visit in visits):
            summary_values = [_centre(summaries.get((group, visit), {}), median)[0] for visit in visits]
            ax.plot(positions, [value if _number(value) else math.nan for value in summary_values],
                    color=color, marker=marker, markersize=4, linewidth=1.35, label=fill(group, 24), zorder=3)
        for x, visit in zip(positions, visits):
            centre, lower, upper = _centre(summaries.get((group, visit), {}), median)
            if bars and _number(centre):
                ax.bar(x, centre, width=.58, color=color, edgecolor=color, alpha=.25, zorder=1)
            points = data.get((group, visit), ())
            ax.scatter([x + _jitter(point, .036 if longitudinal else .15) for point in points],
                       [point["value"] for point in points], c=color, marker=marker, s=25,
                       edgecolors="white", linewidths=.35, zorder=3)
            if _number(centre):
                _error(ax, x, centre, lower, upper)
    labels = visits if longitudinal else groups
    ax.set_xticks(ticks, [fill(label, 18) for label in labels],
                  rotation=25 if len(labels) > 5 else 0, ha="right" if len(labels) > 5 else "center")
    ax.set_xlabel("Observation time" if longitudinal else visits[0])
    ax.set_ylabel(fill(outcome.get("plot_unit") or "Outcome value", 24))
    ax.set_title(f"{letter}   " + fill(outcome["outcome"], 35), loc="left", fontweight="bold", pad=8)
    ax.spines[["top", "right"]].set_visible(False)
    ax.set_axisbelow(True)
    ax.grid(axis="y", linestyle=":", linewidth=.7, color="#DBDCE2")
    if longitudinal:
        ax.legend(frameon=False, loc="best", fontsize=7)
    if annotate:
        _annotate_panel(ax, outcome, visits)
    return _panel_legend(outcome, groups, visits, summaries, letter, median, longitudinal, bars)


def _annotate_panel(ax, outcome, visits):
    tests = [test for test in outcome.get("tests", []) if _number(test.get("p")) and
             test.get("time_point") in (*visits, None)]
    primary = [test for test in tests if test.get("role") == "primary"]
    endpoints = [test for test in tests if test.get("role") == "secondary_outcome"]
    candidates = primary or endpoints or tests
    if len(candidates) != 1:
        return
    test = candidates[0]
    adjusted = test.get("p_adjusted")
    label = f"Adjusted p = {adjusted!r}" if _number(adjusted) else f"p = {test['p']!r}"
    ax.text(.99, .99, label, transform=ax.transAxes, ha="right", va="top",
            bbox={"color": "white", "alpha": .9, "pad": 2}, fontsize=7, zorder=6)


def _panel_legend(outcome, groups, visits, summaries, letter, median, longitudinal, bars):
    intervals = "median with interquartile range" if median else "mean ± SD"
    centre = "median" if median else "mean"
    marks = ("Lines connect group summaries at adjacent visits." if longitudinal else
             f"Bars show the group {centre}." if bars else "")
    lines = [f"{letter}. {outcome['outcome']}.",
             f"Each dot represents one animal at the indicated visit. Group summaries show {intervals}.",
             marks]
    for visit in visits:
        counts = [f"{group} (n = {summaries[group, visit]['n']})" for group in groups
                  if (group, visit) in summaries]
        if counts:
            lines.append(f"{visit}. " + ", ".join(counts) + ".")
    unit = outcome.get("analysis_unit")
    if unit and unit != outcome.get("plot_unit") and outcome.get("tests"):
        lines.append(f"Tests used {unit}.")
    lines.extend(_test_text(test) for test in outcome.get("tests", []))
    return " ".join(filter(None, lines))


def render(analysis, outcomes=None, *, annotate=False, figure_number=1):
    """Return editable SVG, 300 dpi PNG, PDF and a UTF-8 legend for one to four outcomes."""
    from matplotlib import rc_context
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    available = {item["outcome"]: item for item in analysis.get("outcomes", [])}
    selection = list(available)[:4] if outcomes is None else outcomes
    if not isinstance(selection, (list, tuple)) or not 1 <= len(selection) <= 4 or any(
        not isinstance(name, str) or name not in available for name in selection
    ) or len(set(selection)) != len(selection):
        raise ValueError("Choose one to four distinct outcomes from this analysis.")
    if type(annotate) is not bool:
        raise ValueError("Choose whether to annotate the figure.")
    if type(figure_number) is not int or figure_number < 1:
        raise ValueError("Use a positive manuscript figure number.")
    data_kind = analysis.get("data_kind")
    if not isinstance(data_kind, str) or data_kind not in _STAMP:
        raise ValueError("The analysis needs a recognised data source before exporting figures.")
    groups = analysis.get("groups", ())
    if not groups:
        raise ValueError("The analysis needs its locked study groups before exporting figures.")
    stamp = _STAMP[data_kind]
    cols = 1 if len(selection) == 1 else 2
    rows = (len(selection) + cols - 1) // cols
    settings = {"svg.fonttype": "none", "svg.hashsalt": "evolab", "pdf.fonttype": 42,
                "font.family": "DejaVu Sans", "font.size": 9, "axes.titlesize": 10, "text.parse_math": False}
    with _RENDER_LOCK, rc_context(settings):
        figure = Figure(figsize=(4.4 * cols, .5 + 3.4 * rows), layout="constrained", facecolor="white")
        FigureCanvasAgg(figure)
        axlist = figure.subplots(rows, cols, squeeze=False).flat
        figure.suptitle(f"Figure {figure_number}  ·  {stamp}", color="#9C2824" if data_kind != "real" else "#252733",
                        fontweight="bold", fontsize=11)
        descriptions = []
        for index, (name, ax) in enumerate(zip(selection, axlist)):
            letter = chr(ord("A") + index)
            ax.set_gid("panel-" + letter)
            descriptions.append(_plot_panel(ax, available[name], groups, analysis.get("time_points", ()), letter, annotate))
        for ax in axlist:
            ax.remove()
        legend = "\n\n".join((f"Figure {figure_number}. {stamp}.", *descriptions)) + "\n"
        title = f"Figure {figure_number} · {stamp}"
        metadata = {"svg": {"Creator": "hippo", "Title": title, "Description": legend, "Date": None},
                    "png": {"Software": "hippo", "Title": title, "Description": legend},
                    "pdf": {"Creator": "hippo", "Title": title, "Subject": legend, "CreationDate": None, "ModDate": None}}
        result = {"legend": legend.encode()}
        for format_name, info in metadata.items():
            buffer = BytesIO()
            figure.savefig(buffer, format=format_name, dpi=300, metadata=info)
            result[format_name] = buffer.getvalue()
    return result
