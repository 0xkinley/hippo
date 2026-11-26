"""Seed the synthetic cardio and admission-lactate projects and replay their specialist reviews."""
import json

from evolab import clinical_design, lifecycle
from evolab.agents import evo
from scripts import eval_design_review as benchmark
from tests import lab_demo


def seed(store, kind):
    root = benchmark.ROOT
    fixture = json.loads((root / "tests/agent_fixtures/design-demos.json").read_text())[kind]
    if kind == "cardio":
        project, _ = lab_demo.prepare(store, n=46)
    else:
        case = next(c for c in json.loads((root / "evals/agents/project-summary.json").read_text()) if c["case"] == "clinical")
        project = lifecycle.create(store, case["question"], case["study_type"])
        fields = {**dict.fromkeys(lifecycle.FIELDS, ""), "population":"Adult ward patients",
                  "exposure":"Elevated admission lactate", "outcomes":"Transfer to intensive care"}
        project = lifecycle.confirm(store, project["id"], {"fields":fields, "query":"admission lactate AND intensive care transfer"})
        protocol = {"inclusion":"Adult ward patients with a documented index admission.", "exclusion":"No index admission time recorded.",
                    "exposure":"Elevated admission lactate according to the local reference range.",
                    "comparison":"Admission lactate in the reference range.", "outcome":"Transfer to intensive care.",
                    "outcome_window":"From admission to discharge.", "confounders":"Age and baseline illness severity.",
                    "primary_analysis":"Adjusted logistic regression.",
                    "missing_data":"Summarise missing baseline lactate by ward and compare the sensitivity analysis."}
        state = clinical_design.state(store, project)
        clinical_design.save(store, project["id"], {"protocol":protocol, "revision":0,
                             "question_fingerprint":state["question_fingerprint"], "review_id":state["review_id"]})

    spec = evo.SPECIALISTS[fixture["agent"]]
    child = benchmark.Replay(spec, benchmark.report(spec, fixture["issue"], headline=fixture["headline"]))
    parent = iter([
        {"type":"function_call", "name":"call_subagent", "call_id":"call_demo",
         "arguments":json.dumps({"name":spec.name, "goal":fixture["goal"], "step_note":"Ask the specialist to inspect the saved study."})},
        {"type":"message", "content":[{"type":"output_text", "text":json.dumps({
            "headline":fixture["headline"], "findings":[{"text":fixture["summary"], "agent":spec.name, "receipts":["r1"]}],
            "conflicts":[], "proposals":[], "next_action":fixture["next_action"]})}]}])

    def replay(method, url, payload, timeout):
        if method != "POST" or payload["store"] is not False:
            raise AssertionError("Expected a stateless gateway request.")
        if any(t["name"] == "call_subagent" for t in payload["tools"]):
            return {"status":"completed", "model":payload["model"], "output":[next(parent)],
                    "usage":{"input_tokens":650, "output_tokens":115}}
        return child(method, url, payload, timeout)

    return project, replay
