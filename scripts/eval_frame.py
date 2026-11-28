"""Evaluate Frame on three saved demo projects and a frozen source corpus."""

import argparse
from collections import defaultdict
from contextlib import ExitStack
from copy import deepcopy
import json
import math
import os
from pathlib import Path
from time import monotonic, sleep
from unittest.mock import patch
from urllib.parse import urlsplit
from xml.etree import ElementTree

from evolab import (
    ai_gateway, brief_design, brief_jobs, clinical_design, datasources, design_workflow, egress,
    experiment_design, frame, frame_jobs, journey, know_job, lifecycle, literature_http, openai_review, screening,
    study_brief,
)
from evolab.agents import brief_writer, frame_check, novelty, runtime, validation
from evolab.storage import Store, utc_now, write_json
from scripts.eval_meter import LiveMeter
from scripts.eval_novelty import Corpus

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "evals/agents/frame-corpus.json"
USER = "frame-benchmark"
GAP_TARGET = 8
TIME_TARGET = 600
BRIEF_SLOTS = brief_writer.THREE_SLOTS
BRIEF_TARGET = len(BRIEF_SLOTS)


class FrozenSources(Corpus):
    """Serve the reference Methods and attributed Results without external literature calls."""

    def __init__(self, papers, results):
        super().__init__(papers)
        self.results = results
        for paper in papers:
            self.terms[paper["pmid"]].update(self.words(results.get(paper["key"], "")))

    def read(self, url, **kwargs):
        data = super().read(url, **kwargs)
        path = urlsplit(url).path
        if not path.endswith("fullTextXML"):
            return data
        paper = self.pmc[path.split("/")[-2]]
        if result := self.results.get(paper["key"]):
            article = ElementTree.fromstring(data)
            section = ElementTree.SubElement(article.find("body"), "sec")
            ElementTree.SubElement(section, "title").text = "Results"
            ElementTree.SubElement(section, "p").text = result
            return ElementTree.tostring(article)
        return data


def _reply(payload, *, calls=(), final=None):
    if payload.get("store") is not False:
        raise AssertionError("Evaluation provider calls must be stateless.")
    output = [{"type": "function_call", "name": name, "call_id": f"call_{name}_{index}",
               "arguments": json.dumps({"step_note": "Read the relevant saved evidence.", **args})}
              for index, (name, args) in enumerate(calls)]
    if final is not None:
        output.append({"type": "message", "content": [{"type": "output_text", "text": json.dumps(final)}]})
    return {"status": "completed", "model": payload["model"], "output": output,
            "usage": {"input_tokens": 400, "output_tokens": 125}}


def _gap_replay(case):
    """Replay the appraisal; normal Frame preparation and tools find the evidence."""

    def send(method, url, payload, timeout):
        schema = payload["text"]["format"]["schema"]["properties"]
        if "ready_for_synthesis" in schema:
            return _reply(payload, final={"ready_for_synthesis": True})
        criteria = ["interesting", "relevant"]
        if case["project"] == "population":
            criteria.append("equity")
        return _reply(payload, final={"appraisal": [
            {"criterion": key, "rating": "unknown", "reason": "What further evidence would settle this?",
             "quote": "", "receipts": ["r1"]} for key in criteria], "why_untested": [], "receipts": ["r1"]})

    return send


def _brief_replay(case, demo):
    def send(method, url, payload, timeout):
        if any(row.get("name") == brief_writer.INPUT for row in payload.get("tools", ())):
            return _reply(payload, calls=((brief_writer.INPUT, {}),))
        variants = {}
        for slot, outcome in zip(BRIEF_SLOTS, demo["outcomes"], strict=True):
            hypothesis = ("lower" if slot == "first" else "different") if case["project"] == "cardio" else "associated"
            variants[slot] = {
                "title": f"Study of {outcome}", "route": demo["route"],
                "hypothesis": hypothesis,
                "primary_outcome": {"name": outcome, "definition": f"The prespecified value of {outcome}.",
                                    "measurement": "Use the same documented assessment in each group.",
                                    "timing": case["fields"]["time_frame"]},
                "secondary_outcomes": [], "what_it_can_show": "Compare outcomes between the defined groups.",
                "prior_refs": ["A"] if case["project"] == "cardio" else [],
                "known_pitfalls": [], "data_or_resources_needed": ["Comparable exposure and outcome definitions"],
                "approvals": [], "why_this_brief": "The primary outcome addresses a different part of the question.",
            }
        return _reply(payload, final={"receipts": ["r1"], "variants": variants})
    return send


