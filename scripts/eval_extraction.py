"""Score independent public EF readings against the frozen researcher transcriptions."""
from contextlib import ExitStack
from copy import deepcopy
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

from evolab import ai_gateway, dox_ef_model, lifecycle
from evolab.agents import evo, extraction, runtime
from evolab.storage import Store, write_json

OUTCOME = "Left ventricular ejection fraction"
NUMERIC = {"control_mean":"control", "treated_mean":"treated", "control_spread":"control_sem",
           "treated_spread":"treated_sem", "control_n":"n_control", "treated_n":"n_treated",
           "dose":"dose", "treated_timepoint":"day"}
# Each replacement occurs after the Extractor spoke, before comparing the independent
# Verifier's recorded reading. No injected answer is ever passed to the Verifier.
WRONG_CELL = {"treated_unit":"dose_unit", "control_timepoint":"control_spread",
              "control_n":"treated_mean", "treated_spread":"control_spread",
              "control_mean":"treated_mean", "treated_mean":"control_mean", "dose":"treated_spread"}
WRONG_LABEL = {"treated_spread_type":"SD", "control_unit":"fraction", "treated_time_unit":"weeks"}

def corpus():
    def read(name):
        return json.loads((ROOT / name).read_text())["visits"]
    return (read("evals/agents/extraction-sources.json"), read("tests/agent_fixtures/extraction.json"))

def _wire(item):
    return {"status":"completed", "model":"gpt-4.1-mini", "output":[item],
            "usage":{"input_tokens": 500, "output_tokens": 100}}

def _call(tool_name, note, **args):
    return _wire({"type":"function_call", "name": tool_name,
                  "arguments":json.dumps({"step_note":note, **args})})

def _final(value):
    return _wire({"type":"message", "content":[{"type":"output_text", "text": json.dumps(value)}]})

class Replay:
    def __init__(self, record):
        def reading(role):
            fields = {key: dict(zip(("value", "location", "quote"), triple))
                      for key, triple in record[role].items()}
            # Readers get only their own tool results. The extractor discovers the
            # result page through the abstract index; the verifier gets its blind address.
            source_receipt = "r3" if role == "extractor" else "r2"
            final = {"measurements":[{"pmid":record["pmid"], "outcome":OUTCOME, "fields":fields}], "receipts":["r1",source_receipt]}
            return [_call("extraction_targets", "Reading eligible planned outcomes.", offset=0), _final(final)]

        self.replies = iter([_call("call_subagent", "Requesting two independent readings.",
                                   name="extractor", goal="Read the included outcomes."),
                             *reading("extractor"), *reading("verifier"), _final({"ready_for_synthesis":True}),
                             _final({"headline":"Public measurements reviewed.", "findings":[{"agent":"extractor",
                                     "text":"Independent source review is available.", "receipts":["r1"]}],
                                     "conflicts":[], "proposals":[], "next_action":"Check the source locations."})])
        self.requests = []

    def __call__(self, method, url, payload, timeout):
        self.requests.append(payload)
        if method != "POST" or payload["store"] is not False:
            raise AssertionError("Expected a stateless gateway request.")
        try:
            return {**next(self.replies), "model":payload["model"]}
        except StopIteration:
            raise AssertionError("Unexpected extra extraction evaluation call.") from None

def run_visit(store, source, *, send, budget):
    project = lifecycle.create(store, "Measure left ventricular ejection fraction in mice.")
    project["question_structured"] = {"outcomes":OUTCOME}
    write_json(lifecycle.project_dir(store, project["id"]) / "project.json", project)
    paper = {"pmid":source["pmid"], "digest":"public-table-revision", "title":"Published ejection fraction"}
    section = {"location":source["locator"], "text":"", "cells":[
        {"location":label, "text":value or "Unreported"} for label, value in source["cells"]]}
    with ExitStack() as stack:
        if send is not None:
            stack.enter_context(patch.dict(os.environ, {"EVOLAB_AI_CALLS_PER_MINUTE_PER_USER":"100",
                                                       "EVOLAB_AI_MODEL_STRONG":"gpt-4.1"}))
        stack.enter_context(patch.object(extraction.know_job, "included_sources", return_value=[paper]))
        stack.enter_context(patch.object(extraction.literature, "read_abstract", return_value={"text":"Public EF table available."}))
        stack.enter_context(patch.object(extraction.literature, "article_sections", return_value=("PMC123", [section])))
        stack.enter_context(ai_gateway.scope(store.root, project["id"], "fixture-evaluator",
                                             literature_search=True, purposes={evo.PURPOSE}))
        run = runtime.run_agent(replace(evo.EVO, max_usd=min(budget, evo.EVO.max_usd)), "Check the published group measurements.",
                                {"page":"know"}, store=store, project=project["id"], user="fixture-evaluator",
                                subagents=evo.SPECIALISTS, transport=send)
        children = [runtime.load_run(store, project["id"], key) for key in run["children"]]
        state = extraction.review(store, project)
    return run, children, state, project

