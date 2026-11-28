"""Run three small literature-search recall checks against curated PubMed core sets."""
from contextlib import ExitStack
from dataclasses import replace
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab import ai_gateway, lifecycle, literature_http, pubmed_review
from evolab.agents import evo, runtime, search_strategy
from evolab.storage import Store
from scripts.eval_diagnostics import public_literature_fixture


class LiteratureReplay:
    def __init__(self, name):
        self.data = json.loads((ROOT / "tests/agent_fixtures/search" / (name + ".json")).read_text())
        self.responses = iter(self.data["responses"])

    def _hits(self, term):
        # hippo brackets mixed AND/OR searches before sending them. Recorded searches keep their
        # original text, so look results up by either form.
        recorded = self.data["retrieval"]
        if term in recorded:
            return recorded[term]
        return next(hits for original, hits in recorded.items() if search_strategy.group_boolean(original) == term)

    def model(self, method, url, payload, timeout):
        if method != "POST" or payload["store"] is not False:
            raise AssertionError("Expected stateless Responses function calling.")
        return next(self.responses)

    def pubmed(self, endpoint, **params):
        if endpoint == "esearch.fcgi":
            ids = self._hits(params["term"])["pubmed"]
            return json.dumps({"esearchresult":{"count": str(len(ids)), "idlist": ids}})
        if endpoint != "efetch.fcgi":
            raise AssertionError("Unexpected PubMed endpoint")
        records = []
        for pmid in params["id"].split(","):
            title = escape(self.data["display_titles"][pmid])
            records.append(f"<PubmedArticle><MedlineCitation><PMID>{pmid}</PMID><Article><ArticleTitle>{title}</ArticleTitle>"
                           "</Article></MedlineCitation></PubmedArticle>")
        return ("<PubmedArticleSet>" + "".join(records) + "</PubmedArticleSet>").encode()

    def europe(self, url):
        parts = urlsplit(url)
        assert parts.hostname == "www.ebi.ac.uk" and parts.path.endswith("/search")
        ids = self._hits(parse_qs(parts.query)["query"][0])["europe_pmc"]
        return json.dumps({"hitCount":len(ids), "resultList":{"result":[{"source":"MED","id":pmid,"title":self.data["display_titles"][pmid]}
                                                   for pmid in ids]}}).encode()


def core_studies(case):
    """Group core PMIDs by study. A preprint and its journal version are two records of one study."""
    grouped = [set(group) for group in case.get("same_study", [])]
    listed = {pmid for group in grouped for pmid in group}
    if not listed <= set(case["core_pmids"]):
        raise ValueError(f"{case['case']}: same_study lists a PMID outside core_pmids.")
    studies, seen = [], set()
    for pmid in case["core_pmids"]:
        if pmid in seen:
            continue
        study = next((group for group in grouped if pmid in group), {pmid})
        studies.append(study)
        seen |= study
    return studies


def run_cases(*, live=False, budget=2.0, case_results=None):
    if live and os.environ.get("CI", "").lower() not in ("", "false", "0"):
        raise ValueError("CI requires recorded responses.")
    cases = json.loads((ROOT / "evals/agents/search-strategist.json").read_text())
    results = [] if case_results is None else case_results
    for case in cases:
        with ExitStack() as stack:
            if budget <= 0:
                raise ValueError("The shared evaluation budget was exhausted.")
            store = Store(stack.enter_context(tempfile.TemporaryDirectory()))
            project = lifecycle.create(store, case["question"], case["study_type"])
            fields = {**dict.fromkeys(lifecycle.FIELDS, ""), "outcomes":case["question"]}
            lifecycle.confirm(store, project["id"], {"fields":fields, "query":case["question"]})
            send = None
            if not live:
                fake = LiteratureReplay(case["case"].removeprefix("search-"))
                send = fake.model
                stack.enter_context(patch.dict(os.environ, {"EVOLAB_AI_PROVIDER":"openai",
                    "EVOLAB_AI_CALLS_PER_MINUTE_PER_USER":"100"}, clear=True))
                stack.enter_context(patch.object(pubmed_review, "_get", fake.pubmed))
                stack.enter_context(patch.object(literature_http, "read", fake.europe))
            agent = search_strategy.make_spec()
            stack.enter_context(ai_gateway.scope(store.root, project["id"], "fixture-evaluator",
                                                purposes={evo.PURPOSE}, literature_search=True))
            stack.enter_context(public_literature_fixture(project["id"]))
            run = runtime.run_agent(replace(agent, max_usd=min(agent.max_usd, budget)),
                "Find and assess the literature on the confirmed question.", {"page":"know"},
                project=project["id"], user="fixture-evaluator", store=store, transport=send)
            output = run["output"]
            ledger = next((r["value"] for r in run["receipts"] if output and
                           r["tool"] == "search_yield" and r["id"] in output["receipts"]), {})
            studies = core_studies(case)
            retrieved = set(ledger.get("pmids", []))
            found = [bool(study & retrieved) for study in studies]
            recall = sum(found) / len(studies)
            # core_found: one yes/no per core study in benchmark order, so a failure shows which study was missed.
            metrics = {"core": len(studies), "found": sum(found), "recall": recall, "core_found": found}
            if run["status"] != "done":
                # Diagnose retrieval separately when final validation prevents end-to-end credit.
                latest = next((r["value"] for r in reversed(run["receipts"]) if r["tool"] == "search_yield"), None)
                if latest is not None:
                    metrics["yield_core_found"] = sum(bool(study & set(latest["pmids"])) for study in studies)
            results.append({"case":case["case"], "passed": run["status"] == "done" and recall >= .8,
                            "run":run, "metrics":metrics})
            budget -= run["tree_cost_usd"]
    return results


if __name__ == "__main__":
    rows = run_cases()
    for row in rows:
        print(row["case"], row["passed"], row["metrics"])
    sys.exit(not all(row["passed"] for row in rows))