def _seed(store, demo, papers, case):
    project = lifecycle.create(store, demo["question"], demo["study_type"])
    fields = {key: case["fields"].get(key, "") for key in lifecycle.FIELDS}
    project = lifecycle.confirm(store, project["id"], {"fields": fields, "query": fields["exposure"]})
    folder = lifecycle.evidence_dir(store, project)
    review = store.root / "review-plans" / project["review_id"]
    records = []
    decisions = {}
    for paper in papers:
        pmid = paper["pmid"]
        record = {"pmid": pmid, "digest": journey._hash(paper), "title": paper["title"], "author": "",
                  "journal": "", "date": "", "abstract": []}
        records.append(record)
        decisions[pmid] = {"status": "included", "reason": "Frozen public Methods source for this benchmark.",
                           "digest": record["digest"], "by": openai_review.by("fixture-screen"), "producer": "EvoLab screening",
                           "version": screening.VERSION, "design": "benchmark literature"}
    write_json(review / "pubmed.json", {"query": project["query"], "searched_at": utc_now(),
                                       "translation": project["query"], "records": records})
    write_json(review / "screening.json", {"query": project["query"], "decisions": decisions})
    write_json(folder / "evidence.json", {"rows": [
        {**record, "abstract": "", "findings": [], "key_numbers": [], "species": case["fields"].get("species", "human"),
         "confidence": "low", "status": "extracted", "producer": "EvoLab extraction",
         "by": openai_review.by("fixture-extraction")} for record in records]})
    write_json(folder / "know-job.json", {**know_job.IDLE, "status": "done", "step": "Complete", "total": len(records),
                                        "screening_version": screening.VERSION, "review_id": project["review_id"]})
    if "catalog_id" in demo:
        dataset = datasources.BY_ID[demo["catalog_id"]]
        write_json(folder / "know-sources.json", {"openml": {"terms": project["question"], "searched_at": utc_now(),
                                                           "matches": [dataset]}})
    return lifecycle.update_stage(store, project["id"], "know", {"status": "done", "summary": "Frozen evidence map ready."})


def _shortlist(store, project, action, **fields):
    state = frame.state(store, lifecycle.load(store, project["id"]))
    return frame.apply(store, project["id"], {"revision": state["revision"], "action": action, **fields})


def _apply(store, project, action, **fields):
    state = study_brief.state(store, lifecycle.load(store, project["id"]))
    return study_brief.apply(store, project["id"], {"revision": state["revision"], "action": action, **fields})


def _checks(store, project, cases, live):
    refs, rows = {}, []
    for case in cases:
        fields = case["fields"]
        title = f"{fields['outcomes']} in the {fields['exposure']} comparison"
        state = _shortlist(store, project, "idea", title=title, fields=fields)
        refs[case["id"]] = state["pins"][-1]["ref"]
    for case in cases:
        ref = refs[case["id"]]
        started = monotonic()
        project = lifecycle.load(store, project["id"])
        context = frame.context(store, project, ref)
        with ai_gateway.scope(store.root, project["id"], USER, purposes={runtime.PURPOSE}, literature_search=True):
            report = frame_check.run(store, project, context, "check", user=USER,
                                     transport=None if live else _gap_replay(case))
        saved = frame_jobs._store_result(store, project["id"], "check", ref, context["inputs_fingerprint"], report)
        state = frame_jobs.view(store, project)
        result = state["checks"].get(ref, {})
        status, verdict = result.get("status", "missing"), result.get("verdict")
        rows.append({"case": case["id"], "expected": case["label"], "actual": verdict, "status": status,
                     "passed": saved and status == "done" and verdict == case["label"],
                     "run_id": report["run_id"], "expected_reason": case["reason"],
                     "verdict_receipts": result.get("verdict_receipts", []),
                     "seconds": round(monotonic() - started, 3)})
    return refs, rows


def _brief_job(store, project, transport):
    with patch.object(brief_jobs, "BRIEF_SEND", transport):
        with ai_gateway.scope(store.root, project["id"], USER, purposes={runtime.PURPOSE}):
            state = study_brief.state(store, project)
            result = brief_jobs.start(store, project["id"], USER, {
                "revision": state["revision"], "target_count": BRIEF_TARGET})
        while result["job"]["status"] == "running":
            sleep(.05)
            result = brief_jobs.view(store, lifecycle.load(store, project["id"]))
    return result


