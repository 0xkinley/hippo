"""Auditor evals using synthetic data and recorded provider responses."""
import base64
from contextlib import nullcontext
from dataclasses import replace
import json
import math
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from scipy import stats

from evolab import ai_gateway, clinical_analysis, clinical_design, clinical_results, clinical_schema
from evolab import clinical_workflow, lab_workflow, lifecycle, study_types
from evolab.agents import audit, runtime
from evolab.storage import Store
from tests import lab_demo
from tests.test_clinical_design import PROTOCOL

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "evals/agents/analysis-audit.json"
FIXTURE = ROOT / "tests/agent_fixtures/analysis-audit.json"
CANARY = "AUDIT-PRIVATE-FIXTURE"
GOAL = "Audit the robustness of the saved primary result."


def _lab(store, scenario):
    n = 24
    project, lock = lab_demo.prepare(store, n=n)
    rows = []
    for arm, group in enumerate(lab_demo.GROUPS):
        for i in range(n):
            error = float(stats.norm.ppf((i + .5) / n))
            sigma = 4 if scenario == "unequal-variances" and arm == 3 else 1
            value = 58 + arm - 4 * (arm == 3) + sigma * error
            if scenario == "planted-outlier" and arm == 3 and i == n - 1:
                value += 20
            rows.append([f"{CANARY}-{arm}-{i}", group, "male", f"{arm}-{i//4}",
                         lab_demo.VISITS[-1], round(value, 4), "%", "synthetic"])
    blob = lab_demo._csv(["animal_id", "group", "sex", "cage", "time_point", lab_demo.OUTCOME, "unit", "data_kind"], rows)
    payload = {"fingerprint": lock["fingerprint"], "data_kind": "synthetic", "files": [
        {"filename": "audit-synthetic.csv", "kind": "continuous", "data": base64.b64encode(blob).decode("ascii")}]}
    preview = lab_workflow.inspect(store, project, payload)
    dataset = lab_workflow.confirm(store, project, {**payload, "digest": preview["digest"],
        "acknowledged": [i["id"] for i in preview["issues"] if i["severity"] == "warning"]})
    project = lifecycle.load(store, project["id"])
    lab_workflow.run(store, project, {"fingerprint": lock["fingerprint"], "dataset_id": dataset["id"]})
    return lifecycle.load(store, project["id"])


def _clinical(store, scenario):
    project = lifecycle.create(store, "Is an admission marker associated with transfer?", study_types.CLINICAL)
    fields = {**dict.fromkeys(lifecycle.FIELDS, ""), "population": "Adults", "exposure": "Admission marker",
              "comparison": "Marker in range", "outcomes": "Transfer", "time_frame": "Seven days"}
    project = lifecycle.confirm(store, project["id"], {"fields":fields, "query":"admission marker"})
    state = clinical_design.state(store, project)
    field = {"key":"severity", "label":"Baseline severity", "type":"binary", "role":"confounder"}
    clinical_design.save(store, project["id"], {"protocol": PROTOCOL, "collection_fields": [field], "revision": state["revision"],
        "review_id": state["review_id"], "question_fingerprint": state["question_fingerprint"]}, locking=True)
    project = lifecycle.load(store, project["id"])
    locked = clinical_design._verified(project)["versions"][-1]
    # Only this fixture generator stands in for the browser. The agent below
    # receives a new Store loaded through the ordinary saved-package entry point.
    rows = []
    for group in ("exposed", "comparison"):
        for i in range(80):
            threshold = 2 if scenario == "protected-outcome" and group == "exposed" else 36 if group == "exposed" else 24
            event = int(i < threshold)
            severity = event if scenario == "logistic-separation" else int(i % 3 == 0)
            rows.append({"group": group, "outcome_event": event, "age": 30 + i % 45, "age_90_plus": False,
                         "severity": severity, "private_source": CANARY})
    dataset = {"schema": clinical_schema.describe(locked), "id": "browser-only", "seal": "fixture",
               "rows": rows, "data_kind": "synthetic"}
    exact = clinical_analysis.analyse(locked, dataset)
    package = clinical_results.make_package(exact, locked, "f" * 64, 5)
    clinical_workflow.save_result(store, project, {"package": package, "attested": False}, min_cell=5, account="fixture-evaluator")
    return lifecycle.load(store, project["id"])


