"""Publication-ready figures built only from aggregate chart-review statistics."""

from io import BytesIO
from textwrap import fill, shorten

from .clinical_analysis import GROUPS
from .figures import _COLOURS, _RENDER_LOCK


TITLES = {
    "flow": "Patient flow",
    "incidence": "Observed event proportion by group",
    "boxes": "Baseline and follow-up measurements",
    "effects": "Between-group effects",
    "literature": "Observed and published rates",
    "survival": "Event-free probability",
}


def _group_label(analysis, group):
    label = analysis["group_labels"][group]
    return shorten(label, width=57, placeholder="…") if len(label) <= 70 else group.capitalize()


def _boxes(analysis):
    return [item for item in analysis["paired"] if type(item["n"]) is int and item["n"]
            and item["baseline"]["median"] is not None and item["followup"]["median"] is not None]


def _effects(analysis):
    return [
        (label, value) for key, label in (("risk_ratio", "Risk ratio"), ("odds_ratio", "Odds ratio"),
                                         ("adjusted", "Adjusted odds ratio"))
        if (value := analysis["comparison"].get(key)) and value["estimate"] is not None
        and value["estimate"] > 0 and all(bound and bound > 0 for bound in value["interval"])
    ]


def available(analysis):
    """List figures that can be exported from this analysis."""
    measured = any(item["rate"] is not None for item in analysis["incidence"].values())
    eligible = {
        "flow": True, "incidence": measured, "boxes": bool(_boxes(analysis)),
        "effects": bool(_effects(analysis)), "literature": measured and bool(analysis["literature"]["records"]),
        "survival": any(p["event_free"] is not None for item in (analysis["survival"] or {}).get("groups", {}).values()
                        for p in item["points"]),
    }
    return [{"id": identifier, "title": TITLES[identifier]} for identifier, ready in eligible.items() if ready]


def _flow(figure, analysis):
    from matplotlib.patches import FancyArrowPatch

    ax = figure.subplots()
    ax.set_axis_off()
    ax.set(xlim=(0, 1), ylim=(0, 1))
    counts = analysis["flow"]

    def box(x, y, words, colour):
        return ax.text(x, y, words, va="center", ha="center",
                       bbox={"boxstyle": "round,pad=0.43", "facecolor": colour, "edgecolor": "#31343D"})

    def arrow(start, end, first, second):
        ax.add_patch(FancyArrowPatch(start, end, patchA=first.get_bbox_patch(), patchB=second.get_bbox_patch(),
                                      arrowstyle="-|>", color="#4F5563", mutation_scale=9, zorder=4))

    stages = [(0.36, 0.9), (0.36, 0.62), (0.78, 0.76)]
    submitted, included, excluded = (
        box(*point, label, "#F5F6F8")
        for point, label in zip(stages, (
            f"Records submitted\nn = {counts['submitted']}",
            f"Records included\nn = {counts['included']}",
            f"Records excluded\nn = {counts['excluded']}",
        ), strict=True)
    )
    arrow(stages[0], stages[1], submitted, included)
    arrow(stages[0], stages[2], submitted, excluded)
    for index, group in enumerate(GROUPS):
        values = counts["groups"][group]
        point = (0.25 + index * 0.5, 0.24)
        summary = box(*point, f"{fill(_group_label(analysis, group), width=34)}\nIncluded = {values['included']}\n"
                      f"Analysed = {values['analysed']}\nMissing outcome = {values['missing_outcome']}",
                      "#EEF4FA" if index == 0 else "#FFF3DF")
        arrow(stages[1], point, included, summary)
    return f"STROBE patient flow. {counts['reason']} Repeated records detected in import: {counts['duplicates']}."