def _writer_receipt(states, run):
    binding = states["based_on"]
    if not binding or run.get("status") != "done" or not run.get("finished") or run.get("name") != brief_writer.SPEC.name:
        return None
    launch = run.get("launch") or {}
    job = states["job"]
    if (job["status"] != "done" or launch.get("job") != job["id"] or launch.get("brief_binding") != binding
            or launch.get("brief_target_count") != BRIEF_TARGET):
        return None
    receipts = {receipt["id"]: receipt for receipt in run.get("receipts", [])}
    ids = (run.get("output") or {}).get("receipts", [])
    if len(ids) != 1 or not (receipt := receipts.get(ids[0])) or receipt["tool"] != brief_writer.INPUT:
        return None
    digest = runtime._fingerprint(receipt["value"])
    if any(step["status"] == "done" and step["tool"] == brief_writer.INPUT and step["receipt_id"] == receipt["id"]
           and step["result_digest"] == digest for step in run["steps"]):
        return receipt
    return None


def _route_outcomes(variants):
    return [(item["route"], novelty._canonical("outcome", item["primary_outcome"]["name"])) for item in variants]


def _quality(project, states, run):
    options = states["variants"]
    variants = [option["brief"] for option in options]
    pairs = _route_outcomes(variants)
    attributed = {item["by"] for item in options}
    authored_here = (all(item["based_on"] == states["based_on"] for item in options)
                     and len({item["id"] for item in options}) == len(options)
                     and run.get("model") and attributed == {openai_review.by(run["model"])})
    traceable = False
    receipt = _writer_receipt(states, run) if authored_here else None
    raw = (run.get("output") or {}).get("variants")
    recorded = [raw[key] for key in BRIEF_SLOTS] if isinstance(raw, dict) and set(raw) == set(BRIEF_SLOTS) else []
    if receipt and pairs == _route_outcomes(recorded):
        try:
            value = receipt["value"]
            publications = brief_writer._publications(states)
            sources = [{"alias": alias, "quote": item["quote"]} for alias, item in publications.items()]
            if sources != value["sources"]:
                raise ValueError("The cited publication excerpts do not match the saved Frame evidence.")
            validation.check_numbers(run["output"], [receipt], require_computed_counts=False)
            expected = brief_writer._materialize(run["output"], value["study_type"], publications, value["datasets"],
                                                 value["lens"], value["fields"], exact_three=True)
            expected = study_brief.validate_suggestions(project, expected, states["receipts"])
            verified = study_brief.validate_suggestions(project, variants, states["receipts"])
        except ValueError:
            pass
        else:
            # Challenge risks come from Frame, alongside the fields drafted by the writer.
            traceable = all({**saved, "risks": []} == proposal for saved, proposal in zip(verified, expected, strict=True))
    return {"three_distinct": len(variants) == len(set(pairs)) == BRIEF_TARGET, "alternatives": len(variants),
            "routes_and_outcomes": pairs, "traceable": traceable, "by": sorted(attributed),
            "writer_input_receipt": receipt["id"] if receipt else None}


def _cardio_repeat(store, project, brief, paper):
    """Challenge the same overlap check with the frozen published comparison and signed changed design."""
    basis = brief["fingerprint"]
    project = lifecycle.load(store, project["id"])
    draft = design_workflow.brief_candidate(store, project, basis)
    folder, rows = design_workflow.current_evidence(store, project)
    matrix = design_workflow.design_context(folder, rows, full_text_folder=lifecycle.evidence_dir(store, project))
    proposed = experiment_design.propose(store, project["id"], {"revision": 0, "plan_id": None},
                                         matrix, rows, brief=brief)
    locked = design_workflow.save_design(store, project, {"revision": proposed["revision"], "design": proposed["draft"]},
                                         True)["versions"][-1]
    project = lifecycle.load(store, project["id"])
    priors = brief_design.published_comparisons(store, project, brief)
    control = deepcopy(draft)
    positive_source = paper["reported"]
    control.update({key: positive_source[key] for key in ("species", "strain", "sex", "age")})
    control.update(primary_outcome=positive_source["outcome"], time_points=[positive_source["timing"]])
    control["arms"][0].update(name=positive_source["comparator"], intervention=positive_source["comparator"])
    control["arms"][1].update(intervention=positive_source["exposure"], coexposure=positive_source["coexposure"],
                              cumulative_dose_mg_kg=float(positive_source["dose"].split()[3]))
    planned = {"brief": {"question": {"population": ""}}}
    # The fixture has the complete known repeat, including details that may be outside
    # the selected gap question. Require the actual gap check to verify this publication
    # independently, then challenge the overlap rule with its frozen Methods as a control.
    source = {"pmid": paper["pmid"], "label": paper["title"], "fields": {
        **positive_source, "dose": positive_source["dose"].removeprefix("cumulative dose of ")}}
    detected = design_workflow._published_design_overlap(control, [], {}, prior=[source], brief=planned)
    revised = (design_workflow._published_design_overlap(locked["design"], [], {}, prior=[source], brief=brief)
               or design_workflow.brief_overlap(store, project, locked["design"], basis))
    retrieved = any(item["pmid"] == paper["pmid"] for item in priors)
    verified = journey.design_versions(project)[-1]["fingerprint"] == locked["fingerprint"]
    return {"expected_pmid": paper["pmid"], "positive_control": (detected or {}).get("pmid"),
            "same_publication_verified_in_frame": retrieved,
            "locked_design_overlap": (revised or {}).get("pmid"), "locked_design_fingerprint": locked["fingerprint"],
            "passed": bool(verified and retrieved and detected and detected["pmid"] == paper["pmid"] and not revised)}


