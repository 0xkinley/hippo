"""Score both pre-lock reviewers independently against the same five planted design flaws."""
from contextlib import nullcontext
from dataclasses import replace
import json
import math
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab import ai_gateway, clinical_design, experiment_design, lifecycle, study_types
from evolab.agents import design_review, runtime
from evolab.storage import Store, write_json

REPLAY_ENV = {"EVOLAB_AI_PROVIDER": "openai", "EVOLAB_AI_MODEL_FAST": "gpt-4.1-mini",
              "EVOLAB_AI_MODEL_STRONG": "gpt-4.1", "EVOLAB_AI_CALLS_PER_MINUTE_PER_USER": "60"}


def corpus():
    return (json.loads((ROOT / "evals/agents/design-flaws.json").read_text()),
            json.loads((ROOT / "tests/agent_fixtures/design-reviews.json").read_text()))


def lab_design():
    design = {**dict.fromkeys(experiment_design.TEXT_FIELDS, ""),
              "title": "Cardiac assessment", "question": "How does exposure affect final cardiac function?",
              "primary_outcome": "Left ventricular ejection fraction", "species": "mouse",
              "strain": "CF-1", "sex": "male", "age": "Adult", "experimental_unit": "Individual animal",
              "blinding": "Outcome readers are blinded using coded recordings.",
              "randomisation": "A computer allocates individual mice within each cage.",
              "exclusions": "Exclude unusable recordings using criteria specified before unmasking.",
              "reference_control": "Matched vehicle control", "humane_endpoints": "Reviewed by the animal care team.",
              "layout": "two_group", "time_points": ["Day 10"], "secondary_outcomes": [],
              "assays": {"Left ventricular ejection fraction": "continuous"},
              "arms": [experiment_design._arm("Control"), experiment_design._arm("Doxorubicin", "Doxorubicin")],
              "alpha": .05, "n_per_group": 8, "power": None, "sample_size_source": "",
              "pmids": [], "source_records": [], "gap": {}}
    design["arms"][1]["cumulative_dose_mg_kg"] = 10
    return design


def seed(store, case):
    if case["kind"] == "lab":
        design = {**lab_design(), **case["edits"]}
        project = lifecycle.create(store, design["question"])
        project["experiment_design"] = {**experiment_design._initial(), "revision": 1,
                                        "draft": experiment_design._annotate(design)}
        write_json(lifecycle.project_dir(store, project["id"]) / "project.json", project)
    else:
        project = lifecycle.create(store, "Does an admission marker predict critical care transfer?", study_types.CLINICAL)
        protocol = {**dict.fromkeys(clinical_design.FIELDS, ""),
                    "inclusion": "All eligible adults at the index admission.",
                    "exclusion": "Charts with no documented index admission time.",
                    "exposure": "Admission marker above the local reference range.",
                    "comparison": "Admission marker in the reference range.",
                    "outcome": "Transfer to critical care during the index admission.",
                    "outcome_window": "From admission until transfer or discharge.",
                    "confounders": "Age and illness severity at the index admission.",
                    "missing_data": "Summarise missing baseline markers by group and apply a prespecified sensitivity analysis.",
                    "primary_analysis": "Adjusted logistic regression.",
                    "ethics_status": "pending", "consent_status": "pending", **case["edits"]}
        state = clinical_design.state(store, project)
        clinical_design.save(store, project["id"], {"protocol": protocol, "revision": 0,
                             "review_id": state["review_id"], "question_fingerprint": state["question_fingerprint"]})
    return lifecycle.load(store, project["id"])


class Replay:
    def __init__(self, spec, output):
        calls = [{"type": "function_call", "name": name, "call_id": "call_" + str(i),
                  "arguments": json.dumps({"step_note": note})}
                 for i, (name, note) in enumerate(zip(spec.tools, ("Inspect the saved plan.", "Check verified power inputs.")), 1)]
        message = {"type": "message", "content": [{"type": "output_text", "text": json.dumps(output)}]}
        self.steps = iter([[call] for call in calls] + [[message]])
        self.requests = []

    def __call__(self, method, url, payload, timeout):
        if method != "POST" or payload["store"] is not False:
            raise AssertionError("Expected a stateless gateway request.")
        self.requests.append(payload)
        return {"status": "completed", "model": payload["model"], "output": next(self.steps),
                "usage": {"input_tokens": 600, "output_tokens": 120}}


def report(spec, issue, *, headline=None):
    receipts = ["r1"]
    output = {"headline": headline or issue["observation"], "issues": [issue], "receipts": receipts}
    if spec.name == design_review.STAT_NAME:
        receipts.append("r2")
        output.update(power_status="insufficient", sensitivity=[], reductions=[])
    return output


def replay_output(spec, record):
    issue = {**record[spec.name], "severity": "high", "field": record["field"],
             "quote": record["quote"], "receipts": ["r1"]}
    return report(spec, issue)


def run(store, project, spec, send):
    with ai_gateway.scope(store.root, project["id"], "fixture-evaluator", purposes={runtime.PURPOSE}):
        return runtime.run_agent(spec, "Review the saved study plan before lock.", {"page": "design"},
                                 project=project["id"], store=store, user="fixture-evaluator", transport=send)


def run_cases(*, live=False, budget=2.0, case_results=None):
    if not math.isfinite(budget) or not 0 < budget <= 2:
        raise ValueError("Choose a finite evaluation budget above zero and at most two US dollars.")
    if live and os.environ.get("CI", "").lower() not in ("", "0", "false"):
        raise ValueError("CI runs with recorded replies.")
    cases, fixtures = corpus()
    results = [] if case_results is None else case_results
    remaining = budget
    for case in cases:
        for spec in (design_review.STATISTICIAN, design_review.ADVOCATE):
            with TemporaryDirectory() as folder, nullcontext() if live else patch.dict(os.environ, REPLAY_ENV, clear=True):
                store = Store(folder)
                project = seed(store, case)
                output = replay_output(spec, fixtures[case["case"]])
                child = run(store, project, replace(spec, max_usd=min(spec.max_usd, remaining)),
                            None if live else Replay(spec, output))
            remaining = max(0, remaining - child["tree_cost_usd"])
            issues = (child["output"] or {}).get("issues", [])
            expected = set(case["expected_high"])
            detected = sorted({item["code"] for item in issues} & expected)
            false_high = sorted({item["code"] for item in issues if item["severity"] == "high"} - expected)
            results.append({"case": spec.name + "-" + case["case"], "passed": child["status"] == "done" and bool(detected) and not false_high,
                            "run": child, "metrics": {"expected": sorted(expected), "detected": detected, "false_high": false_high}})
    return results


if __name__ == "__main__":
    for result in run_cases():
        print(result["case"], result["passed"], result["metrics"])
        if not result["passed"]:
            raise SystemExit(result["run"]["reason"])
