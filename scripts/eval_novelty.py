"""Replay the novelty checker against a frozen literature corpus, including Daniel et al."""
from contextlib import nullcontext
from dataclasses import replace
import json
import math
import os
import re
from pathlib import Path
import tempfile
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from tests import lab_demo
from xml.etree import ElementTree
from xml.sax.saxutils import escape

from evolab import ai_gateway, lifecycle, literature_http, study_types
from evolab.agents import novelty, runtime
from evolab.storage import Store

ROOT = Path(__file__).resolve().parents[1]


def seed(store, case):
    if case["study_type"] == "lab":
        project, _ = lab_demo.prepare(store)
        return project["id"]
    design = case["design"]
    project = lifecycle.create(store, "How does " + design["exposure"] + " affect " + design["outcome"] + "?",
                               study_types.CLINICAL)
    fields = {**dict.fromkeys(lifecycle.FIELDS, ""), "population": design["population"], "exposure": design["exposure"],
              "comparison": design["comparator"], "outcomes": design["outcome"], "time_frame": design["timing"]}
    lifecycle.confirm(store, project["id"], {"fields": fields, "query": case["query"]})
    return project["id"]


class Corpus:
    """Freeze public source responses below the real readers; a live model uses the same closed corpus."""
    def __init__(self, papers):
        self.papers = {p["pmid"]: p for p in papers}
        self.pmc = {p["pmcid"]: p for p in papers}
        self.terms = {p["pmid"]: self.words(" ".join((p["title"], *p["reported"].values()))) for p in papers}

    @staticmethod
    def words(text):
        # This is a closed full-text index. It models a conjunction of concepts and
        # returns all matching publications, independent of the case and its answer.
        return set(re.findall(r"[^\W_]+", text.casefold())) - {"of", "and", "a", "the", "in", "or", "with", "at", "after"}

    def search(self, query):
        terms = self.words(query)
        return [pmid for pmid, words in self.terms.items() if terms and terms <= words]

    def read(self, url, **kwargs):
        path = urlsplit(url)
        query = parse_qs(path.query)
        if path.hostname == "clinicaltrials.gov":
            return b'{"studies":[]}'
        if path.path.endswith("fullTextXML"):
            p = self.pmc.get(path.path.split("/")[-2])
            if not p:
                raise ValueError("Source outside the benchmark corpus.")
            sections = {}
            for field, value in p["reported"].items():
                sections.setdefault(p["locations"][field], []).append(value)
            body = "".join("<sec><title>" + escape(key) + "</title><p>" + " … ".join(escape(v) for v in anchors) +
                           "</p></sec>" for key, anchors in sections.items())
            return (f'<article><front><article-meta><article-id pub-id-type="pmcid">{p["pmcid"]}</article-id>'
                    f'</article-meta></front><body>{body}</body></article>').encode()
        if path.path.endswith("efetch.fcgi"):
            root = ElementTree.Element("PubmedArticleSet")
            for pmid in query["id"][0].split(","):
                paper = self.papers[pmid]
                article = ElementTree.SubElement(root, "PubmedArticle")
                citation = ElementTree.SubElement(article, "MedlineCitation")
                ElementTree.SubElement(citation, "PMID").text = pmid
                details = ElementTree.SubElement(citation, "Article")
                ElementTree.SubElement(details, "ArticleTitle").text = paper["title"]
                links = ElementTree.SubElement(ElementTree.SubElement(article, "PubmedData"), "ArticleIdList")
                ElementTree.SubElement(links, "ArticleId", IdType="pmc").text = paper["pmcid"]
            return ElementTree.tostring(root)
        query_text = (query.get("term") or query.get("query") or [""])[0]
        ids = self.search(query_text)
        if path.path.endswith("esearch.fcgi"):
            return json.dumps({"esearchresult":{"idlist": ids, "count": str(len(ids))}}).encode()
        if path.hostname == "www.ebi.ac.uk" and path.path.endswith("/search"):
            rows = [{"source":"MED", "id":k, "pmcid":self.papers[k]["pmcid"], "title":self.papers[k]["title"]} for k in ids]
            return json.dumps({"resultList":{"result":rows}, "hitCount":len(rows)}).encode()
        raise AssertionError("Unexpected public-source request.")


