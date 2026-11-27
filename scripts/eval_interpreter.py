"""Evaluate interpretations of signed cardio and disclosure-controlled chart results."""
from contextlib import nullcontext
from dataclasses import replace
import json
import math
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from evolab import ai_gateway, clinical_design, clinical_workflow, egress, lab_workflow, lifecycle, study_types
from evolab.agents import interpreter, runtime
from evolab.storage import Store
from tests import lab_demo
from tests.clinical_fixtures import reference
from tests.test_clinical_design import PROTOCOL

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "evals/agents/interpretation.json"
FIXTURE = ROOT / "tests/agent_fixtures/interpretation.json"


def seed(store, case):
    if case["kind"] == "cardio":
        project, plan = lab_demo.prepare(store)
        payload = {"fingerprint":plan["fingerprint"], "data_kind":"synthetic", "files":lab_demo.files()}
        preview = lab_workflow.inspect(store, project, payload)
        warnings = [i["id"] for i in preview["issues"] if i["severity"] == "warning"]
        data = lab_workflow.confirm(store, project, {**payload, "digest":preview["digest"], "acknowledged":warnings})
        lab_workflow.run(store, lifecycle.load(store, project["id"]), {"fingerprint":plan["fingerprint"], "dataset_id":data["id"]})
    else:
        project = lifecycle.create(store, "Is elevated admission lactate associated with transfer to intensive care?", study_types.CLINICAL)
        fields = {**dict.fromkeys(lifecycle.FIELDS,""), "population":"Adult ward patients",
                  "exposure":"Elevated admission lactate", "comparison":"Lactate in range", "outcomes":"Transfer to intensive care"}
        project = lifecycle.confirm(store, project["id"], {"fields":fields, "query":"admission lactate AND transfer"})
        state = clinical_design.state(store, project)
        protocol = {**PROTOCOL, "exposure":"Elevated admission lactate.", "comparison":"Admission lactate in range.",
                    "outcome":"Transfer to intensive care.", "primary_analysis":case["primary"]}
        plan = clinical_design.save(store, project["id"], {**{k:state[k] for k in ("revision","review_id","question_fingerprint")},
                                    "protocol":protocol}, locking=True)["versions"][-1]
        project = lifecycle.load(store, project["id"])
        package, _ = reference(plan, clinical_workflow.state(store, project)["salt"], n=case["n"], events=case["events"])
        clinical_workflow.save_result(store, project, {"package":package, "attested":False}, min_cell=5, account="demo")
    return lifecycle.load(store, project["id"])


class Replay:
    def __init__(self, case):
        self.report = json.loads(FIXTURE.read_text())[case]
        self.calls = 0
        self.requests = []

    def __call__(self, method, url, payload, timeout):
        if method != "POST" or payload["store"] is not False:
            raise AssertionError("Expected a stateless gateway request.")
        self.requests.append(json.dumps(payload))
        self.calls += 1
        if self.calls == 1:
            output = [{"type":"function_call", "name":name, "call_id":name,
                       "arguments":json.dumps({"step_note":note})} for name, note in (
                          ("read_result_context", "Read the saved effect and study limits."),
                          ("compare_result_literature", "Check for comparable verified evidence."))]
        elif self.calls == 2:
            output = [{"type":"message","content":[{"type":"output_text","text":json.dumps(self.report)}]}]
        else:
            raise AssertionError("Interpretation replay exhausted.")
        return {"status":"completed", "model":payload["model"], "output":output, "usage":{"input_tokens":820,"output_tokens":170}}


def run_cases(*, live=False, budget=2.0, case_results=None):
    if not math.isfinite(budget) or not 0 < budget <= 2 or live and os.getenv("CI", "").lower() not in ("","0","false"):
        raise ValueError("Use replay in CI and a shared budget within USD 2.")
    results = [] if case_results is None else case_results
    for case in json.loads(CASES.read_text()):
        config = nullcontext() if live else patch.dict(os.environ, {"EVOLAB_AI_PROVIDER":"openai"}, clear=True)
        network = nullcontext() if live else patch.object(egress, "open", side_effect=AssertionError("Unexpected network access"))
        with tempfile.TemporaryDirectory() as tmp, config, network:
            store = Store(tmp)
            project = seed(store, case)
            replay = None if live else Replay(case["case"])
            spec = replace(interpreter.make_spec(), max_usd=min(.25,budget))
            with ai_gateway.scope(store.root, project["id"], "fixture", purposes={runtime.PURPOSE}):
                run = runtime.run_agent(spec, "Explain the saved result and compare it with verified literature.", {},
                       project=project["id"], user="fixture", store=store, transport=replay)
            findings = (run["output"] or {}).get("findings", [])
            content = " ".join(f["text"] for f in findings)
            wire = " ".join(replay.requests) if replay else ""
            passed = (run["status"] == "done" and all(term in content for term in case["requires"]) and
                      all(term not in content + wire for term in case["forbidden"]) and
                      all("G01-A001" not in str(r) for r in [run, wire]))
            results.append({"case":case["case"], "passed":passed, "run":run,
                            "metrics":{"cited_findings":len(findings), "protected":case.get("protected", False)}})
            budget -= run["tree_cost_usd"]
    return results