def _draft_and_lock(store, project, demo, case, ref, paper, live):
    started = monotonic()
    _shortlist(store, project, "choose", ref=ref)
    project = lifecycle.load(store, project["id"])
    states = _brief_job(store, project, None if live else _brief_replay(case, demo))
    feed = sorted((lifecycle.project_dir(store, project["id"]) / "agents").glob("*.json"))
    # Resolve the agent run by its immutable background request ID.
    run = next((row for path in feed if (row := json.loads(path.read_text())).get("launch", {}).get("job")
                == states["job"].get("id")), {})
    quality = _quality(project, states, run)
    result = {"draft_status": states["job"]["status"], "run_id": run.get("id"), **quality,
              "locked": False, "seconds_to_locked_brief": None}
    choices = [item for item in states["variants"] if item["brief"]["route"] == demo["route"]]
    if not choices:
        return result
    draft = _apply(store, project, "start", variant_id=choices[0]["id"])["draft"]["brief"]
    draft["question"].update(demo["planned_changes"])
    draft["primary_outcome"]["timing"] = demo["primary_timing"]
    draft["smallest_meaningful_difference"]["unknown"] = True
    if case["project"] == "cardio":
        receipt = next((item for item in states["receipts"] if item.get("source") == "PMID " + paper["pmid"]
                        and item.get("quote") and "ejection fraction" in item["quote"].casefold()), None)
        if receipt and not any(item["source"] == receipt["source"] for item in draft["prior_evidence"]):
            draft["prior_evidence"] = [*draft["prior_evidence"], {k: receipt[k] for k in ("source", "quote")}]
    _apply(store, project, "edit", brief=draft)
    locked = _apply(store, project, "lock", confirm=True,
                    proceed_reason="Use the earlier report as context for a female follow-up after recovery."
                    if case["project"] == "cardio" else "")
    brief = locked["active"]
    current = lifecycle.load(store, project["id"])
    result.update(locked=bool(brief and journey.handoff(store, current, "frame")["ready"]),
                  seconds_to_locked_brief=round(monotonic() - started, 3))
    if case["project"] == "cardio" and brief:
        result["repetition_check"] = _cardio_repeat(store, current, brief, paper)
        result["researcher_changes"] = demo["planned_changes"]
    if case["project"] == "chart" and brief:
        state = clinical_design.state(store, current)
        prefill = state["brief_prefill"]["fields"]
        result["chart_handoff"] = {
            "bound": state["brief"]["fingerprint"] == brief["fingerprint"],
            "outcome": prefill["outcome"].partition("\n")[0], "outcome_window": prefill["outcome_window"],
            "approval_unfilled": not prefill.get("ethics_approval") and not prefill.get("consent_waiver"),
        }
    if case["project"] == "population":
        result["catalog_reference"] = any(f"OpenML #{demo['catalog_id']}" in item for item in draft["data_or_resources_needed"])
    return result