def score(gold, first):
    correct = total = 0
    rows = (first.get("output") or {}).get("measurements", [])
    for field, key in NUMERIC.items():
        if key not in gold:
            continue
        total += 1
        if len(rows) == 1:
            try:
                actual = float(rows[0]["fields"][field]["value"])
            except (TypeError, ValueError):
                continue
            if actual == gold[key]:
                correct += 1
    return correct, total

def planted(first, second):
    caught, false_verified = 0, 0
    valid = bool(extraction.pair_result(first, second)["verified"])
    for field in [*WRONG_CELL, *WRONG_LABEL]:
        altered = deepcopy(first)
        fields = altered["output"]["measurements"][0]["fields"]
        original = fields[field]["value"]
        if field in WRONG_CELL:
            # Plausible wrong value WITH its genuine supporting cell and location.
            # Verbatim quote validation alone cannot catch a swapped arm or field.
            fields[field] = deepcopy(fields[WRONG_CELL[field]])
        else:
            fields[field]["value"] = WRONG_LABEL[field]
        result = extraction.pair_result(altered, second)
        if original != fields[field]["value"] and valid and any(c["field"] in (field, "contrast") for c in result["cards"]):
            caught += 1
        if result["verified"]:
            false_verified += 1
    return caught, false_verified

def run_cases(*, live=False, budget=2.0, case_results=None):
    if not math.isfinite(budget) or not 0 < budget <= 2:
        raise ValueError("Choose a finite evaluation budget above zero and at most two US dollars.")
    if live and os.environ.get("CI", "").lower() not in {"", "0", "false"}:
        raise ValueError("CI runs with recorded replies.")
    gold = [*dox_ef_model.training_data(), *json.loads((dox_ef_model.DATA / "dox_ef_validation.json").read_text())]
    sources, records = corpus()
    if len(sources) != len(records) or len(gold) != len(records):
        raise ValueError("The frozen corpus and current EF transcriptions cover different visits.")
    result = [] if case_results is None else case_results
    remaining = budget
    for source, record, truth in zip(sources, records, gold):
        if (source["study"], source["locator"], source["case"]) != (truth["study"], truth["locator"], record["case"]):
            raise ValueError("The frozen visit and scored researcher transcription do not match.")
        with ExitStack() as stack:
            if not live:
                stack.enter_context(patch.dict(os.environ, {"EVOLAB_AI_PROVIDER":"openai",
                                           "EVOLAB_AI_MODEL_FAST":"gpt-4.1-mini"}, clear=True))
            store = Store(stack.enter_context(TemporaryDirectory()))
            run, children, state, _ = run_visit(store, source, send=None if live else Replay(record), budget=max(0, remaining))
        remaining -= run["tree_cost_usd"]
        first = next((r for r in children if r["name"] == "extractor"), {})
        second = next((r for r in children if r["name"] == "verifier"), {})
        correct, total = score(truth, first)
        paired = run["status"] == "done" and first.get("status") == second.get("status") == "done"
        complete = all(key in truth for key in NUMERIC.values())
        passed = paired and correct / total >= .9 and bool(state["verified"]) == complete
        metrics = {"fields_correct":correct, "fields_scored":total, "complete_contrast":complete}
        if not result:
            catches, false = planted(first, second) if paired and first["output"]["measurements"] else (0, 0)
            metrics.update(planted=len(WRONG_CELL) + len(WRONG_LABEL), wrong_cells=len(WRONG_CELL),
                           caught=catches, false_verified=false)
            passed = passed and catches >= 8 and false / metrics["planted"] <= .05
        result.append({"case":source["case"], "passed":passed, "run":run, "metrics":metrics})
    return result

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--budget", type=float, default=2.0)
    options = parser.parse_args()
    results = run_cases(live=options.live, budget=options.budget)
    for item in results:
        print(item["case"], item["passed"], item["metrics"])
    sys.exit(0 if all(item["passed"] for item in results) else 1)
