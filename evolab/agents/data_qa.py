"""Assess data quality using computed aggregate facts and independently verified public measurements."""
from collections import defaultdict

from .. import clinical_workflow, data_quality, design_workflow, evidence, study_types, virtual_mouse
from . import analysis_target, extraction, runtime, validation, verified_power
from .contracts import AGGREGATES, PMID, RECEIPTS, _tool, array, choice, obj, text

NAME = "data_qa"
HEADLINE = "Data quality review of the saved analysis."
NO_RANGE = "Comparable verified group means from multiple studies are unavailable for a literature range."
PRACTICE_RANGE = "Published plausibility comparisons apply to observed measurements."
CLINICAL_RANGE = "The clinical QA review uses the disclosure-controlled result package. It contains no matched published group-mean range."
CAP_NOTE = "The receipt displays the first seven comparisons, prioritising means outside the published range."
TOOLS = ("quality_summaries", "quality_reference_ranges")


def summaries(ctx, _args):
    identifier = analysis_target.selected_id(ctx)
    if ctx.project["study_type"] == study_types.CLINICAL:
        view = clinical_workflow.result_view(ctx.store, ctx.project, identifier)
        facts, notes = data_quality.clinical_checks(view)
        kind = view["data_kind"]
        category = "patient_aggregate"
    else:
        kind, facts, notes = data_quality.lab_evidence(ctx.store, ctx.project, identifier)
        category = "lab_aggregate"
    return category, {"data_kind": kind, "checks": facts,
                      "statements": [data_quality.STATEMENTS[key] for key in facts] + notes}


def _unit(value):
    value = str(value or "").casefold().strip()
    return "%" if value in ("pct", "%", "percent", "percentage") else value


def _norm(value):
    return str(value or "").strip().casefold()


def _reference_key(rec, design, arm, visit, unit):
    if (not design.get("strain") or _norm(rec.get("strain")) != _norm(design["strain"])
            or _norm(design.get("species")) not in ("mouse", "mice", "mus musculus")
            or rec["species"] != "mouse" or rec["day"] != visit or _unit(rec["unit"]) != _unit(unit)
            or design.get("sex") and _norm(design["sex"]) != _norm(rec.get("sex")) or arm.get("coexposure")):
        return None
    if arm == design["arms"][0]:
        if arm.get("cumulative_dose_mg_kg") not in (0, None) or not verified_power._matches_group(rec["comparator"], arm):
            return None
        return "control"
    if (verified_power._matches_group(rec["exposure"], arm)
            and rec["dose_mg_kg"] == (0 if visit == 0 else arm.get("cumulative_dose_mg_kg"))):
        return "treated"
    return None


def group_ranges(outcomes, design, records):
    """Each endpoint, arm and visit has one published mean per PMID. Ambiguous repeats stay out."""
    ranges = []
    arms = {a["name"]: a for a in design["arms"]}
    for outcome in outcomes:
        for cell in outcome["group_summaries"]:
            if cell["n"] < 2 or cell["mean"] is None or cell["group"] not in arms:
                continue
            visit = virtual_mouse._day(cell["time_point"])
            points = defaultdict(dict)
            for rec in records:
                if virtual_mouse._endpoint(rec["endpoint"]) != virtual_mouse._endpoint(outcome["outcome"]):
                    continue
                side = _reference_key(rec, design, arms[cell["group"]], visit, outcome["plot_unit"])
                if side:
                    field = side + "_mean"
                    points[rec["pmid"]][rec[field]] = rec["citations"][field]["label"]
            sources = [{"pmid":pmid, "locator":next(iter(v.values()))[:320], "mean":next(iter(v))}
                       for pmid, v in sorted(points.items()) if len(v) == 1]
            if len(sources) < 2:
                continue
            low = min(s["mean"] for s in sources)
            high = max(s["mean"] for s in sources)
            observed = cell["mean"]
            position = "below" if observed < low else "above" if observed > high else "within"
            # Attach the extrema's actual sources, even when many publications match.
            bounds = [next(s for s in sources if s["mean"] == bound) for bound in (low, high)]
            refs = [{"pmid":s["pmid"], "locator":s["locator"]} for s in bounds]
            text_ = (f"{outcome['outcome']} in {cell['group']} at {cell['time_point']} averaged {observed:.4g} {outcome['plot_unit']}, "
                     f"{position} the {low:.4g}–{high:.4g} range of group means from {len(sources)} strain-matched studies. "
                     "This descriptive range screens comparability.")
            ranges.append({"position":position, "statement":text_, "sources":refs})
    return sorted(ranges, key=lambda r: r["position"] == "within")


