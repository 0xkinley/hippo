from itertools import product
import json
import os
import unittest
from unittest.mock import patch

from evolab import ai_gateway, know_job, lifecycle, openai_review, screening
from evolab.agents import appraisal, evo, literature, runtime, tools, validation
from evolab.agents.contracts import ToolContext
from evolab.storage import read_json, write_json


# Synthetic Methods snippets make each domain and its expected judgement independently inspectable.
ANIMAL = {
    "Sequence generation": ("low", "Allocation used a computer-generated random sequence."),
    "Baseline balance": ("low", "Baseline group weights were balanced."),
    "Allocation concealment": ("low", "Group allocations were concealed until assignment."),
    "Random housing": ("low", "Animals were distributed randomly across cages."),
    "Caregiver blinding": ("high", "Caregivers knew the assigned intervention."),
    "Random outcome assessment": ("low", "Outcome collection order was randomised."),
    "Outcome assessor blinding": ("low", "Outcome assessors were blinded to assignment."),
    "Incomplete outcome data": ("low", "All enrolled animals contributed endpoint data."),
    "Selective reporting": ("low", "All prespecified endpoints were reported."),
    "Other bias": ("unclear", "Husbandry conditions are described in the appendix."),
}
CLINICAL = {
    "Selection": ("low", "The cohort included consecutive adult patients at admission."),
    "Comparability": ("high", "Estimates were unadjusted for baseline severity."),
    "Outcome or exposure ascertainment": ("low", "Independent reviewers confirmed outcomes from charts."),
}


