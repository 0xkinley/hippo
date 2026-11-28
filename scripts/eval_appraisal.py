"""Score source-linked risk-of-bias judgements against a frozen synthetic cohort."""
from contextlib import nullcontext
from dataclasses import replace
import json
import math
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from evolab import ai_gateway, egress, evidence, know_job, lifecycle, openai_review, screening, study_types
from evolab.agents import appraisal, literature, runtime
from evolab.storage import Store, write_json
from scripts.eval_claims import Replay
from scripts.eval_diagnostics import public_literature_fixture

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "evals/agents/quality-appraisal.json"
FIXTURE = ROOT / "tests/agent_fixtures/quality-appraisal.json"
FALLBACK_FIXTURE = ROOT / "tests/agent_fixtures/quality-appraisal-no-full-text.json"


def seed(store, papers):
    project = lifecycle.create(store, "Which studies report readmissions in adults?", study_types.CLINICAL)
    fields = {**dict.fromkeys(lifecycle.FIELDS, ""), "population": "Adults", "outcomes": "Readmission"}
    project = lifecycle.confirm(store, project["id"], {"fields": fields, "query": "adult readmission"})
    records = [{"pmid": paper["pmid"], "title": paper["title"], "digest": "synthetic-" + paper["pmid"],
                "abstract": paper.get("abstract", []), "journal": "", "author": "", "date": ""} for paper in papers]
    review = store.root / "review-plans" / project["review_id"]
    write_json(review / "pubmed.json", {"query": project["query"], "translation": "", "searched_at": "fixture",
                                        "records": records})
    for paper, record in zip(papers, records, strict=True):
        screening.manual_decision(store, project["review_id"], record["pmid"], digest=record["digest"],
                                  status="included", previous_status="pending")
        if paper.get("saved_quotes"):
            evidence.save_record(lifecycle.evidence_dir(store, project), {
                "pmid": record["pmid"], "digest": record["digest"], "status": "extracted",
                "producer": "hippo extraction", "by": openai_review.by("gpt-4.1-mini"),
                "findings": [{"quote": quote} for quote in paper["saved_quotes"]],
            })
    return project


def score(expected, studies, unavailable):
    assessed = {s["pmid"]: s for s in studies}
    cohort = assessed.get(expected["assessed_pmid"], {})
    judgements = {j["domain"]: j for j in cohort.get("judgements", [])}
    correct, risk_ok, location_ok, evidence_ok, observed_risks = 0, [], [], [], []
    for domain, gold in expected["domains"].items():
        observed = judgements.get(domain) or {}
        # A gold location may list several passages that hold the same verbatim sentence.
        locations = gold["location"] if isinstance(gold["location"], list) else [gold["location"]]
        checks = (observed.get("risk") == gold["risk"], observed.get("location") in locations,
                  bool(observed) and gold["evidence"] in observed.get("quote", "").casefold())
        risk_ok.append(checks[0]); location_ok.append(checks[1]); evidence_ok.append(checks[2])
        observed_risks.append(observed.get("risk", "missing"))
        correct += all(checks)
    control = expected["unassessed_pmid"]
    abstained = control in unavailable and control not in assessed
    measures = {"framework": cohort.get("framework"), "overall_risk": cohort.get("risk"),
                "domains_correct": correct, "domains_scored": len(expected["domains"]),
                "unavailable_unassessed": abstained,
                # Per-domain diagnostics in benchmark order: labels and yes/no only, no quote text.
                "observed_risks": observed_risks, "risk_ok": risk_ok, "location_ok": location_ok,
                "evidence_ok": evidence_ok}
    passed = (set(assessed) == {expected["assessed_pmid"]} and cohort["framework"] == expected["framework"]
              and cohort["risk"] == expected["overall_risk"] and correct == len(expected["domains"]) and abstained)
    return passed, measures


def run_cases(*, live=False, budget=2.0, case_results=None):
    if not math.isfinite(budget) or not 0 < budget <= 2 or live and os.getenv("CI", "").lower() not in ("", "0", "false"):
        raise ValueError("Use recorded replies in CI and a shared budget above zero and at most USD 2.")
    results = [] if case_results is None else case_results
    for case in json.loads(CASES.read_text()):
        if budget <= 0:
            raise ValueError("The shared appraisal evaluation budget was exhausted.")
        papers = {p["pmid"]: p for p in case["papers"]}
        unavailable = set()

        def sections(ctx, pmid):
            paper = papers.get(pmid)
            if paper is None:
                raise ValueError("Choose a source in the benchmark catalogue.")
            if not paper["sections"]:
                unavailable.add(pmid)
                raise ValueError("This paper has no accessible full text.")
            return paper["pmcid"], [{"location": location, "text": text, "cells": []}
                                    for location, text in paper["sections"].items()]

        fixture = FALLBACK_FIXTURE if case["case"] == "appraisal-observational-no-full-text" else FIXTURE
        replay = None if live else Replay(fixture)
        config = nullcontext() if live else patch.dict(os.environ, {"EVOLAB_AI_PROVIDER": "openai"}, clear=True)
        network = nullcontext() if live else patch.object(egress, "open", side_effect=AssertionError("Unexpected network access"))
        with tempfile.TemporaryDirectory() as tmp, config, network, patch.object(literature, "article_sections", sections):
            store = Store(tmp)
            project = seed(store, case["papers"])
            spec = appraisal.make_spec()
            spec = replace(spec, max_usd=min(budget, spec.max_usd))
            with public_literature_fixture(project["id"]):
                with ai_gateway.scope(store.root, project["id"], "fixture", purposes={runtime.PURPOSE}, literature_search=True):
                    run = runtime.run_agent(spec, "Appraise risk of bias for the included studies.", {"page": "know"},
                                            store=store, project=project["id"], user="fixture", transport=replay)
                view = appraisal.summary(store, project, know_job.included_sources(store, project))
                passed, metrics = score(case["expected"], view["studies"], unavailable)
                results.append({"case": case["case"], "run": run, "passed": run["status"] == "done" and passed,
                                "metrics": metrics})
            budget -= run["tree_cost_usd"]
    return results