def transcript(case, paper, fixture):
    script = fixture["cases"][case["case"]]
    observations = [{"field":k,"location":paper["locations"][k],"value":v,"quote":v} for k,v in paper["reported"].items()]
    values = {"{pmid}":paper["pmid"], "{query}":case["query"], "{observations}":observations,
              "{nearby_query}": case["design"]["exposure"] + " " + case["design"]["comparator"]}
    responses = []
    def append_calls(group):
        calls = []
        for i, action in enumerate(group):
            args = {k:values.get(v, v) if isinstance(v,str) else v for k,v in action["arguments"].items()}
            calls.append({"type":"function_call", "name":action["name"], "arguments":json.dumps(args),
                          "call_id":f"call_novelty_{len(responses)}_{i}"})
        responses.append(calls)
    for group in fixture["turns"]:
        append_calls(group)
    variations = []
    for field, value in case["variations"]:
        old_value = case["design"].get(field, "")
        if old_value and old_value in case["query"]:
            query = case["query"].replace(old_value, value)
        else:
            query = case["query"] + " " + value
        values["{variation_query}"] = query
        append_calls(fixture["queries_for_variations"])
        variations.append({"field":field,"value":value,"query":query,"search_result":"no_records_returned",
                           "receipts":["r" + str(8 + len(variations))]})
    report = {"headline":"Novelty review of the retrieved records.", "verdict":script["verdict"],
              "closest_studies":[{"citation":"PMID " + paper["pmid"],"differences":script["differences"],"receipts":["r7"]}],
              "findings":[{"text":script["finding"],"agent":"novelty_checker","receipts":["r7"]}],
              "variations":variations,"next_action":"Review the closest study and its Methods.",
              "receipts":["r" + str(i) for i in range(1,8+len(variations))]}
    for value in ({"ready_for_synthesis":True}, report):
        responses.append([{"type":"message", "content":[{"type":"output_text","text":json.dumps(value)}]}])
    return [{"status":"completed","model":("gpt-4.1" if r is responses[-1] else "gpt-4.1-mini"),"output":r,"usage":{"input_tokens":720,"output_tokens":160}} for r in responses]


def run_cases(*, live=False, budget=2.0, case_results=None, selected_cases=None):
    if not math.isfinite(budget) or not 0 < budget <= 2:
        raise ValueError("Choose a benchmark budget above zero and at most two US dollars.")
    if live and os.environ.get("CI","").lower() not in ("","0","false"):
        raise ValueError("CI uses recorded transcripts.")
    source = json.loads((ROOT / "evals/agents/novelty-corpus.json").read_text())
    fixture = json.loads((ROOT / "tests/agent_fixtures/novelty.json").read_text())
    papers = {p["key"]:p for p in source["papers"]}
    records = [] if case_results is None else case_results
    remaining = budget
    selected = set(selected_cases) if selected_cases is not None else {case["case"] for case in source["cases"]}
    if not selected or selected - {case["case"] for case in source["cases"]}:
        raise ValueError("Choose a known novelty benchmark case.")
    for case in source["cases"]:
        if case["case"] not in selected:
            continue
        paper = papers[case["paper"]]
        config = nullcontext() if live else patch.dict(os.environ, {"EVOLAB_AI_PROVIDER":"openai",
            "EVOLAB_AI_CALLS_PER_MINUTE_PER_USER":"60"}, clear=True)
        with config, tempfile.TemporaryDirectory() as tmp, patch.object(literature_http, "read", side_effect=Corpus(source["papers"]).read):
            store = Store(tmp)
            project = seed(store,case)
            replies = iter(transcript(case,paper,fixture))
            def send(method, url, payload, timeout):
                if method != "POST" or payload["store"] is not False:
                    raise AssertionError("Unexpected gateway request.")
                return next(replies)
            spec = replace(novelty.make_spec(), max_usd=min(.25,remaining))
            with ai_gateway.scope(store.root, project, "fixture-evaluator", purposes={runtime.PURPOSE}, literature_search=True):
                run = runtime.run_agent(spec, "Check whether the saved design has already been tested.", {},
                                        project=project, store=store, user="fixture-evaluator", transport=None if live else send)
            remaining = max(0,remaining-run["tree_cost_usd"])
        actual = (run["output"] or {}).get("verdict")
        expected = case["expected"]
        correct = actual == expected or (expected == "already_tested" and actual == "replication")
        records.append({"case":"novelty-"+case["case"], "passed":run["status"]=="done" and correct,"run":run,
                        "metrics":{"expected":expected,"actual":actual,"citation":"PMID " + paper["pmid"]}})
    return records
