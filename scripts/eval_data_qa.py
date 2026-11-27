"""Replay quality review against group-imbalanced lab measurements and a protected browser package."""
import base64
from contextlib import nullcontext
from dataclasses import replace
import json
import math
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from evolab import ai_gateway, clinical_design, clinical_workflow, egress, lab_workflow, lifecycle, study_types
from evolab.agents import data_qa, runtime
from evolab.storage import Store
from tests import lab_demo
from tests.clinical_fixtures import APPROVED, reference


ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "evals/agents/data-qa.json"
FIXTURE = ROOT / "tests/agent_fixtures/data-qa.json"
CANARY = "QA-PRIVATE-ROW"


def seed_lab(store, kind="real"):
    project, lock = lab_demo.prepare(store, n=8)
    rows = []
    for arm, group in enumerate(lab_demo.GROUPS):
        for n in range(8):
            rows.append([f"{CANARY}-animal-{arm}-{n}", group, "male", f"{CANARY}-cage-{arm}", f"{CANARY}-batch-{arm}",
                         f"{CANARY}-block-{arm}", lab_demo.VISITS[-1], 35 + 5*(n + arm), "%", kind])
    content = lab_demo._csv(["animal_id","group","sex","cage","batch","block","time_point",lab_demo.OUTCOME,"unit","data_kind"], rows)
    payload = {"fingerprint":lock["fingerprint"], "data_kind":kind,
               "files":[{"filename":"qa-fixture.csv", "kind":"continuous", "data":base64.b64encode(content).decode()}]}
    preview = lab_workflow.inspect(store, project, payload)
    record = lab_workflow.confirm(store, project, {**payload, "digest":preview["digest"],
                        "acknowledged":[row["id"] for row in preview["issues"] if row["severity"] == "warning"]})
    project = lifecycle.load(store, project["id"])
    lab_workflow.run(store, project, {"fingerprint":lock["fingerprint"], "dataset_id":record["id"]})
    return lifecycle.load(store, project["id"])


def seed_clinical(store):
    project = lifecycle.create(store, "Does an admission marker predict transfer?", study_types.CLINICAL)
    fields = {**dict.fromkeys(lifecycle.FIELDS, ""), "population":"Adults", "exposure":"Admission marker",
              "comparison":"Marker in range", "outcomes":"Transfer"}
    project = lifecycle.confirm(store, project["id"], {"fields":fields, "query":"admission marker"})
    state = clinical_design.state(store, project)
    plan = clinical_design.save(store, project["id"], {**{k:state[k] for k in ("revision","review_id","question_fingerprint")},
                                "protocol":APPROVED}, locking=True)["versions"][-1]
    project = lifecycle.load(store, project["id"])
    package, _ = reference(plan, clinical_workflow.state(store, project)["salt"], kind="real", n=30, events=(3,12))
    clinical_workflow.save_result(store, project, {"package":package, "attested":True}, min_cell=5, account="fixture")
    return lifecycle.load(store, project["id"])


class Replay:
    def __init__(self, case):
        self.response = json.loads(FIXTURE.read_text())[case]
        self.requests = []

    def __call__(self, method, url, payload, timeout):
        if method != "POST" or payload["store"] is not False:
            raise AssertionError("Expected a stateless QA gateway request.")
        self.requests.append(json.dumps(payload))
        if len(self.requests) == 1:
            output = [{"type":"function_call", "name":name, "call_id":name, "arguments":json.dumps({"step_note":note})}
                      for name, note in zip(data_qa.TOOLS, ("Check aggregate data quality.", "Check matched public reference measurements."))]
        elif len(self.requests) == 2:
            output = [{"type":"message","content":[{"type":"output_text","text":json.dumps(self.response)}]}]
        else:
            raise AssertionError("QA replay exhausted.")
        return {"status":"completed","model":payload["model"],"usage":{"input_tokens":660,"output_tokens":180},"output":output}


def run_cases(*, live=False, budget=2.0, case_results=None):
    if not math.isfinite(budget) or not 0 < budget <= 2 or live and os.getenv("CI", "").lower() not in ("", "0", "false"):
        raise ValueError("Use recorded replies in CI and a shared budget above zero and at most USD 2.")
    results = [] if case_results is None else case_results
    for case in json.loads(CASES.read_text()):
        config = nullcontext() if live else patch.dict(os.environ, {"EVOLAB_AI_PROVIDER":"openai"}, clear=True)
        network = nullcontext() if live else patch.object(egress, "open", side_effect=AssertionError("Unexpected network access"))
        with config, network, tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp)
            project = seed_clinical(store) if case["kind"] == "clinical" else seed_lab(store, case["kind"])
            replay = None if live else Replay(case["case"])
            spec = replace(data_qa.make_spec(), max_usd=min(.25, budget))
            with ai_gateway.scope(store.root, project["id"], "fixture", purposes={runtime.PURPOSE}):
                run = runtime.run_agent(spec, "Check the quality of this saved result.", {}, project=project["id"],
                                        user="fixture", store=store, transport=replay)
            checks = next((r["value"]["checks"] for r in run["receipts"] if r["tool"] == "quality_summaries"), {})
            clean = CANARY not in json.dumps([run, replay.requests if replay else []])
            passed = run["status"] == "done" and set(checks) == set(case["expected_checks"]) and clean
            results.append({"case":case["case"], "run":run, "passed":passed, "metrics":{"signals":sorted(checks), "canaries_clear":clean}})
            budget -= run["tree_cost_usd"]
    return results