def _incidence(figure, analysis):
    ax = figure.subplots()
    groups = [group for group in GROUPS if analysis["incidence"][group]["rate"] is not None]
    for group in groups:
        index = GROUPS.index(group)
        item = analysis["incidence"][group]
        rate, (low, high) = item["rate"], item["interval"]
        ax.bar(index, 100 * rate, color=_COLOURS[index], width=0.54)
        ax.errorbar(index, 100 * rate, yerr=[[100 * max(0, rate - low)], [100 * max(0, high - rate)]],
                    fmt="o", ms=3, capsize=4, color="#24262D")
        ax.text(index, min(102, 100 * high + 5), f"{item['events']}/{item['total']}", ha="center", va="bottom")
    ax.set(ylabel="Patients with outcome (%)", ylim=(0, 110), xlim=(-0.5, 1.5))
    ax.set_yticks(range(0, 101, 20))
    ax.set_xticks(range(len(GROUPS)), [fill(_group_label(analysis, group), 31) for group in GROUPS])
    if len(groups) < len(GROUPS):
        for group in set(GROUPS) - set(groups):
            reason = analysis["incidence"][group].get("reason") or "No evaluable outcomes"
            ax.text(GROUPS.index(group), 4, reason, ha="center", va="bottom", fontsize=8)
    return ("Bars show the outcome count divided by the number of evaluable records in each group. "
            "Error bars show 95% Wilson score confidence intervals.")


def _boxplot(figure, analysis):
    pairs = _boxes(analysis)
    variables = list(dict.fromkeys(item["pair"] for item in pairs))
    axes = figure.subplots(len(variables), squeeze=False).flat
    for ax, variable in zip(axes, variables, strict=True):
        records = [item for item in pairs if item["pair"] == variable]
        boxes, labels, fills = [], [], []
        for item in records:
            group = _group_label(analysis, item["group"])
            for key in ("baseline", "followup"):
                dist = item[key]
                boxes.append({"med": dist["median"], "q1": dist["q1"], "q3": dist["q3"],
                              "whislo": dist.get("whisker_low", dist["q1"]),
                              "whishi": dist.get("whisker_high", dist["q3"]), "fliers": []})
                labels.append(f"{fill(group, 23)}\n{fill(shorten(item[key + '_label'], width=46, placeholder='…'), 23)}\nn = {item['n']}")
                fills.append(_COLOURS[GROUPS.index(item["group"])])
        artists = ax.bxp(boxes, showfliers=False, patch_artist=True, medianprops={"color": "#17181B"})
        for patch, colour in zip(artists["boxes"], fills, strict=True):
            patch.set(facecolor=colour, alpha=0.5)
        ax.set_xticks(range(1, len(boxes) + 1), labels)
        if records[0]["unit"]:
            ax.set_ylabel(records[0]["unit"])
    description = "Each panel includes complete pairs for the labelled measurement. Boxes show medians and interquartile ranges."
    if "min_cell" not in analysis:
        description += " Whiskers use the Tukey rule. Individual outliers are omitted."
    return description


def _effect_forest(figure, analysis):
    values = _effects(analysis)
    ax = figure.subplots()
    for y, (_, item) in enumerate(values):
        low, high = item["interval"]
        ax.hlines(y, low, high, color=_COLOURS[0], linewidth=1.4)
        ax.plot(item["estimate"], y, "o", color=_COLOURS[0], ms=4)
    ax.axvline(1, linestyle="--", color="#676C76", linewidth=0.8)
    ax.set(xscale="log", xlabel="Ratio (log scale)", ylim=(len(values) - 0.5, -0.5))
    ax.set_yticks(range(len(values)), [label for label, _ in values])
    groups = analysis["group_labels"]
    methods = " ".join(f"{label}. {item['method']}." for label, item in values)
    return (f"Estimated effects for {groups['exposed']} versus {groups['comparison']}, with 95% intervals. "
            f"{methods} Estimates with an unbounded interval or zero are given in the statistical results.")