class QualityAppraisalTests(unittest.TestCase):
    def setUp(self):
        from test_lifecycle import LifecycleTests
        self.api = LifecycleTests()
        self.addCleanup(self.api.doCleanups)
        self.api.setUp()
        self.store = self.api.store
        self.enterContext(patch.dict(os.environ, {"EVOLAB_AI_PROVIDER":"openai",
                                   "EVOLAB_AI_CALLS_PER_MINUTE_PER_USER":"100"}, clear=True))
        project = lifecycle.create(self.store, "Which studies report cardiac outcomes?")
        self.project = lifecycle.confirm(self.store, project["id"], {"fields":self.api.fields, "query":"cardiac outcomes"})
        self.pid = project["id"]
        self.review = self.store.root / "review-plans" / self.project["review_id"]
        self.records, decisions = [], {}
        for pmid, design, population in (("61","animal study","animal"), ("62","observational study","human"),
                                          ("63","randomized trial","human")):
            row = {"pmid":pmid, "digest":"seed-" + pmid, "title":"Synthetic " + design, "abstract":["Public study."],
                   "journal":"", "author":"", "date":""}
            self.records.append(row)
            decisions[pmid] = {"status":"included", "digest":row["digest"], "reason":"Eligible", "design":design,
                               "population":population, "producer":"EvoLab screening", "version":screening.VERSION,
                               "by":openai_review.by("gpt-4.1-mini")}
        write_json(self.review / "pubmed.json", {"query":self.project["query"], "records":self.records,
                                               "searched_at":"saved", "translation":""})
        write_json(self.review / "screening.json", {"query":self.project["query"], "decisions":decisions})

    @staticmethod
    def judgements(domains, receipt="r2"):
        return [{"domain":domain,"quote":quote,"risk":risk,"reason":quote,"location":"Methods","receipt":receipt}
                for domain, (risk, quote) in domains.items()]

    @staticmethod
    def sections(pmid):
        domains = ANIMAL if pmid == "61" else CLINICAL
        return "PMC" + pmid, [{"location":"Methods", "text":" ".join(q for _, q in domains.values()), "cells":[]}]

    def replay(self, pmid, domains, *, tool_less=False, skip_assessment=False, classifications=(None,)):
        failed = domains is None
        actions = [("appraisal_sources", {"offset":0}), ("read_full_text", {"pmid_or_pmcid":pmid,"section":"Methods"})]
        if not failed and not skip_assessment:
            actions.extend(("assess_bias", {"pmid":pmid, "judgements":self.judgements(domains), "classification":classification})
                           for classification in classifications)
        final = {"receipts":["r1" if failed else "r3"], "headline":appraisal.UNASSESSED if failed else
                 "Review the source-linked bias judgements."}
        def text(ctx, identifier):
            if failed:
                raise ValueError("The article has no accessible full text.")
            return self.sections(identifier)
        return self.run_actions(actions, final, text, tool_less=tool_less)

    def run_actions(self, actions, final, sections, *, tool_less=False):
        responses = []
        for i, (name, args) in enumerate(actions):
            args["step_note"] = "Check the source evidence."
            responses.append([{"type":"function_call", "call_id":f"fixture_{i}", "name":name, "arguments":json.dumps(args)}])
        if tool_less:
            responses.extend([[], []])
        else:
            responses.append([{"type":"message","content":[{"type":"output_text","text":json.dumps(final)}]}])
        turns = iter(responses)
        def send(method, url, payload, timeout):
            self.assertFalse(payload["store"])
            return {"status":"completed", "model":"gpt-4.1-mini", "output":next(turns),
                    "usage":{"input_tokens":700,"output_tokens":80}}
        with ai_gateway.scope(self.store.root, self.pid, "fixture", purposes={evo.PURPOSE}), patch.object(literature, "article_sections", sections):
            return runtime.run_agent(appraisal.make_spec(), "Review risk of bias.", {"page":"know"},
                                     store=self.store, project=self.pid, user="fixture", transport=send)

    def findings(self):
        code, result = self.api.request("/" + self.pid + "/findings")
        self.assertEqual(code, 200, result)
        return result

    def test_independent_study_frameworks_and_stale_know_summary(self):
        self.assertNotIn("appraisal", self.findings())
        for pmid, framework, domains in (("61", "SYRCLE", ANIMAL), ("62", appraisal.NOS_NAME, CLINICAL)):
            run = self.replay(pmid, domains)
            self.assertEqual(run["status"], "done", run["reason"])
            record = run["receipts"][-1]["value"]
            self.assertEqual((record["pmid"], record["framework"], record["risk"]), (pmid, framework, "high"))
            self.assertEqual({j["domain"]:j["quote"] for j in record["judgements"]}, {d:q for d, (_, q) in domains.items()})
        result = self.findings()["appraisal"]
        self.assertEqual((result["assessed"], result["high"], result["included"]), (2, 2, 3))
        self.assertTrue(result["attempted"])
        # A reviewer changes the screened citation, keeping its public ID and eligibility.
        path = self.review / "pubmed.json"
        snapshot = read_json(path)
        snapshot["records"][0]["digest"] = "changed abstract"
        write_json(path, snapshot)
        state = read_json(self.review / "screening.json")
        state["decisions"]["61"]["digest"] = "changed abstract"
        write_json(self.review / "screening.json", state)
        after = self.findings()["appraisal"]
        self.assertEqual([p["pmid"] for p in after["studies"]], ["62"])
        self.assertEqual((after["assessed"], after["included"]), (1, 3))
        changed = {**self.project, "review_id":"a-new-search"}
        self.assertFalse(appraisal.summary(self.store, changed, know_job.included_sources(self.store, self.project))["attempted"])

    def test_rejects_wrong_source_invented_quote_domain_and_unsupported_values(self):
        pmid = "61"
        full_text = {"tool":"read_full_text","arguments":{"pmid_or_pmcid":pmid}, "value":{"sections":self.sections(pmid)[1]}}
        ctx = ToolContext(self.store, self.project, evidence={"r2":full_text})
        for change, error in (({"quote":"Animals were not randomised."}, "exact quote"),
                              ({"quote":" "}, "substantive"), ({"reason":"There were 172 rats."}, "number 172"),
                              ({"domain":"Selection"}, "every domain"), ({"reason":"PMID 1000"}, "PMID reference")):
            checks = self.judgements(ANIMAL)
            checks[0].update(change)
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, error):
                appraisal.assess(ctx, {"pmid":pmid,"judgements":checks})
        with self.assertRaisesRegex(ValueError, "paper by PMID"):
            appraisal.assess(ctx, {"pmid":"62", "judgements":self.judgements(CLINICAL)})
        with self.assertRaisesRegex(ValueError, "eligible animal"):
            appraisal.assess(ctx, {"pmid":"63", "judgements":self.judgements(CLINICAL)})
        with self.assertRaisesRegex(ValueError, "included publication"):
            appraisal.assess(ctx, {"pmid":"64", "judgements":self.judgements(CLINICAL)})

    def test_unclassified_human_cohort_needs_source_evidence_and_accepts_a_table_cell(self):
        state = read_json(self.review / "screening.json")
        state["decisions"]["62"].update(design="", population="")
        write_json(self.review / "screening.json", state)
        sections = self.sections("62")[1]
        quote = CLINICAL["Comparability"][1]
        sections[0]["cells"] = [{"location":"Table A, adjustment", "text":quote}]
        ctx = ToolContext(self.store, self.project, evidence={"r2":{"tool":"read_full_text",
            "arguments":{"pmid_or_pmcid":"62"}, "value":{"sections":sections}}})
        args = {"pmid":"62", "judgements":self.judgements(CLINICAL)}
        args["judgements"][1]["location"] = "Table A, adjustment"
        assessment = appraisal.assess(ctx, args)
        self.assertEqual(assessment["framework"], appraisal.NOS_NAME)
        self.assertEqual(assessment["classification"], {"receipt":"r2", "location":"Methods", "quote":CLINICAL["Selection"][1]})
        self.assertEqual(assessment["judgements"][1]["location"], "Table A, adjustment")
        sections[0]["text"] = "No design is given."
        self.assertEqual(appraisal.assess(ctx, args)["reason"], appraisal.NO_DESIGN)
        sections[0]["cells"].append({"location":"Table B", "text":"Rats were allocated to experimental groups."})
        animal = appraisal._source_result({"pmid":"62"}, appraisal.FULL_TEXT, sections)
        self.assertEqual(animal["framework"], "SYRCLE")
        self.assertEqual(appraisal._design_evidence({}, animal)[1],
                         {"location": "Table B", "quote": "Rats were allocated to experimental groups."})

    def test_fallback_quotes_resolve_to_their_verbatim_passage(self):
        abstract = "The cohort included consecutive adult patients at admission. Estimates were unadjusted for baseline ‘severity’."
        fallback = {"tool":appraisal.SOURCE_TOOL, "arguments":{"pmid":"62"}, "value":{"pmid":"62",
                    "basis":appraisal.SAVED_SCOPE, "sections":[{"location":"Abstract", "text":abstract, "cells":[]}]}}
        # The source label instead of the passage, plus changed spacing and straight quote marks.
        item = {"receipt":"r2", "location":appraisal.SAVED_SCOPE, "quote":"unadjusted  for baseline 'severity'"}
        appraisal._quoted(fallback["value"], item)
        self.assertEqual((item["location"], item["quote"]), ("Abstract", "unadjusted for baseline ‘severity’"))
        with self.assertRaisesRegex(ValueError, "Locations in this receipt: Abstract"):
            appraisal._quoted(fallback["value"], {"receipt":"r2", "location":"Abstract", "quote":"adjusted for baseline severity"})
        # Abstract-only evidence cannot support "unclear"; an undescribed domain is not assessable.
        judgements = [
            {"domain":"Selection","risk":"low","reason":"Consecutive admissions.","receipt":"r2","location":"Abstract",
             "quote":"consecutive adult patients at admission"},
            {"domain":"Comparability","risk":"high","reason":"Unadjusted comparison.","receipt":"r2","location":"Abstract",
             "quote":"unadjusted for baseline"},
            {"domain":"Outcome or exposure ascertainment","risk":"unclear","reason":"Ascertainment is not described.",
             "receipt":"r2","location":"Abstract","quote":"The cohort included consecutive adult patients"}]
        ctx = ToolContext(self.store, self.project, evidence={"r2":fallback})
        with self.assertRaisesRegex(ValueError, "Abstract and saved extraction evidence.*not assessable"):
            appraisal.assess(ctx, {"pmid":"62", "judgements":judgements})
        judgements[2].update(risk=appraisal.NOT_ASSESSABLE, location=appraisal.SAVED_SCOPE, quote="")
        self.assertEqual(appraisal.assess(ctx, {"pmid":"62", "judgements":judgements})["risk"], "high")
        # Full-text quotes also resolve to the verified passage.
        full_text = {"tool":"read_full_text","arguments":{"pmid_or_pmcid":"62"},
                     "value":{"sections":[{"location":"Methods", "text":abstract, "cells":[]}]}}
        item = {"receipt":"r2", "location":"Results", "quote":"consecutive adult patients"}
        appraisal._quoted(full_text["value"], item)
        self.assertEqual(item["location"], "Methods")

    def test_inaccessible_full_text_remains_unassessed(self):
        run = self.replay("61", None)
        self.assertEqual(run["status"], "done", run["reason"])
        self.assertFalse(any(r["tool"] == "assess_bias" for r in run["receipts"]))
        summary = self.findings()["appraisal"]
        self.assertEqual((summary["assessed"], summary["high"], summary["included"]), (0, 0, 3))
        self.assertTrue(summary["attempted"])

    def test_model_can_repair_missing_and_wrong_classification_receipts(self):
        state = read_json(self.review / "screening.json")
        state["decisions"]["62"].update(design="", population="")
        write_json(self.review / "screening.json", state)
        valid = {"receipt":"r2", "location":"Methods", "quote":CLINICAL["Selection"][1]}
        for classification in (None, {**valid, "receipt":"r1"}, valid):
            with self.subTest(classification=classification):
                run = self.replay("62", CLINICAL, classifications=(classification,))
                self.assertEqual(run["status"], "done", run["reason"])
                self.assertFalse(any(step["status"] == "error" for step in run["steps"]))
                self.assertEqual(run["receipts"][-1]["value"]["classification"], valid)
                self.assertEqual(run["output"]["receipts"], ["r3"])

    def test_full_rating_table_at_tool_boundary(self):
        tool = tools.REGISTRY["assess_bias"]
        for basis, risk, has_quote, mentions_gap in product(
                (appraisal.FULL_TEXT, appraisal.SAVED_SCOPE), ("low", "high", "unclear", "not assessable"),
                (True, False), (True, False)):
            with self.subTest(basis=basis, risk=risk, quote=has_quote, mentions_gap=mentions_gap):
                full = basis == appraisal.FULL_TEXT
                section = "Methods" if full else "Abstract"
                sections = [{**self.sections("62")[1][0], "location": section}]
                ctx = ToolContext(self.store, self.project, evidence={"r2":{"tool":appraisal.SOURCE_TOOL,
                    "arguments":{"pmid":"62"}, "value":{"pmid":"62", "basis":basis, "sections":sections}}})
                judgements = self.judgements(CLINICAL)
                for item in judgements:
                    item["location"] = section
                item = judgements[0]
                item.update(risk=risk, quote=item["quote"] if has_quote else "",
                            reason="Other details were not reported." if mentions_gap else "Selection reviewed.")
                if risk == "not assessable":
                    item["location"] = appraisal.SAVED_SCOPE
                args = {"pmid":"62", "judgements":judgements}
                validation.validate(args, tool.input_schema)
                allowed = ((risk in ("low", "high") and has_quote) or (full and risk == "unclear") or
                           (not full and risk == "not assessable" and not has_quote))
                if allowed:
                    result = tool.handler(ctx, args).value
                    validation.validate(result, tool.output_schema)
                    self.assertEqual(result["judgements"][0]["risk"], risk)
                else:
                    with self.assertRaises(validation.ReportProblems) as rejected:
                        tool.handler(ctx, args)
                    for problem in rejected.exception.problems:
                        self.assertIn("use unclear" if full else "use not assessable", problem)

    def test_live_appraisal_mistakes_finish_within_turn_budget(self):
        state = read_json(self.review / "screening.json")
        state["decisions"]["62"].update(design="", population="")
        write_json(self.review / "screening.json", state)
        snapshot = read_json(self.review / "pubmed.json")
        snapshot["records"][1]["abstract"] = []
        write_json(self.review / "pubmed.json", snapshot)

        mistakes = ("missing classification", "partial legacy classification", "wrong location",
                    "numbers in reason", "no evidence", "unsupported number", "invented quote", "wrong paper",
                    "blank reason")
        rejected_inputs = {"unsupported number": {"reason":"Enrolled 173 patients."}, "blank reason": {"reason":" "},
                           "invented quote": {"quote":"Never enrolled patients."}, "wrong paper": {"receipt":"r3"}}
        for mistake in mistakes:
            with self.subTest(mistake=mistake):
                def sections(ctx, identifier):
                    if mistake == "no evidence":
                        raise ValueError("Unavailable")
                    pmcid, passages = self.sections(identifier)
                    passages[0]["cells"].append({"location":"Table A", "text":"The sample included 172 patients across 2 studies."})
                    return pmcid, passages

                checks = self.judgements(CLINICAL)
                actions = [("appraisal_sources", {"offset":0}), (appraisal.SOURCE_TOOL, {"pmid":"62"})]
                if mistake == "wrong location":
                    checks[0]["location"] = "Results"
                if mistake == "numbers in reason":
                    checks[0]["reason"] = "PMID 62 included 172 patients across 2 studies."
                if mistake == "no evidence":
                    checks = []
                if mistake in rejected_inputs:
                    if mistake == "wrong paper":
                        actions.append((appraisal.SOURCE_TOOL, {"pmid":"61"}))
                    wrong = [{**checks[0], **rejected_inputs[mistake]}, *checks[1:]]
                    actions.append(("assess_bias", {"pmid":"62", "judgements":wrong}))
                args = {"pmid":"62", "judgements":checks}
                if mistake == "partial legacy classification":
                    args["classification"] = {"receipt":"r1"}
                actions.append(("assess_bias", args))
                no_evidence = mistake == "no evidence"
                expected = {"headline":appraisal.UNASSESSED if no_evidence else appraisal.REVIEWED,
                            "receipts":["r1" if no_evidence else f"r{len(actions)}"]}
                run = self.run_actions(actions, expected, sections)
                self.assertEqual(run["status"], "done", run["reason"])
                self.assertEqual(run["output"], expected)
                self.assertLessEqual(sum(step["tool"] is None for step in run["steps"]), appraisal.make_spec().max_steps)
                rejected = [step for step in run["steps"] if step["status"] == "error"]
                self.assertLessEqual(len(rejected) + len(run["validation_errors"]), 2)
                self.assertEqual(len(rejected), int(mistake in rejected_inputs))
                value = run["receipts"][-1]["value"]
                if no_evidence:
                    self.assertEqual(value["reason"], appraisal.NO_EVIDENCE)
                    self.assertEqual(run["receipts"][1]["value"]["guidance"], appraisal.NO_EVIDENCE)
                else:
                    self.assertEqual(value["framework"], appraisal.NOS_NAME)
                    self.assertEqual(value["classification"]["quote"], CLINICAL["Selection"][1])
                    self.assertEqual(value["judgements"][0]["location"], "Methods")

    def test_tool_less_turns_close_checked_report_or_explain_why_it_stopped(self):
        checked = self.replay("62", CLINICAL, tool_less=True)
        self.assertEqual(checked["status"], "done")
        self.assertEqual(checked["output"], {"headline": appraisal.REVIEWED, "receipts": ["r3"]})
        self.assertEqual([step["status"] for step in checked["steps"][-2:]], ["error", "error"])

        incomplete = self.replay("62", CLINICAL, tool_less=True, skip_assessment=True)
        self.assertEqual(incomplete["status"], "failed")
        self.assertIn("checked evidence to finish a report", incomplete["reason"])
        self.assertIsNone(incomplete["output"])