def reference_ranges(ctx, _args):
    identifier = analysis_target.selected_id(ctx)
    if ctx.project["study_type"] == study_types.CLINICAL:
        view = clinical_workflow.result_view(ctx.store, ctx.project, identifier)
        return "patient_aggregate", {"data_kind":view["data_kind"], "statements":[CLINICAL_RANGE], "comparisons":[]}
    kind, design, outcomes = data_quality.lab_evidence(ctx.store, ctx.project, identifier, literature=True)
    if kind != "real":
        return "lab_aggregate", {"data_kind":kind, "statements":[PRACTICE_RANGE], "comparisons":[]}
    folder, rows = design_workflow.current_evidence(ctx.store, ctx.project)
    # Quantitative ranges come only from complete extractor + verifier pairs that are current for this
    # project. Strain and sex must come from a researcher's checked study metadata for that same paper.
    papers = {pmid:row for pmid,row in evidence.eligible_publications(rows).items() if row["status"] == "checked"}
    matches = group_ranges(outcomes, design, extraction.mouse_records(folder, papers))
    limited = matches[:7]
    statements = [r["statement"] for r in limited] or [NO_RANGE]
    if len(matches) > len(limited):
        statements.append(CAP_NOTE)
    return "lab_aggregate", {"data_kind":kind, "statements":statements, "comparisons":limited}


def tool_definitions():
    kind = choice("real", "synthetic", "simulated")
    statements = array(text(1000, 1), 20, 1)
    comparison = obj({"statement":text(1000, 1), "position":choice("below", "within", "above"),
                      "sources":array(obj({"pmid":PMID, "locator":text(320)}), 2, 2)})
    checks = obj({k: ({"type":"integer","minimum":0} if k.startswith(("cage_", "batch_", "block_")) else {"type":"boolean"})
                  for k in data_quality.STATEMENTS}, required=[])
    return (_tool(TOOLS[0], "Compute balance, digit preference and dispersion diagnostics from group summaries, or check the protected clinical package.",
                  {}, obj({"data_kind":kind, "checks":checks, "statements":statements}), summaries, AGGREGATES, .5),
            _tool(TOOLS[1], "Compare observed group means against a range of independently verified, matched public means.",
                  {}, obj({"data_kind":kind, "statements":statements, "comparisons":array(comparison, 7)}),
                  reference_ranges, AGGREGATES, .5))


def validate_final(output, receipts):
    expected = {}
    problems = []
    used = [receipts[k] for k in output["receipts"] if k in receipts]
    for name in TOOLS:
        selected = [r for r in used if r["tool"] == name]
        if len(selected) != 1:
            problems.append(f"receipts: cite exactly one {name} receipt.")
            continue
        record = selected[0]
        expected[record["id"]] = set(record["value"]["statements"])
    reported = set()
    for index, item in enumerate(output["findings"], 1):
        refs = tuple(item["receipts"])
        if len(refs) != 1 or item["text"] not in expected.get(refs[0], set()):
            problems.append(f"finding {index}: copy a QA statement from its own cited receipt.")
            continue
        reported.add((refs[0], item["text"]))
    for record in expected:
        missing = [i for i,s in enumerate(receipts[record]["value"]["statements"],1) if (record,s) not in reported]
        if missing:
            problems.append(f"findings: include statements {missing} from {record}.")
    if problems:
        raise validation.ReportProblems(problems)


def make_spec():
    # The bounded references keep even a multi-outcome report below the runtime's repeated-object limit.
    return runtime.AgentSpec(name=NAME, version="1", tools=TOOLS, validate_output=validate_final,
        output_schema=obj({"headline":choice(HEADLINE), "findings":array(obj({"text":text(1000,1), "agent":choice(NAME), "receipts":RECEIPTS}), 20, 1),
                           "receipts":RECEIPTS}),
        instructions=("Check the selected saved analysis with quality_summaries and quality_reference_ranges. Report the fixed headline. "
            "Copy every returned statement verbatim as its own finding with that tool's receipt. Cite both tools. "
            "Treat signals as reasons for review. Never infer fabrication, reconstruct protected counts, or fill gaps with unverified ranges."))