def _literature_forest(figure, analysis):
    ax = figure.subplots()
    labels, values = [], []
    for group in GROUPS:
        detail = _group_label(analysis, group)
        item = analysis["incidence"][group]
        if item["rate"] is not None:
            labels.append(fill(f"This study · {detail}", 37))
            values.append((item, _COLOURS[GROUPS.index(group)], "s"))
        for paper in analysis["literature"]["records"]:
            if paper["group"] != group:
                continue
            ref = f"PMID {paper['pmid']}" if paper.get("pmid") else paper.get("nct_id") or paper.get("title", "Published rate")
            check = "" if paper.get("verified_match") else " · check match"
            labels.append(fill(f"{ref} · {detail}{check}", 37))
            values.append((paper, "#4F5563", "o"))
    for y, (value, colour, marker) in enumerate(values):
        low, high = value["interval"]
        ax.hlines(y, 100 * low, 100 * high, color=colour, linewidth=1.4)
        ax.plot(100 * value["rate"], y, marker=marker, color=colour, ms=4)
    ax.set(xlabel="Patients with outcome (%) · 95% Wilson intervals", xlim=(-2, 102), ylim=(len(values) - .5, -.5))
    ax.set_yticks(range(len(values)), labels)
    report = analysis["literature"]
    return ("Published and measured rates are shown separately. " + report["sentence"] + " " + " ".join(report["caveats"]))


def _kaplan_meier(figure, analysis):
    ax = figure.subplots()
    for index, group in enumerate(GROUPS):
        item = analysis["survival"]["groups"][group]
        points = [p for p in item["points"] if p["event_free"] is not None]
        if not points:
            continue
        colour = _COLOURS[index]
        ax.step([0, *(point["day"] for point in points)], [1, *(point["event_free"] for point in points)],
                where="post", color=colour, label=_group_label(analysis, group))
        if "binned_days" not in analysis["survival"]:
            censored = [point for point in points if point["censored"]]
            ax.plot([point["day"] for point in censored], [point["event_free"] for point in censored],
                    linestyle="none", marker="|", color=colour, markersize=5)
    ax.set(xlabel="Days from index", ylabel="Event-free probability", ylim=(-0.02, 1.05))
    ax.legend(loc="best", frameon=False)
    return analysis["survival"]["method"] + ". " + analysis["survival"]["caveat"]


def render(analysis, plot, *, figure_number=1, formats=("svg", "png", "pdf")):
    """Return a self-contained legend and figure in PNG, SVG and PDF."""
    from matplotlib import rc_context
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    if plot not in {item["id"] for item in available(analysis)}:
        raise ValueError("Choose a figure available for this chart-review analysis.")
    if type(figure_number) is not int or figure_number < 1:
        raise ValueError("Use a positive manuscript figure number.")
    if any(extension not in ("svg", "png", "pdf") for extension in formats):
        raise ValueError("Choose PNG, SVG or PDF for your figure.")
    renderers = {"flow": _flow, "incidence": _incidence, "boxes": _boxplot, "effects": _effect_forest,
                 "literature": _literature_forest, "survival": _kaplan_meier}
    height = 3.7
    if plot == "literature":
        height = max(height, 1.4 + .55 * (len(analysis["literature"]["records"]) + 2))
    elif plot == "boxes":
        height = max(height, 2.6 * len({item["pair"] for item in _boxes(analysis)}))
    settings = {"svg.fonttype": "none", "svg.hashsalt": "evolab-clinical", "pdf.fonttype": 42,
                "font.family": "DejaVu Sans", "font.size": 9, "text.parse_math": False}
    stamp = analysis["data_label"]
    title = f"Figure {figure_number} · {TITLES[plot]}"
    with _RENDER_LOCK, rc_context(settings):
        figure = Figure(figsize=(6.4, height), layout="constrained", facecolor="white")
        FigureCanvasAgg(figure)
        description = renderers[plot](figure, analysis)
        figure.suptitle(title + "\n" + stamp, fontsize=11, fontweight="bold",
                        color="#9C2824" if analysis["data_kind"] == "synthetic" else "#252733")
        legend = f"{title}. {stamp}. {description}\n"
        metadata = {"svg": {"Creator": "hippo", "Title": title, "Description": legend, "Date": None},
                    "png": {"Software": "hippo", "Title": title, "Description": legend},
                    "pdf": {"Creator": "hippo", "Title": title, "Subject": legend, "CreationDate": None, "ModDate": None}}
        files = {"legend": legend.encode()}
        for extension in formats:
            buffer = BytesIO()
            figure.savefig(buffer, format=extension, dpi=300, metadata=metadata[extension])
            files[extension] = buffer.getvalue()
    return files