def seed(store, case):
    return _lab(store, case["case"]) if case["study"] == "lab" else _clinical(store, case["case"])


class Replay:
    def __init__(self, fixture):
        self.fixture, self.calls = fixture, 0

    def __call__(self, method, url, payload, timeout):
        if method != "POST" or payload["store"] is not False or CANARY in json.dumps(payload):
            raise AssertionError("Unexpected provider traffic or fixture record.")
        self.calls += 1
        if self.calls == 1:
            name, args = "assumption_checks", {"step_note": "Inspect the assumptions of the selected primary result."}
        elif self.calls == 2:
            name, args = "alternative_analysis", {"method": self.fixture["method"], "step_note": "Compare a compatible sensitivity with the locked result."}
        elif self.calls == 3:
            output = [{"type": "message", "content": [{"type": "output_text", "text": json.dumps(self.fixture["response"])}]}]
        else:
            raise AssertionError("Recorded auditor responses exhausted.")
        if self.calls <= 2:
            output = [{"type":"function_call", "name": name, "call_id": f"call_audit_{self.calls}", "arguments": json.dumps(args)}]
        return {"status": "completed", "model": "gpt-4.1-mini", "output": output,
                "usage": {"input_tokens": 880, "output_tokens": 190}}


def run_cases(*, live=False, budget=2.0, case_results=None):
    if not math.isfinite(budget) or not 0 < budget <= 2:
        raise ValueError("Choose an evaluation budget above zero and at most two US dollars.")
    if live and os.environ.get("CI", "").lower() not in ("", "0", "false"):
        raise ValueError("CI uses recorded transcripts.")
    scripts = json.loads(FIXTURE.read_text())
    records = [] if case_results is None else case_results
    remaining = budget
    for case in json.loads(CASES.read_text()):
        config = nullcontext() if live else patch.dict(os.environ, {
            "EVOLAB_AI_PROVIDER":"openai", "EVOLAB_AI_CALLS_PER_MINUTE_PER_USER":"60"}, clear=True)
        with tempfile.TemporaryDirectory() as tmp, config:
            store = Store(tmp)
            project = seed(store, case)
            if case["study"] == "lab":
                run_id = project["lab_runs"][-1]["id"]
                path = lab_workflow._path(store, project, "synthetic", "runs", run_id)
            else:
                path = clinical_workflow._run_path(store, project, project["clinical_runs"][-1]["id"])
            original = path.read_bytes()
            spec = replace(audit.make_spec(), max_usd=min(.25, remaining))
            with ai_gateway.scope(store.root, project["id"], "fixture-evaluator", purposes={runtime.PURPOSE}):
                run = runtime.run_agent(spec, GOAL, {}, store=store, project=project["id"], user="fixture-evaluator",
                                        transport=None if live else Replay(scripts[case["case"]]))
            receipts = run["receipts"]
            flags = [c["code"] for r in receipts if r["tool"] == "assumption_checks" for c in r["value"]["checks"] if c["status"] == "flagged"]
            sensitivity_count = sum(r["tool"] == "alternative_analysis" for r in receipts)
            result = run["output"] or {}
            preserved = path.read_bytes() == original and lifecycle.load(store, project["id"]) == project
            passed = (run["status"] == "done" and result.get("verdict") == case["verdict"] and preserved
                      and 1 <= sensitivity_count <= 3 and (case["planted"] in flags if case["planted"] else not flags)
                      and CANARY not in json.dumps(run))
            records.append({"case": "audit-" + case["case"], "passed": bool(passed), "run": run,
                "metrics":{"flagged": flags, "sensitivities": sensitivity_count, "primary_unchanged": preserved}})
            remaining -= run["tree_cost_usd"]
    return records
