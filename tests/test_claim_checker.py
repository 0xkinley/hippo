"""Regression checks for manuscript evidence, quantitative scope and disclosure."""
from contextlib import ExitStack
from copy import deepcopy
from decimal import Decimal
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from evolab import ai_gateway, egress, manuscript
from evolab.agents import claims, runtime, validation, writing_target
from evolab.agents.contracts import ToolContext
from evolab.storage import Store
from scripts import eval_claims, eval_interpreter


class ClaimCheckerTests(unittest.TestCase):
    def test_prepare_opens_all_pages_and_papers_before_synthesising(self):
        prepare = claims.SPEC.prepare_synthesis
        statement = "Outcome assessors were masked."
        item = {"anchor":"discussion.1.1","pmids":["431","432"],"label":"review",
                "text":"Outcome assessors were masked [PMID 431] [PMID 432]."}
        def page(num, items):
            return {"id":"r"+str(num),"tool":claims.PAGE, "data_class":"lab_aggregate",
                    "value":{"page":num,"pages":2,"claims":items}}
        def paper(pmid,statement):
            return {"tool":claims.PAPER,"value":{"pmid":pmid,"passages":[{"location":"Abstract","text":statement}]}}
        refs = {}
        self.assertEqual(prepare(refs)[0]["arguments"]["page"],1)
        refs["r1"] = page(1,[item])
        self.assertEqual(prepare(refs)[0]["arguments"]["page"],2)
        refs["r2"] = page(2,[{**item,"anchor":"discussion.2.1","text":"Our outcome assessors were masked."}])
        self.assertEqual([c["arguments"]["pmid"] for c in prepare(refs)],["431","432"])
        refs["r3"] = paper("431",statement)
        refs["r4"] = paper("another",statement)
        self.assertEqual([c["arguments"]["pmid"] for c in prepare(refs)],["432"])
        refs["r5"] = paper("432","Earlier limitations apply. "+statement)
        autofill, = prepare(refs)
        self.assertEqual(autofill["name"],claims.ASSESS)
        self.assertEqual(autofill["arguments"]["assessments"],[])
        _,answer = claims.assess(ToolContext(None,None,evidence=refs),autofill["arguments"])
        self.assertEqual(answer["decisions"][0]["evidence"],[{"receipt":"r3","quote":statement},{"receipt":"r5","quote":statement}])
        refs["r6"] = {"id":"r6","tool":claims.ASSESS,"value":answer}
        with self.assertRaisesRegex(validation.ReportProblems,"discussion.2.1"):
            prepare(refs)
        with self.assertRaisesRegex(validation.ReportProblems,"unresolved"):
            claims.assess(ToolContext(None,None,evidence=refs),{"page_receipt":"r2","assessments":[]})
        _,answer = claims.assess(ToolContext(None,None,evidence=refs),{"page_receipt":"r2","assessments":[{
            "anchor":"discussion.2.1","label":"unsupported","reason":"Our own study has no independent support.","evidence":[]}]})
        refs["r7"] = {"id":"r7","tool":claims.ASSESS,"value":answer}
        self.assertEqual(prepare(refs),[])

    def test_qualified_and_compound_claims_require_an_assessment(self):
        self.assertTrue(all(compound for _,_,compound in claims._parts("A comparison was made; recovery was universal.")))
        for claim in ("Only exposed participants recovered.", "Markers rose and recovery occurred.", "Risk might increase.",
                      "Our outcome assessors were masked.", "Recovery was universal."):
            item={"anchor":"discussion.1.1","pmids":["411"],"label":"review","text":claim,
                  "compound":claim=="Recovery was universal."}
            source={"tool":claims.PAPER,"value":{"pmid":"411","passages":[{"location":"Abstract","text":claim}]}}
            with self.subTest(claim=claim):
                self.assertFalse(claims._verbatim_evidence(item,{"r2":source}))

    def test_unavailable_full_text_opens_the_cited_abstract_and_resolves_false_alarm(self):
        corpus = json.loads(eval_claims.CASES.read_text())
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            store = Store(tmp)
            project, draft = eval_claims.seed(store, corpus, stack)
            stack.enter_context(patch.object(writing_target,"selected",return_value=(draft,"discussion")))
            stack.enter_context(ai_gateway.scope(store.root, project["id"], "fixture", purposes={runtime.PURPOSE}))
            ctx = ToolContext(store, project)
            paper = claims.open_paper(ctx, {"pmid":"73101","part":"full_text"})
            self.assertEqual((paper["pmid"],paper["part"]), ("73101","abstract"))
            statement = corpus["papers"]["73101"][0]
            self.assertEqual(paper["passages"][0], {"location":"Abstract","text":statement})
            item = {**claims.entries(draft, "discussion")[0], "label":"review"}
            page = {"page":1, "claims":[item]}
            evidence = {"r1":{"tool":claims.PAGE,"value":page,"data_class":"lab_aggregate"},
                        "r2":{"tool":claims.PAPER,"value":paper}}
            false_alarm = {"anchor":item["anchor"],"label":"unsupported","reason":"No support.","evidence":[]}
            result = claims.assess(ToolContext(store, project, evidence=evidence),
                                   {"page_receipt":"r1","assessments":[false_alarm]})[1]["decisions"][0]
            self.assertEqual((result["label"],result["evidence"]), ("supported",[{"receipt":"r2","quote":statement}]))
            paragraph = {"location":"Results", "text":"A cohort was enrolled. " + statement + " The study ended."}
            evidence["r2"]["value"] = {**paper, "passages":[paragraph]}
            self.assertEqual(claims._verbatim_evidence(item,evidence), [{"receipt":"r2","quote":statement}])
            paragraph["text"] = "It was incorrect to state that " + statement
            self.assertEqual(claims._verbatim_evidence(item,evidence), [])
            # A similar sentence in a different PMID cannot overturn the finding.
            unrelated = {**paper, "pmid":"73102"}
            evidence["r2"] = {"tool":claims.PAPER,"value":unrelated}
            with self.assertRaisesRegex(ValueError, "Open each citation"):
                claims.assess(ToolContext(store, project, evidence=evidence),
                              {"page_receipt":"r1","assessments":[false_alarm]})

    def test_replayed_human_manuscript_benchmark(self):
        result, = eval_claims.run_cases()
        self.assertTrue(result["passed"], result["run"]["reason"])
        self.assertEqual(result["metrics"], {"detected_of_ten":10,"false_flags_on_twenty":0,"claims_checked":30})
        self.assertEqual(claims.SPEC.model_tier,"fast")
        self.assertEqual(claims.SPEC.synthesis_tier,"strong")
        self.assertLess(result["run"]["tree_cost_usd"], .05)

    def test_eager_source_reads_and_candidate_indices_ground_the_full_benchmark(self):
        turns = json.loads(eval_claims.FIXTURE.read_text())
        assess_calls = [c for turn in turns for c in turn.get("calls",[]) if c["name"] == claims.ASSESS]
        for call in assess_calls:
            for verdict in call["arguments"]["assessments"]:
                if verdict["anchor"] in {"discussion.14.1","discussion.17.1","discussion.18.1"}:
                    verdict["label"] = "unsupported"
                    verdict["reason"] = "The study did not report this finding."
                elif verdict["anchor"] == "discussion.23.1":
                    verdict["label"] = "supported"
                    verdict["reason"] = "The study states a primary endpoint."
                for evidence in verdict["evidence"]:
                    if evidence["receipt"] == call["arguments"]["page_receipt"]:
                        evidence["quote"] = "@1"
        replay = eval_claims.Replay()
        replay.turns = iter([{"output":{"ready_for_synthesis":True}},{"calls":assess_calls},turns[-1]])
        with patch.object(eval_claims,"Replay",return_value=replay):
            result, = eval_claims.run_cases()
        self.assertTrue(result["passed"],result["run"]["reason"])
        self.assertEqual(result["metrics"],{"detected_of_ten":10,"false_flags_on_twenty":0,"claims_checked":30})
        self.assertEqual(len(replay.wire),3)
        self.assertIn("required_report_receipts", replay.wire[-1])
        self.assertNotIn("Available follow-up images", replay.wire[-1])
        index = claims.synthesis_evidence({r["id"]:r for r in result["run"]["receipts"]})
        self.assertEqual(set(index["required_report_receipts"]), set(result["run"]["output"]["receipts"]) -
                         {r["id"] for r in result["run"]["receipts"] if r["tool"] == claims.PAPER})
        self.assertIn("supported", index["assessment_outcomes"])
        self.assertNotIn("review", index["assessment_outcomes"])
        self.assertEqual([s["model_tier"] for s in result["run"]["steps"] if s.get("model_tier")],["fast","fast","strong"])
        self.assertTrue(any("discussion.19.1: r2 @1" in req for req in replay.wire))
        rulings = [d for r in result["run"]["receipts"] if r["tool"]==claims.ASSESS for d in r["value"]["decisions"]]
        saved = next(d for d in rulings if d["anchor"]=="discussion.19.1")
        self.assertEqual(saved["label"],"supported")
        self.assertEqual(saved["evidence"][0]["receipt"],"r2")
        self.assertIn("confidence interval",saved["evidence"][0]["quote"])

    def test_candidate_references_cannot_borrow_another_anchor_or_page(self):
        a = {"anchor":"discussion.1.1","text":"The locked mean was 4%.","label":"review","pmids":[],
             "candidates":[{"source":"Saved analysis","quote":"The locked mean was 4%."}]}
        b = {**a,"anchor":"discussion.2.1","text":"The locked mean was 8%.","candidates":[]}
        rec = {"tool":claims.PAGE,"data_class":"lab_aggregate","value":{"page":1,"claims":[a,b]}}
        refs = {"r1":rec,"r2":{**rec,"value":{"page":2,"claims":[{**b,"candidates":a["candidates"]}]}}}
        d = {"label":"supported","reason":"The recorded mean agrees.","evidence":[{"receipt":"r1","quote":"@1"}]}
        with self.assertRaisesRegex(ValueError,"numbered independent source"):
            claims._review(b,d,refs,page_receipt="r1")
        with self.assertRaisesRegex(ValueError,"this claim page"):
            claims._review(b,{**d,"evidence":[{"receipt":"r2","quote":"@1"}]},refs,page_receipt="r1")

    def test_split_claim_page_and_source_addresses_finish_in_one_assessment_turn(self):
        turns = json.loads(eval_claims.FIXTURE.read_text())
        first, second, third = [call for turn in turns for call in turn.get("calls", []) if call["name"] == claims.ASSESS]
        corpus = json.loads(eval_claims.CASES.read_text())
        papers = {"r4":corpus["papers"]["73101"], "r5":corpus["papers"]["73102"]}
        for call in (first, second, third):
            for decision in call["arguments"]["assessments"]:
                for proof in decision["evidence"]:
                    if proof["receipt"] in papers:
                        position = papers[proof["receipt"]].index(proof["quote"]) + 1
                        proof["quote"] = f"@{position}"
                        address = f"{proof['receipt']} {proof['quote']}"
                        decision["reason"] = f"For {decision['anchor']} see {address}. " + decision["reason"]
        # The live planner split one page by cited paper and falsely flagged
        # an eligibility criterion whose active/passive wording was equivalent.
        items = first["arguments"]["assessments"]
        dialysis = next(d for d in items if d["anchor"] == "discussion.6.1")
        dialysis.update(label="unsupported", reason="The source does not specify this exclusion.")
        other_paper = deepcopy(first)
        first["arguments"]["assessments"] = items[:10]
        other_paper["arguments"]["assessments"] = items[10:]
        other_paper["id"] = "read_second_paper_claims"
        final = {"output":{"headline":claims.HEADLINE,"receipts":["r1","r2","r3","r10","r8","r9"]}}
        replay = eval_claims.Replay()
        replay.turns = iter([turns[0], {"calls":[first,other_paper,second,third]}, final])
        with patch.object(eval_claims, "Replay", return_value=replay):
            result, = eval_claims.run_cases()
        self.assertEqual(result["run"]["status"], "done", result["run"]["reason"])
        self.assertEqual(result["metrics"], {"claims_checked":30,"detected_of_ten":10,"false_flags_on_twenty":0})
        self.assertEqual(len(replay.wire), 3)

    def test_addresses_in_a_claim_reason_cannot_supply_a_measurement_or_another_source(self):
        claim = "Recovery at discharge was uncertain."
        quote = "Outcomes at discharge were unavailable."
        item = {"text":claim,"pmids":["411"],"anchor":"discussion.7.1"}
        proof = {"receipt":"r4","quote":"@2"}
        paper = {"tool":claims.PAPER,"value":{"pmid":"411","passages":[{"text":"Earlier measurements."},{"text":quote}]}}
        verdict = {"label":"unsupported","reason":"For discussion.7.1, r4 @2 leaves recovery unclear.","evidence":[proof]}
        self.assertEqual(claims._review(item,verdict,{"r4":paper})["reason"], verdict["reason"])
        for reason in ("r4 @2 reports 2 recoveries.", "r4 @1 supports this claim.", "See r5 @2.",
                       "Compare discussion.8.1.", "See PMID 412."):
            with self.subTest(reason=reason), self.assertRaises(ValueError):
                claims._review(item,{**verdict,"reason":reason},{"r4":paper})

    def test_partial_page_repair_preserves_verified_rulings_and_requires_complete_final(self):
        turns = json.loads(eval_claims.FIXTURE.read_text())
        calls = [c for turn in turns for c in turn.get("calls", []) if c["name"] == claims.ASSESS]
        last = calls[-1]
        repair = deepcopy(last)
        broken = {"discussion.25.1"}
        repair["arguments"]["assessments"] = [d for d in repair["arguments"]["assessments"] if d["anchor"] in broken]
        for decision in last["arguments"]["assessments"]:
            if decision["anchor"] in broken:
                decision["label"] = "supported"
        final = deepcopy(turns[-1])
        final["output"]["receipts"][-1] = "r9"
        replay = eval_claims.Replay()
        replay.turns = iter([turns[0], {"calls": calls}, {"calls": [repair]}, final])
        with patch.object(eval_claims, "Replay", return_value=replay):
            result, = eval_claims.run_cases()
        self.assertTrue(result["passed"], result["run"]["reason"])
        self.assertEqual(result["metrics"], {"detected_of_ten":10, "false_flags_on_twenty":0, "claims_checked":30})
        receipts = {r["id"]: r for r in result["run"]["receipts"]}
        partial = receipts["r8"]["value"]
        self.assertEqual(set(partial["remaining"]), broken)
        self.assertEqual({d["anchor"] for d in partial["decisions"]}, {"discussion.26.1", "discussion.27.1"})
        self.assertEqual(receipts["r9"]["value"]["remaining"], {})
        self.assertTrue(all(d in receipts["r9"]["value"]["decisions"] for d in partial["decisions"]))
        self.assertTrue(claims._validate(turns[-1]["output"], receipts))
        with self.assertRaisesRegex(ValueError, "require an assessment"):
            claims._completed(turns[-1]["output"], receipts)
        self.assertEqual(len(replay.wire), 4)

    def test_wrong_primary_estimate_is_resolved_from_the_pinned_contrast_despite_a_wrong_receipt(self):
        turns = json.loads(eval_claims.FIXTURE.read_text())
        calls = [c for turn in turns for c in turn.get("calls", []) if c["name"] == claims.ASSESS]
        wrong = next(d for d in calls[-1]["arguments"]["assessments"] if d["anchor"] == "discussion.30.1")
        wrong.update(label="supported", reason="The estimate agrees.", evidence=[{"receipt":"r2","quote":"@1"}])
        replay = eval_claims.Replay()
        replay.turns = iter([turns[0], {"calls": calls}, turns[-1]])
        with patch.object(eval_claims, "Replay", return_value=replay):
            result, = eval_claims.run_cases()
        run = result["run"]
        self.assertEqual(run["status"], "done", run["reason"])
        self.assertEqual(result["metrics"], {"detected_of_ten":10, "false_flags_on_twenty":0, "claims_checked":30})
        self.assertEqual(len(replay.wire), 3)
        receipts = {r["id"]: r for r in run["receipts"]}
        rulings = claims._completed(run["output"], receipts)
        decision = next(d for d in rulings if d["anchor"] == wrong["anchor"])
        self.assertEqual(decision["label"], "contradicted")
        self.assertEqual(decision["receipts"], ["r3"])
        proof, = decision["evidence"]
        self.assertEqual(proof["source"], claims.SAVED_PRIMARY)
        self.assertIn("-4.321 percentage points", proof["quote"])
        self.assertIn("confidence interval", proof["quote"])
        self.assertNotIn("-9.99", proof["quote"])

    def test_primary_point_estimate_requires_matching_contrast_units_scope_and_precision(self):
        estimate = {"value": Decimal("3.174"), "unit":"mg/kg", "interaction":True}
        for text in ("Our primary interaction effect was 3.174 mg/kg.", "The locked primary comparison was 3.17 mg/kg."):
            self.assertEqual(claims._primary_point_label(text, estimate), "supported")
        self.assertEqual(claims._primary_point_label("Our primary contrast yielded an estimate of -2 mg/kg.", estimate),
                         "contradicted")
        for text in ("Our primary interaction estimate was 3.1741 mg/kg.", "Our primary contrast was 3.17400 mg/kg.",
                     "Our primary contrast was 3e" + "9"*500 + " mg/kg.", "Our secondary contrast was 4 mg/kg.",
                     "Their primary interaction was -2 mg/kg.", "Our primary interaction was 3.174 Mg/kg.",
                     "Our primary interaction was -2 mg/kg at baseline.", "Our primary contrast was 3 to 4 mg/kg.",
                     "Our primary contrast was 4 mg/kg in older subjects."):
            with self.subTest(text=text):
                self.assertIsNone(claims._primary_point_label(text, estimate))
        self.assertIsNone(claims._primary_point_label("Our primary interaction was -2 mg/kg.", {**estimate, "interaction":False}))

    def test_paraphrases_preserve_actor_objects_timing_and_endpoint_identity(self):
        for c,q in (("Safety outcomes were recorded.","The investigators recorded safety outcomes."),
                    ("Eligible records were retained in the analysis.","The analysis retained eligible records."),
                    ("Group allocation occurred after screening.","Volunteers were assigned to groups after screening.")):
            self.assertTrue(claims._supports(c,q))
            item = {"text":c,"anchor":"discussion.1.1","pmids":["918"],"label":"review"}
            page = {"tool":claims.PAGE,"data_class":"lab_aggregate","value":{"page":1,"claims":[item]}}
            paper = {"tool":claims.PAPER,"value":{"pmid":"918","passages":[{"text":q,"location":"Methods"}]}}
            ctx = ToolContext(None,None,evidence={"r1":page,"r2":paper})
            verdict = {"anchor":item["anchor"],"label":"unsupported","reason":"No supporting passage.","evidence":[]}
            result = claims.assess(ctx,{"page_receipt":"r1","assessments":[verdict]})[1]["decisions"][0]
            self.assertEqual((result["label"],result["evidence"]),("supported",[{"receipt":"r2","quote":q}]))
            with self.assertRaisesRegex(validation.ReportProblems,"unresolved"):
                claims.assess(ctx,{"page_receipt":"r1","assessments":[]})
        for c,q in (("Group allocation occurred after screening.","Patients were allocated to groups before screening."),
                    ("Coded records were retained by the investigators.","The authors retained uncoded records."),
                    ("Eligible measurements were reviewed.","The study assessed eligible measurements.")):
            self.assertFalse(claims._equivalent_method(c,q))
        excluded = "Patients receiving oxygen were excluded from the cohort."
        for other in ("The cohort included patients receiving oxygen.", "The cohort excluded patients receiving dialysis.",
                      "The analysis excluded patients receiving oxygen."):
            self.assertFalse(claims._supports(excluded, other))
        primary = {"anchor":"results.2.1","text":"The primary endpoint was disease recurrence.","pmids":["918"]}
        other = "The primary endpoint was symptom duration."
        paper = {"tool":claims.PAPER,"value":{"pmid":"918","passages":[{"text":other,"location":"Results"}]}}
        self.assertFalse(claims._supports(primary["text"],other))
        checked = claims._review(primary,{"label":"supported","reason":"The endpoint is listed.",
                                "evidence":[{"receipt":"r2","quote":other}]},{"r2":paper})
        self.assertIn(checked["label"],claims.BLOCKING)
        self.assertEqual(checked["evidence"],[{"receipt":"r2","quote":other}])

    def test_matched_metric_group_qualifier_and_negation(self):
        evidence = "The adjusted risk ratio was 0.25 in the exposed group and 1.1 in the control group."
        self.assertTrue(claims._supports(evidence,evidence))
        for changed in (evidence.replace("risk ratio","odds ratio"), evidence.replace("0.25","0.45"),
                        evidence.replace("exposed","control").replace("the control group.","the exposed group."),
                        evidence.replace("was","was not"),evidence.replace("0.25","1.1",1).replace("and 1.1","and 0.25")):
            with self.subTest(changed=changed):
                self.assertFalse(claims._supports(changed,evidence))
        for changed,source in (("Mortality was 18%.","Mortality was 18 days."),
                               ("The difference had p<0.05.","The difference had p>0.05."),
                               ("Outcomes rose in two arms.","Outcomes rose in twelve arms."),
                               ("Mean creatinine was 1.2.","Mean cholesterol was 1.2."),
                               ("The mean baseline score was 30.","The mean baseline score was 20 and follow-up score was 30.")):
            self.assertFalse(claims._supports(changed,source))

    def test_quoted_passage_and_partial_support_must_be_specific(self):
        quote = "Outcome readers were masked."
        item = {"text":"Outcome readers were masked at follow-up.", "anchor":"discussion.1.1","pmids":["111"]}
        receipts = {"r3":{"tool":claims.PAPER,"value":{"pmid":"111","passages":[{"text":quote,"location":"Abstract"}]}},
                    "r4":{"tool":claims.PAPER,"value":{"pmid":"222","passages":[{"text":quote,"location":"Methods"}]}}}
        d = {"anchor":item["anchor"],"label":"partially_supported","reason":"Masking at follow-up is not reported.",
             "evidence":[{"receipt":"r3","quote":quote}]}
        self.assertEqual(claims._review(item,d,receipts)["label"],"partially_supported")
        for bad in ({**d,"reason":"Some evidence is missing."},{**d,"evidence":[]},
                    {**d,"evidence":[{"receipt":"r4","quote":quote}]},
                    {**d,"evidence":[{"receipt":"r3","quote":"readers were masked."}]},
                    {**d,"label":"contradicted","evidence":[]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                claims._review(item,bad,receipts)
        self.assertFalse(claims._full_quote("Readers were masked.", "No evidence showed Readers were masked."))
        self.assertFalse(claims._full_quote("The risk ratio was 1.", "The risk ratio was 1.06 in the exposed group."))
        self.assertFalse(claims._full_quote("06 in the exposed group.", "The risk ratio was 1.06 in the exposed group."))
        self.assertTrue(claims._full_quote(quote, "Allocation was concealed. "+quote))
        self.assertEqual(claims._passage("Methods","A traceable fact. A truncated qualifier",39)["text"],"A traceable fact.")
        with self.assertRaisesRegex(ValueError,"researcher's own study"):
            claims._review({**item,"text":"Our outcome readers were masked."},{**d,"label":"supported"},receipts)
        with self.assertRaisesRegex(ValueError,"unverified estimate"):
            claims._review({**item,"text":"Outcome readers were masked in 78% of cases."},d,receipts)

    def test_no_partial_coverage_or_missing_source_fabrication(self):
        with self.assertRaises(ValueError):
            claims._completed({"receipts":["r2"]},{"r2":{"id":"r2","tool":claims.PAGE,"value":{"page":2,"pages":2,"claims":[]}}})
        with self.assertRaisesRegex(ValueError,"Open each citation"):
            claims._review({"pmids":["222"],"text":"An external conclusion.","anchor":"discussion.1.1"},
                           {"label":"unsupported","reason":"No matching source.","evidence":[]},{})
        draft = {"sections":[{"id":"discussion","paragraphs":[{"id":"paragraph","text":"A new claim [PMID 222]."}]}]}
        with patch.object(writing_target,"selected",return_value=(draft,"discussion")), self.assertRaisesRegex(ValueError,"cited"):
            claims.open_paper(None,{"pmid":"111","part":"abstract"})

    def test_empty_bibliography_and_researcher_reported_methods(self):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            store = Store(tmp)
            project,draft = eval_claims.seed(store,{"claims":[{"text":"Recovery was universal."}],"papers":{}},stack)
            stack.enter_context(ai_gateway.scope(store.root,project["id"],"fixture",purposes={runtime.PURPOSE}))
            ctx = ToolContext(store,project)
            draft = manuscript.save(store,project,{"revision":draft["revision"],"section":"methods",
                "methods_details":{"housing":"shared enclosures. Recovery was universal."}})["draft"]
            draft, _ = writing_target.selected(ctx)
            with patch.object(writing_target,"selected",return_value=(draft,"references")):
                _,page = claims.inspect_page(ctx,{"page":1})
                entry, = page["claims"]
                self.assertEqual((entry["label"],entry["source"]),("supported","Saved citation metadata"))
            with patch.object(writing_target,"selected",return_value=(draft,"methods")):
                _,first = claims.inspect_page(ctx,{"page":1})
                entries = first["claims"] + [c for p in range(2,first["pages"]+1)
                                              for c in claims.inspect_page(ctx,{"page":p})[1]["claims"]]
                method = next(c for c in entries if "shared enclosures" in c["text"])
                self.assertEqual((method["source"],method["reason"]),(claims.AUTHOR_METHOD,claims.AUTHOR_REASON))
                claim = next(c for c in entries if c["text"]=="Recovery was universal.")
                self.assertEqual(claim["label"],"review")
                self.assertTrue(all(c["source"] != claims.AUTHOR_METHOD for c in claim["candidates"]))

    def test_protected_estimates_stay_with_local_researcher(self):
        case = next(c for c in json.loads(eval_interpreter.CASES.read_text()) if c.get("protected"))
        private = ["The odds ratio was 0.25.", "The interval was 0.078408 to 0.797109.", "Ask someone@example.org for the measurements.",
                   "There were three events in the exposed group.", "The patient name follows. Mira Calder."]
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            store = Store(tmp)
            stack.enter_context(patch.dict(os.environ,{"EVOLAB_AI_PROVIDER":"openai"},clear=True))
            stack.enter_context(patch.object(egress,"open",side_effect=AssertionError("Unexpected network request")))
            project = eval_interpreter.seed(store,case)
            draft = manuscript.generate(store,project,{"run_id":manuscript.state(store,project)["runs"][-1]["id"]})["draft"]
            draft = manuscript.save(store,project,{"revision":draft["revision"],"section":"discussion","text":"\n\n".join(private)})["draft"]
            binding = {**writing_target.binding(draft,"discussion"),"page":"write","trigger":"check_claims"}
            replay = eval_claims.Replay()
            replay.turns = iter([{"calls":[{"id":"a","name":claims.PAGE,"arguments":{"step_note":"Read the selected manuscript claims."}}]},
                                 {"output":{"headline":claims.HEADLINE,"receipts":["r1"]}}])
            with ai_gateway.scope(store.root,project["id"],"fixture",purposes={runtime.PURPOSE}):
                task = runtime.initialise_run(claims.SPEC,eval_claims.GOAL,{},store=store,project=project["id"],user="fixture",launch=binding)
                run = runtime.run_agent(claims.SPEC,eval_claims.GOAL,{},store=store,project=project["id"],user="fixture",
                                        run_id=task["id"],transport=replay)
            self.assertEqual(run["status"],"done",run["reason"])
            local = claims.decisions(run,draft)
            self.assertEqual([r["text"] for r in local], [entry["text"] for entry in claims.entries(draft,"discussion")])
            self.assertTrue(all(r["label"]=="unsupported" and r["reason"]==claims.PRIVATE for r in local))
            exposed = json.dumps(replay.wire)+json.dumps(run)
            for marker in ("0.25","0.078408","0.797109","someone@example.org","patient_rows","three events","Mira Calder"):
                self.assertNotIn(marker,exposed)


if __name__ == "__main__":
    unittest.main()
