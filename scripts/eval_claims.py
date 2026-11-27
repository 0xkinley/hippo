"""Replay a strong claim checker on one researcher-authored section with planted defects."""
from contextlib import ExitStack
from dataclasses import replace
import json
import math
import os
from pathlib import Path
import tempfile
from unittest.mock import patch
from xml.sax.saxutils import escape

from evolab import ai_gateway, egress, know_job, lab_workflow, lifecycle, manuscript, manuscript_text, pubmed_review
from evolab.agents import claims, runtime, writing_target
from evolab.storage import Store
from tests import lab_demo

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "evals/agents/claims.json"
FIXTURE = ROOT / "tests/agent_fixtures/claims.json"
SECTION_FIXTURE = ROOT / "tests/agent_fixtures/claim-section.json"
GOAL = "Check the saved discussion and cite evidence for every claim."


def seed(store, corpus, stack):
    # These public article snapshots are fabricated benchmark inputs. They never enter an external literature query.
    papers = {}
    for pmid,sentences in corpus["papers"].items():
        body = "".join("<AbstractText>" + escape(s) + "</AbstractText>" for s in sentences)
        raw = ("<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>"+pmid+"</PMID><Article>"
               "<ArticleTitle>Fixture research report "+pmid+"</ArticleTitle><Abstract>"+body+
               "</Abstract></Article></MedlineCitation></PubmedArticle></PubmedArticleSet>").encode()
        papers[pmid] = raw
    records = {p:pubmed_review.parse_records(x)[p] for p,x in papers.items()}
    stack.enter_context(patch.object(manuscript_text,"sources",return_value=records))
    stack.enter_context(patch.object(know_job,"included_sources",return_value=list(records.values())))
    stack.enter_context(patch.object(pubmed_review,"_get",side_effect=lambda path,**kw:papers[kw["id"]]))
    project,version = lab_demo.prepare(store)
    options = {"fingerprint":version["fingerprint"],"files":lab_demo.files(data_kind="real"),"data_kind":"real"}
    preview = lab_workflow.inspect(store,project,options)
    data = lab_workflow.confirm(store,project,{**options,"digest":preview["digest"],
                 "acknowledged":[i["id"] for i in preview["issues"] if i["severity"]=="warning"]})
    project = lifecycle.load(store,project["id"])
    result = lab_workflow.run(store,project,{"dataset_id":data["id"],"fingerprint":version["fingerprint"]})
    project = lifecycle.load(store,project["id"])
    draft = manuscript.generate(store,project,{"run_id":result["id"]})["draft"]
    draft = manuscript.save(store,project,{"section":"discussion","revision":draft["revision"],
          "text":"\n\n".join(c["text"] for c in corpus["claims"])})["draft"]
    return project,draft


class Replay:
    def __init__(self, fixture=FIXTURE):
        self.turns = iter(json.loads(fixture.read_text()))
        self.wire = []

    def __call__(self,method,url,payload,timeout):
        assert method == "POST" and payload["store"] is False, "Use only the stateless gateway."
        self.wire.append(json.dumps(payload))
        turn = next(self.turns)
        if "output" in turn:
            output = [{"type":"message","content":[{"type":"output_text","text":json.dumps(turn["output"])}]}]
        else:
            output = [{"type":"function_call","name":call["name"],"arguments":json.dumps(call["arguments"]),
                       "call_id":call["id"]} for call in turn["calls"]]
        return {"model":payload["model"],"status":"completed","output":output,
                "usage":{"input_tokens":1800,"output_tokens":500}}


def demo(store, stack):
    """Replay the nested Evo check and its acceptance gate on one saved demo section."""
    corpus = {"papers":{},"claims":[{"text":"Recovery was universal at discharge."}]}
    project, draft = seed(store,corpus,stack)
    return project, draft, Replay(SECTION_FIXTURE)


def run_cases(*, live=False, budget=2.0, case_results=None):
    if not math.isfinite(budget) or not 0 < budget <= 2 or (live and os.getenv("CI","").lower() not in ("","0","false")):
        raise ValueError("Use replay in CI and a finite total budget of up to two US dollars.")
    corpus = json.loads(CASES.read_text())
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        store = Store(tmp)
        if not live:
            stack.enter_context(patch.dict(os.environ,{"EVOLAB_AI_PROVIDER":"openai","EVOLAB_AI_MODEL_STRONG":"gpt-4.1"},clear=True))
            stack.enter_context(patch.object(egress,"open",side_effect=AssertionError("Unexpected network request")))
        project,draft = seed(store,corpus,stack)
        spec = replace(claims.SPEC, max_usd=min(budget,claims.SPEC.max_usd))
        replay = None if live else Replay()
        launch = {**writing_target.binding(draft,"discussion"),"page":"write","trigger":"check_claims"}
        with ai_gateway.scope(store.root,project["id"],"fixture",purposes={runtime.PURPOSE}):
            task = runtime.initialise_run(spec,GOAL,{},store=store,project=project["id"],user="fixture",launch=launch)
            run = runtime.run_agent(spec,GOAL,{},store=store,project=project["id"],user="fixture",run_id=task["id"],transport=replay)
        rulings = {d["text"]:d for d in claims.decisions(run,draft)}
        expected = {c["text"]:c["expected"] for c in corpus["claims"]}
        caught = sum(rulings.get(t,{}).get("label") in claims.BLOCKING for t,label in expected.items() if label!="supported")
        false = sum(rulings.get(t,{}).get("label")!="supported" for t,label in expected.items() if label=="supported")
        passed = (len(rulings)==30 and caught>=9 and false<=2 and (not replay or all(
            marker not in json.dumps(replay.wire)+json.dumps(run) for marker in ("G01-A001","echo-fixture.csv","plot_points"))))
        results = [] if case_results is None else case_results
        results.append({"case":"writing-claim-checker","passed":passed,"run":run,
                 "metrics":{"detected_of_ten":caught,"false_flags_on_twenty":false,"claims_checked":len(rulings)}})
        return results
