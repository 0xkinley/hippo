"""Panel evidence, real gateway replay, revision binding and human checklist decisions."""
from copy import deepcopy
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from evolab import ai_gateway, clinical_design, clinical_workflow, egress, lab_workflow, lifecycle, manuscript
from evolab.agents import evo, panel, runtime, validation, writing_target
from evolab.agents.contracts import ToolContext
from evolab.storage import Store, read_json, write_json
from scripts import eval_panel
from tests import lab_demo
from tests.clinical_fixtures import APPROVED, reference


class ReviewerPanelTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ,{"EVOLAB_AI_PROVIDER":"openai","EVOLAB_AI_MODEL_STRONG":"gpt-4.1",
            "EVOLAB_AI_CALLS_PER_MINUTE_PER_USER":"60"},clear=True))

    def review(self,kind="cardio"):
        project, replay = eval_panel.demo(self.store,kind)
        run = eval_panel.execute(self.store,project,send=replay)
        self.assertEqual(run["status"],"done",run["reason"])
        return project,run,replay

    def test_plant_benchmarks_use_three_blind_strong_siblings_and_merge_the_same_concern(self):
        for result in eval_panel.run_cases():
            with self.subTest(case=result["case"]):
                self.assertTrue(result["passed"],result["run"]["reason"])
                self.assertEqual(result["metrics"],{"major_flaws_found":5,"planted":5,"merged_issues":5,"lenses":3})
                self.assertEqual({c["name"] for c in result["children"]},set(panel.NAMES))
                for child in result["children"]:
                    self.assertEqual((child["model"],child["model_tier"],child["parent_run"]),
                                     ("gpt-4.1","strong",result["run"]["id"]))
                    self.assertTrue(all(r["tool"] in {panel.DRAFT_TOOL,panel.SECTION_TOOL} for r in child["receipts"]))

    def test_cardio_synthesis_explains_issue_codes_and_consequence_based_severity(self):
        # In the live review an unsupported conclusion was recognised as
        # mechanistic yet considered minor. The relevance lens used its own
        # name as the issue code for unrelated kinds of inference.
        _, _, replay = self.review()
        payloads = map(json.loads, replay.requests)
        reports = [p for p in payloads if not p["tools"] and
                   any("You are the " + label in p["instructions"] for label, _ in panel.LENSES.values())]
        self.assertEqual(len(reports), len(panel.LENSES))
        for payload in reports:
            fields = payload["text"]["format"]["schema"]["properties"]
            code = fields["major_issues"]["items"]["properties"]["code"]
            self.assertEqual(code["enum"], list(panel.CODES))
            for concept in ("unstudied species", "biological explanation", "proxy", "patient importance"):
                self.assertIn(concept, code["description"])
            self.assertIn("conclusion that must change", fields["major_issues"]["description"])
            self.assertIn("interpretation and applicability intact", fields["minor_issues"]["description"])

    def test_clinical_relevance_repairs_the_saved_overlong_summary_and_finishes_the_parent(self):
        path = eval_panel.ROOT / "evals/agents/live-runs/2026-11-27/220643Z-b952/sweep-continuation/panel-clinical-reviewer-panel.json"
        failed = next(c for c in json.loads(path.read_text())["children"] if c["agent"] == "relevance_reviewer")
        project, replay = eval_panel.demo(self.store, "clinical")
        draft = failed["final_draft"]
        repaired = {**draft, "summary": replay.reviews["relevance_reviewer"]["summary"]}
        replay.reviews["relevance_reviewer"] = repaired
        attempts = []

        def send(method, url, payload, timeout):
            if payload["tools"] or "You are the " + panel.LENSES["relevance_reviewer"][0] not in payload["instructions"]:
                return replay(method, url, payload, timeout)
            attempts.append(payload)
            report = draft if len(attempts) == 1 else repaired
            return replay._response(payload, [{"type":"message", "content":[{"type":"output_text", "text":json.dumps(report)}]}])

        root = eval_panel.execute(self.store, project, send=send)
        self.assertEqual(root["status"], "done", root["reason"])
        self.assertEqual(len(attempts), 2)
        self.assertIn("shorten to a brief sentence", str(attempts[1]["input"]))
        children = [runtime.load_run(self.store, project["id"], key) for key in root["children"]]
        child = next(c for c in children if c["name"] == "relevance_reviewer")
        self.assertEqual(child["output"], repaired)
        self.assertEqual(len(child["receipts"]), 1)

    def test_parent_receives_each_disagreement_as_a_pair_of_attributed_receipts(self):
        # The saved cardio run's three validated reviews included two different recommendations.
        spec = evo.writing_spec()
        receipts = {}
        for ref, author, verdict in (("r8", "relevance_reviewer", "insufficient evidence"),
                                     ("r4", "methods_reviewer", "major revision"),
                                     ("r2", "domain_reviewer", "major revision")):
            receipts[ref] = {"id": ref, "tool": "call_subagent", "value": {
                "name": author, "status": "done", "output": {"headline": author + " headline", "recommendation": verdict}}}
        evidence = spec.synthesis_evidence(receipts)
        self.assertEqual({tuple(c["receipts"]) for c in evidence["conflicts"]}, {("r8","r4"), ("r8","r2")})
        report = {"headline": "Manuscript review", "next_action": "Review the findings and receipts in Write.",
                  "findings": evidence["findings"], "conflicts": evidence["conflicts"], "proposals": []}
        validation.check_final(report, spec, receipts)
        writing_target.validate_parent(report, receipts)
        # A completed panel cannot credit disagreement between two reviewers who agreed.
        report["conflicts"] = [{"text": "The reviewers differ on the recommendation.",
                                "agents": ["methods_reviewer", "domain_reviewer"], "receipts": ["r4", "r2"]}]
        with self.assertRaisesRegex(ValueError, "differing recommendations"):
            writing_target.validate_parent(report, receipts)

    def test_strong_repair_keeps_identical_headlines_bound_to_individual_reviewers(self):
        project, replay = eval_panel.demo(self.store, "cardio")
        for review in replay.reviews.values():
            review["headline"] = "Review the manuscript before submission."
        replay.reviews["relevance_reviewer"]["recommendation"] = "insufficient evidence"
        parent_calls = []

        def send(method, url, payload, timeout):
            if "The selected manuscript checks have already run." not in payload["instructions"]:
                return replay(method, url, payload, timeout)
            parent_calls.append(payload)
            block = payload["input"][0]["content"].split("\n", 1)[1].rsplit("\n", 1)[0]
            evidence = json.loads(block)
            findings = evidence["findings"]
            if len(parent_calls) == 1:
                findings[0]["receipts"].append(findings[1]["receipts"][0])
            report = {"headline": "Manuscript review", "findings": findings, "conflicts": evidence["conflicts"],
                      "proposals": [], "next_action": "Review the findings and receipts in Write."}
            return replay._response(payload, [{"type": "message", "content": [
                {"type": "output_text", "text": json.dumps(report)}]}])

        run = eval_panel.execute(self.store, project, send=send)
        self.assertEqual(run["status"], "done", run["reason"])
        self.assertEqual([c["model"] for c in parent_calls], ["gpt-4.1", "gpt-4.1"])
        self.assertIn("rejected_draft", str(parent_calls[-1]["input"]))
        self.assertEqual({f["agent"] for f in run["output"]["findings"]}, set(panel.NAMES))
        self.assertEqual(len(run["output"]["conflicts"]), 2)

    def test_review_responses_are_idempotent_scoped_and_exported_with_both_receipts(self):
        project,run,_ = self.review()
        path=manuscript._location(self.store,project)
        before=manuscript._current(path)
        state=panel.status(self.store,project)
        duplicate=next(i for i in state["issues"] if len(i["sources"])==2)
        self.assertEqual(duplicate["paragraph_id"],manuscript._section(before,"discussion")["paragraphs"][0]["id"])
        payload={"revision":state["revision"],"run_id":run["id"],"issue_id":duplicate["id"],
                 "decision":"rebutted","reason":"External validity is addressed in the discussion."}
        after=panel.respond(self.store,project,payload)
        item=next(i for i in after["issues"] if i["id"]==duplicate["id"])
        self.assertEqual(item["response"]["reason"],payload["reason"])
        self.assertEqual(after,panel.respond(self.store,project,payload))
        self.assertEqual(before,manuscript._current(path))
        for bad in ({**payload,"reason":" "},{**payload,"revision":-1},{**payload,"issue_id":"abc"},
                    {**payload,"run_id":"bb"*8},{**payload,"decision":"fixed"}):
            with self.assertRaises(ValueError):
                panel.respond(self.store,project,bad)
        exported=panel.checklist(self.store,project,before["revision"])
        for term in ("Before you submit",payload["reason"],"Author response · pending",
                     *(s["run_id"] for s in duplicate["sources"]),*(s["comment"] for s in duplicate["sources"])):
            self.assertIn(term,exported)
        other=lifecycle.create(self.store,"A different study?")
        with self.assertRaises(ValueError):
            panel.respond(self.store,other,payload)
        intro = manuscript._section(before,"introduction")
        manuscript.save(self.store,project,{"section":"introduction","revision":state["revision"],
            "text":"\n\n".join([*(r["text"] for r in intro["paragraphs"]),"The findings concern this mouse study."])})
        changed = panel.status(self.store,project)
        self.assertEqual((changed["state"],changed["reviewed_revision"]),("outdated",before["revision"]))
        self.assertTrue(all("paragraph_id" not in i and "figure_id" not in i for i in changed["issues"]))
        issue = next(i for i in changed["issues"] if not i["response"])
        fixed = {**payload,"issue_id":issue["id"],"decision":"fixed","reason":"I clarified the study population."}
        with self.assertRaises(ValueError):
            panel.respond(self.store,project,fixed)
        panel.respond(self.store,project,{**fixed,"revision":changed["revision"]})
        old_report = panel.checklist(self.store,project,changed["revision"])
        self.assertIn("earlier wording",old_report)
        self.assertIn(fixed["reason"],old_report)
        with self.assertRaises(ValueError):
            panel.checklist(self.store,project,before["revision"])
        second = eval_panel.execute(self.store,project,send=eval_panel.Replay("cardio"))
        self.assertEqual(second["status"],"done",second["reason"])
        new = panel.status(self.store,project)
        self.assertEqual((new["state"],new["run_id"]),("ready",second["id"]))
        self.assertTrue(all(i["response"] is None for i in new["issues"]))
        new_report = panel.checklist(self.store,project,new["revision"])
        self.assertIn("Responses to a previous panel",new_report)
        for term in (fixed["reason"], payload["reason"], run["id"]):
            self.assertIn(term,new_report)

    def test_panel_checklist_hides_reviewer_models_and_retains_the_source_and_response(self):
        project, root, _ = self.review()
        path = runtime.run_path(self.store, project["id"], root["children"][0])
        child = read_json(path)
        child["model"] = "pilot"
        child["output"]["summary"] = "Report supplied by gpt-4.1 and Azure."
        issue = child["output"]["major_issues"][0]
        issue.update(action="See the pilot assessment.", comment="Reviewed by claude-3.")
        write_json(path, child)
        view = panel.status(self.store, project)
        selected = next(item for item in view["issues"] if item["code"] == issue["code"] and item["anchor"] == issue["anchor"])
        reply = "We clarified the pilot cohort."
        panel.respond(self.store, project, {"run_id":root["id"], "issue_id":selected["id"], "revision":view["revision"],
                                            "decision":"rebutted", "reason":reply})
        checklist = panel.checklist(self.store, project)
        self.assertNotRegex(checklist, r"(?i)gpt-|claude-|gemini|llama|openai|azure|bedrock|ollama|pilot assessment")
        self.assertIn(reply, checklist)
        self.assertIn(panel._plain(issue["quote"]), checklist)
        self.assertEqual(read_json(path), child)

    def test_different_anchors_are_distinct_and_merged_reviews_preserve_disagreement(self):
        project,run,_=self.review("clinical")
        draft=manuscript._current(manuscript._location(self.store,project))
        children={child["name"]:child for key in run["children"]
                  if (child:=runtime.load_run(self.store,project["id"],key))}
        dissent=deepcopy(children["relevance_reviewer"])
        disputed=dissent["output"]["major_issues"].pop(0)
        dissent["output"]["minor_issues"]=[disputed]
        children["relevance_reviewer"]=dissent
        _,issues=panel.merge(draft,children)
        dispute=next(i for i in issues if i["code"]=="causal_claim")
        self.assertEqual(dispute["severity"],"major")
        self.assertEqual({s["severity"] for s in dispute["sources"]},{"minor","major"})
        record=deepcopy(dissent)
        record["output"]["minor_issues"].append({**disputed,"anchor":"discussion-p3"})
        _,issues=panel.merge(draft,{**children,record["name"]:record})
        self.assertEqual(len([i for i in issues if i["code"]=="causal_claim"]),2)

    def test_reviewer_rejects_invented_anchors_wrong_quotes_and_untraceable_quantities(self):
        project,run,_=self.review()
        child=next(runtime.load_run(self.store,project["id"],c) for c in run["children"]
                   if runtime.load_run(self.store,project["id"],c)["name"]=="methods_reviewer")
        receipts={r["id"]:r for r in child["receipts"]}
        for edits in ({"anchor":"methods-p9"},{"quote":"Invented passage."},{"receipts":["wrong"]},
                      {"comment":"The estimated risk ratio was 19.87."}):
            with self.subTest(edits=edits):
                invalid=deepcopy(child["output"])
                invalid["major_issues"][0].update(edits)
                with self.assertRaises(ValueError):
                    validation.check_final(invalid, panel.SPECS[0], receipts)
                    panel._validate(invalid, receipts)
        with self.assertRaises(ValueError):
            panel._validate({**child["output"],"recommendation":"ready for author review"},receipts)
        with self.assertRaises(ValueError):
            validation.check_final({**child["output"],"summary":"The estimate was 819.349."},panel.SPECS[0],receipts)

    def test_figure_anchor_points_to_figure_and_keeps_the_separate_section_paragraph(self):
        project=eval_panel.seed(self.store,"cardio")
        figure={"id":"local-image-id","title":"Endpoint calculation","outcomes":["Change in cardiac function"]}
        ctx=ToolContext(self.store,project)
        with ai_gateway.scope(self.store.root,project["id"],"fixture",purposes={runtime.PURPOSE}):
            draft,_=writing_target.selected(ctx)
            draft["figures"]=[figure]
            with patch.object(writing_target,"selected",return_value=(draft,None)):
                _,overview=panel._packet(ctx)
        self.assertNotIn(figure["id"],json.dumps(overview))
        self.assertIn("Change in cardiac function",overview["passages"]["figure-1"])
        issues=[{"code":"figure","anchor":a,"quote":overview["passages"][a],
                 "comment":"Indicate what the plotted contrast represents.","action":"Add a descriptive caption.",
                 "receipts":["r1"]} for a in ("figure-1","figures-p1")]
        output={"summary":"Clarify the figure.","headline":"Review the caption.","recommendation":"minor revision",
                "receipts":["r1"],"minor_issues":issues,"major_issues":[]}
        panel._validate(output,{"r1":{"id":"r1","tool":panel.DRAFT_TOOL,"value":overview}})
        _,merged=panel.merge(draft,{panel.NAMES[0]:{"id":"run","status":"done","output":output}})
        self.assertEqual(merged[0]["figure_id"],figure["id"])
        self.assertEqual(merged[1]["paragraph_id"],manuscript._section(draft,"figures")["paragraphs"][0]["id"])

    def test_tools_omit_private_clinical_prose_before_persistence_and_support_long_paragraphs(self):
        project=eval_panel.seed(self.store,"clinical")
        folder=manuscript._location(self.store,project)
        draft=manuscript._current(folder)
        value=("Context for a qualitative discussion. "*80)+"Ending of the target passage."
        manuscript.save(self.store,project,{"revision":draft["revision"],"section":"discussion",
            "text":value+"\n\nLocal patient email is private@example.test.\n\nThe result from my tab is 0.078408."})
        ctx=ToolContext(self.store,project)
        with ai_gateway.scope(self.store.root,project["id"],"fixture",purposes={runtime.PURPOSE}):
            kind,overview=panel._packet(ctx)
            self.assertEqual(kind,"patient_aggregate")
            self.assertGreaterEqual(overview["withheld"],2)
            first=panel._packet(ctx,"discussion")[1]
            self.assertEqual(first["next_offset"],2400)
            tail=panel._packet(ctx,"discussion",offset=first["next_offset"])[1]
            self.assertIn("Ending of the target passage.",tail["passages"]["discussion-p1"])
            for s in ("private@example.test","0.078408","researcher attestation recorded"):
                self.assertNotIn(s,json.dumps([overview,first,tail]).lower())
        with self.assertRaisesRegex(ValueError,"whole-manuscript"), patch.object(writing_target,"selected",return_value=(draft,"discussion")):
            panel._packet(ctx)

    def test_partial_panel_remains_incomplete_and_cannot_export(self):
        project,run,_ = self.review()
        folder=runtime.run_path(self.store,project["id"],run["id"])
        parent=read_json(folder)
        parent["children"]=parent["children"][:-1]
        write_json(folder,parent)
        state=panel.status(self.store,project)
        self.assertEqual((state["state"],len(state["reviews"])),("incomplete",2))
        with self.assertRaises(ValueError):
            panel.checklist(self.store,project)

    def test_older_lab_upload_identifiers_stay_off_the_wire(self):
        project=eval_panel.seed(self.store,"cardio")
        draft=manuscript._current(manuscript._location(self.store,project))
        before=project["last_lab_upload"]
        data={"data_kind":"synthetic","fingerprint":draft["fingerprint"],"files":lab_demo.files(n=4)}
        inspected=lab_workflow.inspect(self.store,project,data)
        lab_workflow.confirm(self.store,project,{**data,"digest":inspected["digest"],"acknowledged":[
            issue["id"] for issue in inspected["issues"] if issue["severity"]=="warning"]})
        project=lifecycle.load(self.store,project["id"])
        self.assertNotEqual(before,project["last_lab_upload"])
        canary="G01-A008"
        archive=lifecycle.project_dir(self.store,project["id"]) / "ai-lab-identifiers" / (before+".json")
        self.assertEqual(set(read_json(archive)),{"salt","dataset_id","hashes"})
        self.assertNotIn(canary,archive.read_text())
        manuscript.save(self.store,project,{"section":"introduction","revision":draft["revision"],
            "text":"Additional context for the planned animal study.\n\nThe previous cohort included "+canary+"."})
        replay=eval_panel.Replay("cardio")
        with patch.object(egress,"open",side_effect=AssertionError("Unexpected network")):
            run=eval_panel.execute(self.store,project,send=replay)
        self.assertEqual(run["status"],"done",run["reason"])
        self.assertIn("Additional context",str(replay.requests))
        self.assertNotIn(canary,str(replay.requests)+json.dumps(run))
        archive.unlink()  # An older dataset whose hash index was never retained.
        with ai_gateway.scope(self.store.root,project["id"],"fixture",purposes={runtime.PURPOSE}):
            _,packet=panel._packet(ToolContext(self.store,project))
            self.assertFalse(packet["passages"])

    def test_clinical_replay_withholds_narratives_and_cells_keeps_approved_aggregate_context(self):
        project=lifecycle.create(self.store,"Is admission lactate associated with transfer?","clinical_retrospective")
        fields={**dict.fromkeys(lifecycle.FIELDS,""),"population":"Ward patients","exposure":"Elevated lactate",
                "outcomes":"Transfer to intensive care"}
        project=lifecycle.confirm(self.store,project["id"],{"fields":fields,"query":"admission lactate"})
        state=clinical_design.state(self.store,project)
        threshold="The exposure threshold was 0.25 mmol/L."
        locked=clinical_design.save(self.store,project["id"],{**{k:state[k] for k in
            ("revision","review_id","question_fingerprint")},"protocol":{**APPROVED,"exposure":threshold}},locking=True)["versions"][-1]
        project=lifecycle.load(self.store,project["id"])
        package,exact=reference(locked,clinical_workflow.state(self.store,project)["salt"],kind="real",n=30,events=(3,12))
        self.assertEqual(exact["comparison"]["risk_ratio"]["estimate"],.25)
        run=clinical_workflow.save_result(self.store,project,{"package":package,"attested":True},min_cell=5,account="demo")
        project=lifecycle.load(self.store,project["id"])
        draft=manuscript.generate(self.store,project,{"run_id":run["id"]})["draft"]
        self.assertTrue(draft["private_result_placeholders"])
        hidden=["Our risk ratio was 0.25.","Three patients transferred in the exposed group.",
                "A quarter of the exposed arm transferred.","The patient was born on March third.",
                "Patient: Mira Calder presented with fever.","The record code was Orchard."]
        sections=json.loads(eval_panel.CASES.read_text())["clinical"]["sections"]
        for section,paragraphs in {**sections,"introduction":hidden}.items():
            draft=manuscript.save(self.store,project,{"section":section,"revision":draft["revision"],
                    "text":"\n\n".join(paragraphs)})["draft"]
        ctx=ToolContext(self.store,project)
        with ai_gateway.scope(self.store.root,project["id"],"fixture",purposes={runtime.PURPOSE}):
            draft,_=writing_target.selected(ctx)
            # An approved protocol sentence can use the same number as a protected result.
            approved=next(p for p in draft["_clinical_passages"] if threshold in p)
            self.assertTrue(writing_target.safe_text(ctx,draft,approved))
            self.assertTrue(writing_target.safe_text(ctx,draft,"The saved dataset included 60 chart-review records after import validation."))
        replay=eval_panel.Replay("clinical")
        with patch.object(egress,"open",side_effect=AssertionError("Unexpected network")):
            root=eval_panel.execute(self.store,project,send=replay)
        self.assertEqual(root["status"],"done",root["reason"])
        children=[runtime.load_run(self.store,project["id"],key) for key in root["children"]]
        wire=str(replay.requests)+json.dumps([root,*children])
        for phrase in hidden:
            self.assertNotIn(phrase,wire)
        self.assertIn("60 chart-review records after import validation",wire)
