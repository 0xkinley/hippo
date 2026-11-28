"""Live artifacts retain safe failures and independent children after test workspaces close."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from evolab import ai_gateway, lifecycle, storage, study_types
from evolab.agents import evo, panel, runtime
from scripts import eval_appraisal, eval_claims, eval_diagnostics as diagnostics, eval_search_strategy
from scripts.run_agent_evals import LiveCases


class EvalDiagnosticsTests(unittest.TestCase):
    def test_literature_scorers_save_checked_queries_and_public_validation_in_live_case_files(self):
        # Exercise the live writer with the real scorers and recorded model replies.
        original = runtime.run_agent
        error = "judgements 3.quote: expected 1 to 350 characters."

        def with_error(*args, **kwargs):
            run = original(*args, **kwargs)
            run["validation_errors"].append(error)
            return run

        with TemporaryDirectory() as directory, patch.object(runtime, "run_agent", with_error), diagnostics.Capture(directory) as capture:
            for suite, scorer in (("search", eval_search_strategy), ("appraisal", eval_appraisal)):
                for case in scorer.run_cases(case_results=LiveCases(suite, capture)):
                    saved = json.loads((Path(directory) / f"{suite}-{case['case']}.json").read_text())["run"]
                    self.assertIn(error, saved["validation_errors"])
                    if suite == "search":
                        expected = [r["value"] for r in case["run"]["receipts"] if r["tool"] == "search_variant"]
                        actual = [s for s in saved["steps"] if s["tool"] == "search_variant" and s["status"] == "done"]
                        self.assertGreaterEqual(len(expected), 3)
                        keys = ("pubmed_query", "europe_pmc_query", "filters")
                        self.assertEqual([[s[k] for k in keys] for s in actual], [[r[k] for k in keys] for r in expected])

    def test_public_receipt_identifiers_and_numbers_still_undergo_privacy_screening(self):
        with TemporaryDirectory() as folder:
            store = storage.Store(folder)
            project = lifecycle.create(store, "Test literature diagnostics.", study_types.CLINICAL)["id"]
            ai_gateway.save_canaries(store.root, project, ["PROTECTED-VALUE"], search_values=["private keyword"])
            with ai_gateway.scope(store.root, project, "fixture") as scope, diagnostics.public_literature_fixture(project):
                screen = diagnostics._Screen(scope, "patient_aggregate")
                source = {"pmids": ["26551272"], "pubmed_hits": 511, "pubmed_query": "private keyword",
                          "europe_pmc_query": "blood pressure AND outcomes", "filters": ["humans"]}
                public = "judgements 3.reason: number 511 not found in cited receipts r4 for 26551272."
                private = ("Unknown ID 87654321", "PROTECTED-VALUE for 26551272", "private keyword",
                           "Contact at person@example.com for 26551272", 'Rejected {"patient_rows":26551272}')
                # The full-text source field, Europe PMC's accession, and registration
                # numbers are public when a checked receipt identifies them.
                public_ids = "Sources (26551272/PMC99123450), PPR12345678; trial: DRKS00028521."
                private += ("Unverified PMC87654321", "No source for PPR87654321 or DRKS87654321.",
                            "Contact +1 (212) 555-0199 for 26551272", "PMID fraction 26551272.5",
                            "local-26551272", "PMC99123450-private", "prefixPMC99123450",
                            r'26551272: invalid source {"title":"private\u0020keyword"}.')
                errors = [public, public_ids, *private]
                run = {"id": "a" * 16, "status": "failed", "validation_errors": errors,
                       "receipts": [{"id": "r1", "tool": "search_variant", "data_class": "public", "value": source},
                                    {"id": "r3", "tool": "read_full_text", "data_class": "public",
                                     "value": {"source": "PMC99123450", "sections": [{"text": "Trial DRKS00028521."}]}},
                                    {"id": "r4", "tool": "europepmc_search", "data_class": "public",
                                     "value": {"papers": [{"source": "PPR", "reference": "PPR12345678"}]}}],
                       "steps": [{"tool": "search_variant", "receipt_id": "r1", "status": "done"},
                                 {"tool": "assess_bias", "status": "error", "tool_error": {"kind": "validation"},
                                  "result_summary": public}]}
                saved = diagnostics._snapshot(run, evo.SUMMARISER, screen)
                self.assertEqual(saved["validation_errors"], [public, public_ids] + [diagnostics.WITHHELD] * len(private))
                self.assertEqual(saved["steps"][1]["validation_error"], public)
                self.assertEqual(saved["steps"][0]["pubmed_query"], diagnostics.WITHHELD)
                self.assertEqual(saved["steps"][0]["europe_pmc_query"], source["europe_pmc_query"])
                # A mixed project still guards unsupported clinical quantities even inside that scorer.
                run["receipts"].append({"id": "r2", "tool": "get_project", "data_class": "patient_aggregate",
                                        "value": {"summary": 21}})
                count = "count 511 papers needs a matching count_records receipt."
                patient_count = "count 21 papers needs a matching count_records receipt."
                run["validation_errors"] = [public, public_ids, count, patient_count, "The estimated outcome was 0.337.",
                                            "Unknown ID 87654321", r'26551272: invalid source {"title":"private\u0020keyword"}.']
                self.assertEqual(diagnostics._snapshot(run, evo.SUMMARISER, screen)["validation_errors"],
                                 [public, public_ids, count, "count [withheld] needs a matching count_records receipt.",
                                  diagnostics.WITHHELD, diagnostics.WITHHELD, diagnostics.WITHHELD])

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
