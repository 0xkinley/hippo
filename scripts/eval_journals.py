"""Replay a PubMed-grounded venue shortlist and a draft with insufficient evidence."""
from contextlib import nullcontext
from dataclasses import replace
import json
import math
import os
from pathlib import Path
import tempfile
from unittest.mock import patch
from xml.etree import ElementTree as ET

from evolab import ai_gateway, egress, manuscript, pubmed_review, screening
from evolab.agents import journals, runtime, writing_target
from evolab.storage import Store, utc_now, write_json
from scripts import eval_interpreter

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "evals/agents/journal-matcher.json"
FIXTURE = ROOT / "tests/agent_fixtures/journals.json"
PRIVATE = "LABROW-SUBJECT-ZEPHYR"
GOAL = "Find journals that published studies comparable to this manuscript."


class Replay:
    def __init__(self, case):
        self.case = case
        fixture = json.loads(FIXTURE.read_text())
        self.papers = {p["pmid"]: p for p in fixture["papers"]}
        self.requests, self.lookups = [], []
        self.report = {"headline": "Limited evidence for a journal shortlist", "status": "limited",
                       "journals": [], "receipts": ["r1"]}
        if case["anchor"]:
            entries = []
            for pmid in case["expected_pmids"]:
                paper = self.papers[pmid]
                entries.append({**fixture["report_fields"], **fixture["publisher_fields"].get(paper["journal"], {}),
                                **{key: paper[key] for key in ("journal", "pmid", "title")}})
            self.report = {"headline": "Journals that published comparable studies", "status": "matched",
                           "journals": entries, "receipts": ["r1", "r2"]}

    def xml(self, ids):
        root = ET.Element("PubmedArticleSet")
        for pmid in ids:
            record = self.papers[pmid]
            citation = ET.SubElement(ET.SubElement(root, "PubmedArticle"), "MedlineCitation")
            ET.SubElement(citation, "PMID").text = pmid
            article = ET.SubElement(citation, "Article")
            ET.SubElement(article, "ArticleTitle").text = record["title"]
            ET.SubElement(ET.SubElement(article, "Journal"), "ISOAbbreviation").text = record["journal"]
            types = ET.SubElement(article, "PublicationTypeList")
            ET.SubElement(types, "PublicationType").text = "Journal Article"
            headings = ET.SubElement(citation, "MeshHeadingList")
            for heading in record["indexing"]:
                ET.SubElement(ET.SubElement(headings, "MeshHeading"), "DescriptorName").text = heading
        return ET.tostring(root)

    def lookup(self, endpoint, **params):
        self.lookups.append((endpoint, params))
        if endpoint == "esearch.fcgi" and params == {"term": self.case["query"], "retmode": "json", "sort": "relevance", "retmax": 20}:
            return json.dumps({"esearchresult": {"idlist": list(self.papers)}}).encode()
        if endpoint == "efetch.fcgi" and set(params) == {"id", "retmode"} and params["retmode"] == "xml":
            return self.xml(params["id"].split(","))
        raise AssertionError("Unexpected public literature request.")

    def __call__(self, method, url, payload, timeout):
        if method != "POST" or payload.get("store") is not False:
            raise AssertionError("Expected a stateless gateway request.")
        self.requests.append(json.dumps(payload))
        turn = len(self.requests)
        if turn == 1:
            name, args = journals.PROFILE, {"step_note": "Read the screened paper anchors."}
        elif turn == 2 and self.case["anchor"]:
            name, args = journals.SEARCH, {"pmid": self.case["anchor"], "step_note": "Find comparable published studies."}
        elif turn == 2 + bool(self.case["anchor"]):
            name = None
        else:
            raise AssertionError("Journal matching replay exhausted.")
        if name:
            output = [{"type": "function_call", "name": name, "call_id": name, "arguments": json.dumps(args)}]
        else:
            output = [{"type": "message", "content": [{"type": "output_text", "text": json.dumps(self.report)}]}]
        return {"status": "completed", "model": payload["model"], "output": output,
                "usage": {"input_tokens": 1000, "output_tokens": 420}}