def evaluate(directory, *, live=False, budget=2.0):
    if not math.isfinite(budget) or not 0 < budget <= 2:
        raise ValueError("Choose a benchmark budget above zero and at most USD 2.")
    if live and os.environ.get("CI", "").lower() not in ("", "0", "false"):
        raise ValueError("CI uses recorded evaluation replies.")
    directory = Path(directory).resolve()
    if ".evolab" in directory.parts or directory.exists() and any(directory.iterdir()):
        raise ValueError("Use a new, empty directory outside the real workspace.")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    store = Store(directory / "workspace")
    benchmark = json.loads(FIXTURE.read_text())
    reference = json.loads(FIXTURE.with_name(benchmark["reference_corpus"]).read_text())
    papers = {paper["key"]: paper for paper in reference["papers"]}
    corpus = FrozenSources(list(papers.values()), benchmark["results"])
    cases = defaultdict(list)
    for case in benchmark["cases"]:
        cases[case["project"]].append(case)
    score = {"mode": "live model with frozen literature" if live else "replay with frozen literature",
             "brief_target": BRIEF_TARGET,
             "label_provenance": benchmark["label_provenance"], "scope": benchmark["scope"],
             "workspace": str(store.root), "projects": {}, "gap_checks": [], "started_at": utc_now(),
             "timing_basis": "Automated choice through locking, plus the chosen-case gap check for inclusive Frame time. Prior Know review and other options are excluded."}
    with ExitStack() as stack:
        config = {"EVOLAB_AI_PROVIDER": "openai", "EVOLAB_AI_MODEL_FAST": "gpt-4.1-mini",
                  "EVOLAB_AI_MODEL_STRONG": "gpt-4.1", "EVOLAB_AI_CALLS_PER_MINUTE_PER_USER": "120"}
        stack.enter_context(patch.dict(os.environ, config, clear=not live))
        stack.enter_context(patch.object(literature_http, "read", side_effect=corpus.read))
        if live:
            meter = stack.enter_context(LiveMeter(budget, directory))
        else:
            def no_network(*args, **kwargs):
                raise AssertionError("Replay must not contact a provider or literature service.")
            stack.enter_context(patch.object(egress, "open", side_effect=no_network))
            stack.enter_context(patch.object(ai_gateway, "_transport", side_effect=no_network))
        for key, demo in benchmark["projects"].items():
            print(f"Frame benchmark: {key}", flush=True)
            batch = cases[key]
            chosen = next(row for row in batch if row["id"] == demo["case_for_brief"])
            project = _seed(store, demo, [papers[name] for name in sorted({row["source"] for row in batch})], chosen)
            if frame.state(store, project)["lens"] != demo["lens"]:
                _shortlist(store, project, "lens", lens=demo["lens"])
            refs, rows = _checks(store, project, batch, live)
            score["gap_checks"].extend(rows)
            result = {"id": project["id"]}
            try:
                result.update(_draft_and_lock(store, project, demo, chosen, refs[chosen["id"]], papers[chosen["source"]], live))
            except (ValueError, KeyError, OSError, TypeError, IndexError) as error:
                result.update(locked=False, error_type=type(error).__name__, error=str(error))
            if result.get("locked"):
                selected_seconds = next(row["seconds"] for row in rows if row["case"] == chosen["id"])
                result["frame_seconds"] = round(selected_seconds + result["seconds_to_locked_brief"], 3)
            score["projects"][key] = result
            write_json(directory / "summary.json", score)
    if live:
        score["usage"] = meter.summary()
    matched = sum(case["passed"] for case in score["gap_checks"])
    projects = score["projects"]
    score.update(ended_at=utc_now(), gap_matches=matched, gap_total=len(benchmark["cases"]))
    score["passed"] = (matched >= GAP_TARGET and len(score["gap_checks"]) == len(benchmark["cases"])
                       and all(row.get("locked") and row.get("three_distinct") and row.get("traceable")
                               and row.get("frame_seconds", TIME_TARGET) < TIME_TARGET for row in projects.values())
                       and projects["cardio"].get("repetition_check", {}).get("passed", False)
                       and all(projects["chart"].get("chart_handoff", {}).get(key) for key in ("bound", "approval_unfilled"))
                       and projects["population"].get("catalog_reference", False))
    write_json(directory / "summary.json", score)
    return score


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="New private directory for demo workspaces and results.")
    parser.add_argument("--live", action="store_true", help="Use the configured OpenAI credentials under one shared cap.")
    parser.add_argument("--budget", type=float, default=2.0)
    args = parser.parse_args()
    score = evaluate(args.output, live=args.live, budget=args.budget)
    print(f"Frame verdicts {score['gap_matches']}/{score['gap_total']}. Overall {'pass' if score['passed'] else 'fail'}.")
    print(f"Results: {args.output / 'summary.json'}")
    return int(not score["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
