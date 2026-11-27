"""Read-only planning tools. Only the researcher can edit or confirm the site assumptions."""
from .. import lifecycle
from ..feasibility import AVAILABILITY, CLINICAL_FIELDS, INTEGERS, LAB_FIELDS, PHASES, load_sheet, save_sheet
from . import runtime, validation
from .contracts import NUMBER, USER, _tool, array, choice, obj, text

HEADLINES = {
    "needs_inputs": "The plan needs local information.",
    "within_resources": "The confirmed schedule fits the recorded resources.",
    "constrained": "The confirmed schedule has resource constraints.",
    "reachable": "The required sample is reachable within the recorded period.",
    "not_reachable": "The required sample exceeds the available allocation.",
}
PRICES = ("mouse_usd", "housing_usd", "drug_usd", "echo_usd", "qpcr_usd", "western_usd", "staff_usd")


def _snapshot(ctx):
    sheet = load_sheet(ctx.store, lifecycle.load(ctx.store, ctx.project["id"]))
    return sheet, {"sheet_revision": sheet["revision"], "design_revision": sheet["design_revision"]}


def inputs(ctx, arguments):
    sheet, version = _snapshot(ctx)
    return {**version, "basis": sheet["basis"], "confirmed": sheet["confirmed"],
            "local_assumptions": sheet["values"] if sheet["confirmed"] else {}}


def costs(ctx, arguments):
    sheet, version = _snapshot(ctx)
    return {**version, "confirmed": sheet["confirmed"],
            "confirmed_prices_usd": {k: sheet["values"][k] for k in arguments["items"]
                                     if sheet["confirmed"] and k in sheet["values"]},
            "illustrative_defaults_usd": {k: sheet["defaults"][k] for k in arguments["items"] if k in sheet["defaults"]}}


def calculation(ctx, arguments):
    sheet, version = _snapshot(ctx)
    return {**version, **sheet["result"], "headline": HEADLINES[sheet["result"]["verdict"]]}


def report_schema(schema, receipts):
    """Limit verbatim output fields to the calculator choices actually available."""
    calculator = next((r for r in reversed(list(receipts.values())) if r["tool"] == "feasibility_calc"), None)
    if not calculator:
        return schema
    result = calculator["value"]
    fields = schema["properties"]
    for field in ("headline", "verdict"):
        fields[field]["enum"] = [result[field]]
    questions = result["questions"]
    if questions:
        fields["open_questions"]["items"]["enum"] = questions
    actions = list(dict.fromkeys(questions + result["changes"]))
    if actions:
        fields["next_action"]["enum"] = actions
    finding = fields["findings"]["items"]["properties"]
    findings = list(dict.fromkeys([*result.get("risks", []), *actions]))
    if findings:
        finding["text"]["enum"] = findings
    finding["receipts"] = {**finding["receipts"], "items": choice(calculator["id"])}
    return schema


def validate_final(output, receipts):
    cited = [receipts[r] for r in output["receipts"] if r in receipts]
    tools = {r["tool"]: r for r in cited}
    problems = []
    for tool in ("feasibility_calc", "feasibility_inputs"):
        if tool not in tools:
            problems.append(f"receipts: run and cite {tool}.")
    assumptions = tools.get("feasibility_inputs")
    if assumptions and assumptions["value"]["basis"]["kind"] == "lab" and "cost_lookup" not in tools:
        problems.append("receipts: read and cite cost_lookup for a lab estimate.")
    if len({(r["value"]["sheet_revision"], r["value"]["design_revision"]) for r in cited}) > 1:
        problems.append("receipts: planning assumptions changed. Restart from the current sheet.")
    if "feasibility_calc" in tools:
        record = tools["feasibility_calc"]
        result = record["value"]
        for key in ("verdict", "headline"):
            if output[key] != result[key]:
                problems.append(f"{key}: copy {key} verbatim from {record['id']}.")
        if output["open_questions"] != result["questions"]:
            problems.append(f"open_questions: copy the entire questions array from {record['id']} in order.")
        actions = set(result["questions"] + result["changes"])
        risks = set(result.get("risks", ()))
        for n, finding in enumerate(output["findings"], 1):
            if finding["text"] not in actions | risks:
                problems.append(f"finding {n}.text: copy one complete risk, question or change from {record['id']}.")
            if record["id"] not in finding["receipts"]:
                problems.append(f"finding {n}.receipts: cite {record['id']}.")
        for n, risk in enumerate(result.get("risks", ()), 1):
            if risk not in {f["text"] for f in output["findings"]}:
                problems.append(f"findings: include risks entry {n} from {record['id']}.")
        if output["next_action"] not in actions:
            problems.append(f"next_action: copy one complete question or change from {record['id']}.")
    if problems:
        raise validation.ReportProblems(problems)


