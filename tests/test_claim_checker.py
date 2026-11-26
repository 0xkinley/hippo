"""Regression checks for manuscript evidence, quantitative scope and disclosure."""
from contextlib import ExitStack
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from evolab import ai_gateway, egress, manuscript
from evolab.agents import claims, runtime, writing_target
from evolab.agents.contracts import ToolContext
from evolab.storage import Store
from scripts import eval_claims, eval_interpreter


class ClaimCheckerTests(unittest.TestCase):
    def test_replayed_human_manuscript_benchmark(self):
        result, = eval_claims.run_cases()
        self.assertTrue(result["passed"], result["run"]["reason"])
        self.assertEqual(result["metrics"], {"detected_of_ten":10,"false_flags_on_twenty":0,"claims_checked":30})
        self.assertEqual(claims.SPEC.model_tier,"strong")
        self.assertLess(result["run"]["tree_cost_usd"], .05)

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
