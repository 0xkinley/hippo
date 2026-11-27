"""Live artifacts retain safe failures and independent children after test workspaces close."""
import json
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from evolab import ai_gateway, lifecycle, storage, study_types
from evolab.agents import evo, panel, runtime
from scripts import eval_claims, eval_diagnostics as diagnostics


class EvalDiagnosticsTests(unittest.TestCase):
    def test_replay_snapshot_survives_teardown_without_arguments_or_raw_results(self):
        with TemporaryDirectory() as directory, diagnostics.Capture(directory) as capture:
            case = eval_claims.run_cases()[0]
            path = capture.write_case("claims", case)
        self.assertFalse(path.exists())
        # Programmatic snapshot is independent of the fixture's already destroyed workspace.
        snapshot = capture.snapshots[case["run"]["id"]][0]
        self.assertEqual(len(snapshot["claim_checks"]), 30)
        self.assertEqual(case["metrics"]["false_flags_on_twenty"],
                         sum(r["observed"] != "supported" for r in snapshot["claim_checks"] if r["expected"] == "supported"))
        self.assertTrue(any(r.get("opened", {}).get("part") == "abstract" for r in snapshot["steps"]))
        for private in ('"arguments"', '"result_summary"', '"passages"', "G01-A001", "echo-fixture.csv", "plot_points"):
            self.assertNotIn(private, json.dumps(snapshot))
        self.assertEqual(snapshot["final_draft"], case["run"]["output"])

    def test_registered_canary_credentials_extra_fields_and_unreleased_patient_numbers_are_withheld(self):
        with TemporaryDirectory() as folder:
            store = storage.Store(folder)
            project = lifecycle.create(store, "Compare a treatment.", study_types.CLINICAL)["id"]
            ai_gateway.save_canaries(store.root, project, ["CANARY-PATIENT"])
            with ai_gateway.scope(store.root, project, "fixture") as scope, patch.dict("os.environ", {"OPENAI_API_KEY": "test-credential-string"}):
                screen = diagnostics._Screen(scope, "patient_aggregate")
                run = {"id": "a" * 16, "status": "failed", "parent_run": None,
                       "validation_errors": ["finding 1: cite a receipt.", "test-credential-string", "Attempt 2, protected value 0.177."],
                       "final_draft": {"headline": "CANARY-PATIENT", "next_action": "RR 0.273", "lab_rows": ["ROW-CONTENT"]},
                       "steps": [{"tool": "get_project", "status": "done", "arguments": {"free": "RAW-ARG"},
                                  "step_note": "Someone@site.com", "result_summary": "RAW-RESULT"},
                                 {"tool":"get_project", "status":"done", "step_note":"Checking the patient value 0.337."}]}
                snapshot = diagnostics._snapshot(run, evo.SUMMARISER, screen)
            for marker in ("CANARY-PATIENT", "0.273", "ROW-CONTENT", "test-credential-string",
                           "RAW-ARG", "RAW-RESULT", "Someone@site.com", "lab_rows", "0.177", "0.337"):
                self.assertNotIn(marker, json.dumps(snapshot))
            self.assertIn("finding 1: cite a receipt.", snapshot["validation_errors"])

    def test_tool_diagnostics_distinguish_trusted_errors_policy_and_raw_exceptions(self):
        with TemporaryDirectory() as folder:
            store = storage.Store(folder)
            project = lifecycle.create(store, "Test source diagnosis.")["id"]
            with ai_gateway.scope(store.root, project, "fixture") as scope:
                public = diagnostics._Screen(scope, "user_text")
                observation = "observation 1 (timing): copy a verbatim quote at that Methods location."
                base = {"tool": "compare_novelty_methods", "status": "error"}
                for detail in ({}, {"tool_error":{"kind":"validation"}}):
                    self.assertEqual(diagnostics._step_error({**base, **detail, "result_summary":observation}, public),
                                     observation)
                errors = "observations 2.quote: must match. observations 3.field: choose a declared field."
                self.assertEqual(diagnostics._step_error({**base, "tool_error":{"kind":"validation"},
                                                          "result_summary":errors}, public), errors)
                self.assertEqual(diagnostics._step_error({**base, "result_summary":"Invalid tool arguments."}, public),
                                 "Invalid tool arguments.")
                raw = "Unhandled provider exception containing the raw research draft."
                self.assertIsNone(diagnostics._step_error({**base, "result_summary":raw}, public))
                policy = {**base, "step_note":"Refused text", "result_summary":raw, "tool_error":{
                    "kind":"policy", "rule":"forbidden_class", "data_class":"patient_rows"}}
                snapshot = diagnostics._snapshot({"id":"a"*16, "status":"failed","steps":[policy]}, evo.SUMMARISER, public)
                self.assertEqual(snapshot["steps"][0]["policy_refusal"], {"rule":"forbidden_class","data_class":"patient_rows"})
                self.assertNotIn(raw,json.dumps(snapshot))
                self.assertNotIn("Refused text",json.dumps(snapshot))
                clinical = diagnostics._Screen(scope, "patient_aggregate")
                unsafe = "finding 2: number 0.243 not found in cited receipts r3."
                self.assertEqual(diagnostics._step_error({**base, "tool_error":{"kind":"validation"},
                                                          "result_summary":unsafe}, clinical),
                                 "finding 2: number [withheld] not found in cited receipts r3.")

    def test_parent_stop_captures_real_unfinished_siblings_and_refreshes_a_finished_one(self):
        with TemporaryDirectory() as workspace, TemporaryDirectory() as output:
            store = storage.Store(workspace)
            project = lifecycle.create(store, "Audit concurrent reviewers.")["id"]
            parent = runtime.initialise_run(evo.EVO, "Review the draft.", {}, store=store, project=project, user="fixture")
            registry = {spec.name:spec for spec in panel.SPECS}
            children = [runtime.initialise_run(spec, "Review.", {}, store=store, project=project, user="fixture",
                                               parent_run=parent["id"]) for spec in panel.SPECS]
            parent.update(status="incomplete", children=[c["id"] for c in children])
            for child in children:
                child["steps"] = [{"status":"running", "tool":panel.DRAFT_TOOL, "step_note":"Reading the draft.",
                                   "arguments":{"private":"RAW-PARAGRAPHS"}, "result_summary":"RAW-RESULT"}]
            children[0]["status"] = "done"
            # A pasted reference to a run owned by a different parent must not be exported.
            foreign = runtime.initialise_run(panel.SPECS[0], "Unrelated.", {}, store=store, project=project, user="fixture")
            foreign["steps"] = [{"status":"done","step_note":"FOREIGN-WORK"}]
            parent["children"].append(foreign["id"])
            for run in [parent, *children, foreign]:
                storage.write_json(runtime.run_path(store, project, run["id"]), run)
            with patch.object(runtime, "run_agent", return_value=parent), diagnostics.Capture(output) as capture:
                runtime.run_agent(evo.EVO, "Review.", {}, store=store, project=project, user="fixture", subagents=registry)
                self.assertEqual(capture.snapshots[children[1]["id"]][0]["status"], "running")
                # Worker finished on disk between parent return and the case writer.
                children[1].update(status="failed", reason="The specialist did not finish.")
                children[1]["steps"][0]["status"] = "error"
                storage.write_json(runtime.run_path(store, project, children[1]["id"]), children[1])
                report = json.loads(capture.write_case("panel", {"case":"case","passed":False,"run":parent}).read_text())
            self.assertEqual([c["status"] for c in report["children"]], ["done","failed","running"])
            self.assertEqual(report["children"][2]["steps"][0]["status"], "running")
            self.assertEqual(report["missing_children"], [foreign["id"]])
            for marker in ("FOREIGN-WORK", "RAW-PARAGRAPHS", "RAW-RESULT"):
                self.assertNotIn(marker, json.dumps(report))

    def test_missing_cases_have_explicit_reason_and_no_invented_trace(self):
        with TemporaryDirectory() as directory, diagnostics.Capture(directory) as capture:
            row = json.loads(capture.write_missing("panel", "absent", "budget_exhausted").read_text())
            self.assertEqual((row["passed"], row["omission"], row["run"], row["children"]),
                             (False, "budget_exhausted", None, []))
            with self.assertRaises(ValueError):
                capture.write_missing("../escape", "absent")
            with self.assertRaises(ValueError):
                capture.write_missing("claims", "absent", "raw exception with sensitive contents")