def tool_definitions():
    boolean, integer = {"type": "boolean"}, {"type": "integer"}
    nullable_num, nullable_int = {"type": ["number", "null"]}, {"type": ["integer", "null"]}
    version = {"sheet_revision": integer, "design_revision": integer}
    phases = obj({k: obj({"units": nullable_int, "days": array(integer, 366)}) for k in PHASES})
    lab = {k: ({"type": ["boolean", "null"]} if k in AVAILABILITY else nullable_int if k in INTEGERS else nullable_num)
           for k in LAB_FIELDS}
    clinical = {k: nullable_num for k in CLINICAL_FIELDS}
    clinical["single_group"] = {"type": ["string", "null"], "enum": [None, "all", "exposed"]}
    basis = {"design_revision": integer, "design_status": choice("draft", "locked", "absent")}
    source = {"oneOf": [obj({**basis, "kind": choice("lab"), "mouse_study": boolean, "individual_unit": boolean,
                        "groups": integer, "per_group": nullable_int, "required_assays": array(choice("echo","qpcr","western"), 3),
                        "grouped_housing_unit": boolean, "required_procedures": array(choice("dosing","stress"), 2)}),
                        obj({**basis, "kind": choice("clinical"), "target_total": nullable_int, "target_per_group": nullable_int,
                             "protocol_period_years": nullable_num,
                             "target_method": {"type": ["string", "null"], "enum": [None, "one_proportion", "two_proportions"]}})]}
    assumptions = {"oneOf": [obj({}), obj({**lab, "schedule": phases}), obj(clinical)]}
    price_map = obj({k: nullable_num for k in PRICES}, required=[])
    prompts = array(text(300), 60)
    base = {**version, "headline": choice(*HEADLINES.values()), "questions": prompts, "changes": prompts}
    phase = {"phase": choice(*PHASES.values()), "start_day": integer, "end_day": integer,
             "sessions": integer, "units_per_session": integer}
    timeline = array(obj({**phase, "scanner_days_per_session": nullable_int}, required=list(phase)), len(PHASES))
    lines = ("purchase", "housing", "drug", "staff", "echo", "qpcr", "western")
    cost_lines = obj({k: NUMBER for k in lines}, required=lines[:4])
    result = {"oneOf": [
        obj({**base, "verdict": choice("needs_inputs")}),
        obj({**base, "verdict": choice("within_resources","constrained"), "animals": integer, "total_usd": NUMBER,
             "costs_usd": cost_lines, "timeline": timeline, "risks": prompts,
             "staff_hours_by_week": {"type": "object", "additionalProperties": NUMBER}}),
        obj({**base, "verdict": choice("reachable","not_reachable"), "required_charts": integer, "required_per_group": nullable_int,
             "expected_eligible_charts": integer, "expected_exposed_charts": integer, "expected_comparison_charts": integer,
             "years_to_required": nullable_num, "hours_for_target": NUMBER, "hours_for_available": NUMBER, "reachable": boolean})]}
    return (
        _tool("feasibility_inputs", "Read the saved design basis and confirmed local planning assumptions.",
              {}, obj({**version, "basis": source, "confirmed": boolean, "local_assumptions": assumptions}), inputs, USER, .1),
        _tool("cost_lookup", "Read selected confirmed project prices and separately labelled illustrative default prices in USD.",
              {"items": array(choice(*PRICES), len(PRICES), 1)}, obj({**version, "confirmed": boolean,
              "confirmed_prices_usd": price_map, "illustrative_defaults_usd": price_map}), costs, USER, .1),
        _tool("feasibility_calc", "Calculate costs, timeline, staff hours, bottlenecks or cohort accrual from the project's planning sheet.",
              {}, result, calculation, USER, .1),
    )


def make_spec():
    refs = array(text(24, 2), 8, 1)
    schema = obj({"headline": choice(*HEADLINES.values()), "verdict": choice(*HEADLINES),
                  "open_questions": array(text(300, 1), 60),
                  "findings": array(obj({"text": text(300, 1), "agent": choice("feasibility_planner"),
                                        "receipts": refs}), 16, 1),
                  "next_action": text(300, 1), "receipts": refs})
    return runtime.AgentSpec(name="feasibility_planner", version="1", tools=("feasibility_inputs", "cost_lookup", "feasibility_calc"),
        output_schema=schema, validate_output=validate_final, synthesis_schema=report_schema, instructions=(
            "Read feasibility_inputs for the saved protocol or lab design. For lab costs use cost_lookup. "
            "Call feasibility_calc for all arithmetic. The researcher edits the planning sheet; illustrative defaults "
            "must be confirmed before they support a verdict. Return the calculator headline and verdict verbatim. "
            "Copy all missing questions in order into open_questions. Copy each risk verbatim into separate findings, with the calculator receipt. "
            "If there are no risks, use a question or change from the calculator as a finding. For next_action copy a question or change. "
            "Cite all used tools. The planning sheet and the calculator receipt display the numerical breakdown, "
            "calendar and workload. Never estimate missing site facts or invent a patient count."
        ))