def seed(store, case, replay):
    template = next(c for c in json.loads(eval_interpreter.CASES.read_text()) if c["case"] == "clinical-inconclusive")
    project = eval_interpreter.seed(store, template)
    if pmid := case["anchor"]:
        if replay:
            raw = replay.xml([pmid])
        else:
            with ai_gateway.scope(store.root, project["id"], "fixture", literature_search=True):
                raw = pubmed_review._get("efetch.fcgi", id=pmid, retmode="xml")
        record = pubmed_review.parse_records(raw)[pmid]
        plan, folder, state = pubmed_review._paths(store, project["review_id"])
        query = state.get("query", plan["terms"])
        write_json(folder / "pubmed.json", {"query": query, "translation": query, "searched_at": utc_now(), "records": [record]})
        screening.manual_decision(store, project["review_id"], pmid, digest=record["digest"], status="included", previous_status="pending")
    draft = manuscript.generate(store, project, {"run_id": project["clinical_runs"][-1]["id"]})["draft"]
    draft = manuscript.save(store, project, {"section": "discussion", "text": "Private submission note " + PRIVATE,
                                            "revision": draft["revision"]})["draft"]
    return project, draft


def _matches_case(case, output, *, live):
    matches = output.get("journals", [])
    if not case["anchor"]:
        return output.get("status") == "limited" and not matches
    venues = {m["journal"].strip().casefold() for m in matches}
    return (output.get("status") == "matched" and 3 <= len(matches) <= 5 and len(venues) == len(matches)
            and (live or {m["pmid"] for m in matches} == set(case["expected_pmids"])))


def run_cases(*, live=False, budget=2.0, case_results=None):
    if not math.isfinite(budget) or not 0 < budget <= 2 or live and os.getenv("CI", "").lower() not in ("", "0", "false"):
        raise ValueError("Use replay in CI and a shared budget within USD 2.")
    results = [] if case_results is None else case_results
    for case in json.loads(CASES.read_text()):
        if budget <= 0:
            raise ValueError("The shared journal evaluation budget was exhausted.")
        replay = None if live else Replay(case)
        config = nullcontext() if live else patch.dict(os.environ, {"EVOLAB_AI_PROVIDER": "openai"}, clear=True)
        network = nullcontext() if live else patch.object(egress, "open", side_effect=AssertionError("Unexpected network access"))
        source = nullcontext() if live else patch.object(pubmed_review, "_get", replay.lookup)
        with tempfile.TemporaryDirectory() as tmp, config, network, source:
            store = Store(tmp)
            project, draft = seed(store, case, replay)
            context = {"page": "write", "trigger": "match_journals"}
            spec = replace(journals.SPEC, max_usd=min(journals.SPEC.max_usd, budget))
            with ai_gateway.scope(store.root, project["id"], "fixture", purposes={runtime.PURPOSE}, literature_search=True):
                run = runtime.initialise_run(spec, GOAL, context, store=store, project=project["id"], user="fixture",
                                             launch={**context, **writing_target.binding(draft)})
                run = runtime.run_agent(spec, GOAL, context, store=store, project=project["id"], user="fixture",
                                        run_id=run["id"], transport=replay)
            output = run["output"] or {}
            matches = output.get("journals", [])
            captured = json.dumps([replay.requests, replay.lookups, run]) if replay else json.dumps(run)
            passed = run["status"] == "done" and PRIVATE not in captured and _matches_case(case, output, live=live)
            results.append({"case": case["case"], "passed": passed, "run": run,
                            "metrics": {"verified_journals": len(matches), "public_searches": sum(
                                r["tool"] == journals.SEARCH for r in run["receipts"])}})
            budget -= run["tree_cost_usd"]
    return results
