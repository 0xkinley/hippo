"""Replay ARRIVE and STROBE reviews against a signed lab design and chart protocol."""
from contextlib import nullcontext
from dataclasses import replace
from html import unescape
import json
import math
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from evolab import ai_gateway, clinical_design, experiment_design, lifecycle, project_agent, study_types
from evolab.agents import ethics, proposals, runtime
from evolab.storage import Store, write_json
from tests import lab_demo
from tests.test_clinical_design import PROTOCOL

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = "PRIVATE-INSTITUTION-FIXTURE"
CASES = ROOT / "evals/agents/ethics.json"
FIXTURE = ROOT / "tests/agent_fixtures/ethics.json"


def seed(store, case):
    if case["study_type"] == "lab":
        project, version = lab_demo.prepare(store)
        if "welfare_wording" in case:
            design = {**version["design"], **case["welfare_wording"]}
            amendment = {**version, "version": 2, "parent": version["fingerprint"], "design": design,
                         "reason": "Fixture researcher recorded the welfare plan."}
            amendment.pop("fingerprint")
            amendment["fingerprint"] = experiment_design._hash(amendment)
            project["experiment_design"].update(revision=1, versions=[version, amendment])
            write_json(lifecycle.project_dir(store, project["id"]) / "project.json", project)
        return project
    project = lifecycle.create(store, "Is an admission marker associated with transfer?", study_types.CLINICAL)
    fields = {**dict.fromkeys(lifecycle.FIELDS, ""), "population": "Adults", "exposure": "Admission marker",
              "comparison": "Marker in range", "outcomes": "Critical care transfer", "time_frame": "Seven days"}
    project = lifecycle.confirm(store, project["id"], {"fields": fields, "query": "admission marker"})
    state = clinical_design.state(store, project)
    clinical_design.save(store, project["id"], {"protocol": {**PROTOCOL, "ethics_committee": PRIVATE},
        "revision": state["revision"], "review_id": state["review_id"], "question_fingerprint": state["question_fingerprint"]},
        locking=True)
    return lifecycle.load(store, project["id"])


class Replay:
    def __init__(self, fixture):
        self.fixture = fixture
        self.calls = 0

    def __call__(self, method, url, payload, timeout):
        if method != "POST" or payload["store"] is not False or PRIVATE in json.dumps(payload):
            raise AssertionError("Unexpected provider traffic or private institutional material.")
        def call(name, args, identifier, note):
            return {"type": "function_call", "call_id": identifier, "name": name,
                    "arguments": json.dumps({**args, "step_note": note})}
        self.calls += 1
        if self.calls == 1:
            output = [call("ethics_checklist", {}, "call_ethics", "Check the saved reporting and ethics fields.")]
        elif self.calls == 2:
            output = [call("propose", {"kind": "ethics_text", "payload": {"field": field, "text": wording}, "receipts": ["r1"]},
                           "call_draft_" + field, "Draft missing wording for researcher review.") for field, wording in self.fixture["proposals"]]
        elif self.calls == 3:
            ids = []
            for part in payload["input"]:
                if part.get("type") == "function_call_output":
                    result = json.loads(unescape(part["output"].splitlines()[1]))
                    if result.get("tool") == "propose":
                        ids.append(result["result"]["id"])
            report = {"headline": "Review the reporting and ethics checklist.", "priorities": self.fixture["priorities"],
                      "clarifications": self.fixture["clarifications"],
                      "receipts": ["r1"], "proposals": ids}
            output = [{"type": "message", "content": [{"type": "output_text", "text": json.dumps(report)}]}]
        else:
            raise AssertionError("The recorded ethics transcript was exhausted.")
        return {"status": "completed", "model": "gpt-4.1-mini", "output": output,
                "usage": {"input_tokens": 850, "output_tokens": 180}}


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
            "EVOLAB_AI_PROVIDER": "openai", "EVOLAB_AI_CALLS_PER_MINUTE_PER_USER": "60"}, clear=True)
        with tempfile.TemporaryDirectory() as tmp, config:
            store = Store(tmp)
            project = seed(store, case)
            identifier = project["id"]
            before = project_agent.notebook(store, project)
            spec = replace(ethics.make_spec(), max_usd=min(.25, remaining))
            with ai_gateway.scope(store.root, identifier, "fixture-evaluator", purposes={runtime.PURPOSE}):
                run = runtime.run_agent(spec, "Review ethics and reporting for the saved study.", {},
                                        project=identifier, user="fixture-evaluator", store=store,
                                        transport=None if live else Replay(scripts[case["case"]]))
            cards = proposals.list_proposals(store, identifier)
            fields = {card["payload"]["field"] for card in cards}
            checks = [r["value"] for r in run["receipts"] if r["tool"] == "ethics_checklist"]
            questions = {q["field"] for q in (run["output"] or {}).get("clarifications", [])}
            passed = (run["status"] == "done" and checks and checks[-1]["framework"] == case["framework"]
                      and fields == set(case["missing"]) and len(cards) == len(fields)
                      and questions == set(case.get("clarify", []))
                      and all(card["status"] == "pending" for card in cards)
                      and before == project_agent.notebook(store, project) and lifecycle.load(store, identifier) == project)
            records.append({"case": "ethics-" + case["case"], "passed": bool(passed), "run": run,
                            "metrics": {"framework": case["framework"], "pending_drafts": len(cards),
                                        "expected_drafts": len(case["missing"]), "clarifications": len(questions)}})
            remaining -= run["tree_cost_usd"]
    return records
