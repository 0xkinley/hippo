"""Frame uses receipts and bounded fakes without contacting a provider or publisher."""
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from evolab import ai_gateway, frame, lifecycle, study_types
from evolab.agents import frame_check, runtime
from evolab.storage import Store


def message(value):
    content = json.dumps(value) if isinstance(value, dict) else value
    return {"status": "completed", "model": "fixture-model", "output": [{"type": "message", "content": [
        {"type": "output_text", "text": content}]}], "usage": {"input_tokens": 80, "output_tokens": 20}}


class FrameAssessmentTests(unittest.TestCase):
    def setUp(self):
        config = patch.dict(os.environ, {"EVOLAB_AI_PROVIDER": "openai", "EVOLAB_AI_MODEL_FAST": "gpt-4.1-mini",
                                        "EVOLAB_AI_MODEL_STRONG": "gpt-4.1", "EVOLAB_AI_CALLS_PER_MINUTE_PER_USER": "60"})
        config.start()
        self.addCleanup(config.stop)
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.store = Store(scratch.name)
        self.project = lifecycle.create(self.store, "How does walking affect recall?")
        fields = {"species": "mouse", "population": "", "exposure": "walking", "comparison": "usual handling",
                  "outcomes": "Recall", "time_frame": "", "sex": "", "strain": ""}
        self.context = {"opportunity": {"ref": "a" * 64, "title": "Recall after walking", "fields": fields,
                                         "receipts": [], "source": "researcher"},
                        "rows": [], "full_text": [], "inputs_fingerprint": "12345678" * 8, "lens": "clinical_lab"}
        for name in ("evolab.egress.open", "evolab.ai_gateway._transport"):
            guard = self.mock_call(name, side_effect=AssertionError("Unexpected external call"))
            self.addCleanup(guard.assert_not_called)
        self.mock_call("evolab.frame.context", return_value=self.context)
        self.pubmed = self.mock_call("evolab.pubmed_review._get", return_value=json.dumps({"esearchresult": {"idlist": [], "count": "0"}}))
        self.trials = self.mock_call("evolab.trial_results._search", return_value={"studies": []})

    def mock_call(self, name, **args):
        patcher = patch(name, **args)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def assess(self, outputs, action="check"):
        sequence = iter(outputs)

        def transport(*_):
            value = next(sequence)
            if isinstance(value, Exception):
                raise value
            return message(value)

        with ai_gateway.scope(self.store.root, project_id=self.project["id"], user="fixture-user", user_action=True,
                              purposes={runtime.PURPOSE}, literature_search=True):
            return frame_check.run(self.store, self.project, self.context, action, user="fixture-user", transport=transport)

    def appraisal(self, *, reason="Is the outcome useful for decision making?"):
        return {"appraisal": [{"criterion": key, "rating": "unknown", "reason": reason,
                               "receipts": ["r1"], "quote": ""} for key in frame_check.ASSESSMENTS[:2]],
                "why_untested": [], "receipts": ["r1"]}

    def test_targeted_checks_with_planning_receipts_and_no_unsupported_estimates(self):
        result = self.assess([self.appraisal()])
        self.assertEqual(result["status"], "done")
        self.assertEqual(result["verdict"], "confirmed gap")
        known = {entry["id"] for entry in result["receipts"]}
        self.assertEqual(set(result["ratings"]), {"feasible", "interesting", "novel", "ethical", "relevant", "certainty"})
        for rating in result["ratings"].values():
            self.assertTrue(rating["reason"])
            self.assertTrue(rating["receipts"])
            self.assertTrue(set(rating["receipts"]) <= known)
        self.assertTrue(result["feasibility"]["questions"])
        self.assertIn("local", result["feasibility"]["cost_band"])
        exact, broad = [call.kwargs["term"] for call in self.pubmed.call_args_list]
        self.assertIn("(usual handling)", exact)
        self.assertNotIn("(usual handling)", broad)
        self.assertEqual(self.trials.call_args.args, (exact,))

    def test_model_down_and_bad_json_leave_explained_unknown_ratings(self):
        for wire in ([OSError("provider down")], ["{unreadable" for _ in range(3)]):
            with self.subTest(wire=wire):
                report = self.assess(wire)
                self.assertEqual(report["status"], "failed")
                self.assertEqual(report["verdict"], "confirmed gap")
                self.assertEqual(report["ratings"]["interesting"]["rating"], "unknown")
                self.assertTrue(report["reason"])
                self.assertTrue(report["ratings"]["ethical"]["receipts"])
        self.assertGreaterEqual(self.pubmed.call_count, 2)
        self.assertGreaterEqual(self.trials.call_count, 1)

    def test_a_failed_prepared_search_is_not_repeated_for_each_synthesis_request(self):
        self.pubmed.side_effect = OSError("Frozen source unavailable")
        report = self.assess([{"ready_for_synthesis": True}] * frame_check.CHECK.max_steps)
        self.assertEqual(report["verdict"], "could not check")
        self.assertLessEqual(self.pubmed.call_count, 2)

    def test_invented_pmid_is_rejected_and_was_never_saved_as_a_finding(self):
        invented = self.appraisal(reason="Would PMID 99887766 apply to the study?")
        report = self.assess([invented])
        run = runtime.load_run(self.store, self.project["id"], report["run_id"])
        self.assertEqual(report["status"], "done")
        self.assertEqual(report["ratings"]["interesting"]["by"], frame_check.HIPPO)
        self.assertFalse(run["validation_errors"])
        self.assertNotIn("99887766", json.dumps(report))

    def test_challenge_needs_distinct_questions_and_does_not_change_the_shortlist(self):
        issues = [{"kind": key, "severity": "moderate", "reason": reason, "quote": "", "receipts": ["r1"]}
                  for key, reason in (("sampling", "Could selection change how the results apply?"),
                                      ("measurement", "Could the measurement miss meaningful changes?"),
                                      ("feasibility", "Can the site provide the required materials?"))]
        before = frame.state(self.store, self.project)
        report = self.assess([{"ready_for_synthesis": True}, {"issues": issues, "receipts": ["r1"]}], "challenge")
        self.assertEqual(report["status"], "done")
        self.assertEqual(report["issues"], issues)
        self.assertEqual(frame.state(self.store, self.project), before)
        self.pubmed.assert_not_called()
        self.trials.assert_not_called()

    def test_pending_local_clinical_approvals_and_equity_need_evidence(self):
        context = {**self.context, "lens": "public_health"}
        report = frame_check._planning_report({"study_type": study_types.CLINICAL}, context, {})
        self.assertEqual(report["ratings"]["equity"]["rating"], "unknown")
        self.assertEqual(report["ratings"]["equity"]["factors"], [])
        self.assertEqual(report["ratings"]["ethical"]["rating"], "unknown")
        self.assertIn("data_access", {item["field"] for item in report["feasibility"]["ethics_questions"]})

    def test_equity_rating_needs_a_verified_passage_and_uses_only_named_factors(self):
        quote = "The study compared attendance in rural districts by household income."
        planner = {"id": "r1", "tool": frame_check.INPUT, "value": {"lens": "public_health"}}
        evidence = {"id": "r2", "tool": frame_check.EVIDENCE, "value": {
            "papers": [frame_check._publication("PMID 27", "Attendance", quote, "Results")], "full_text_locations": []}}
        registry = {"id": "r3", "tool": "trials_search", "value": {"trials": [{"nct_id": "NCT01234567", "title": quote}]}}
        receipts = {row["id"]: row for row in (planner, evidence, registry)}
        local = [{"criterion": field, "rating": "unknown", "reason": "Would the result inform a study decision?",
                  "quote": "", "receipts": ["r1"]} for field in ("interesting", "relevant")]
        equity = {"criterion": "equity", "rating": "ok", "reason": "Could the findings apply to other settings?",
                  "quote": quote, "receipts": ["r2"]}

        def review(item):
            return frame_check._check_appraisal({"appraisal": [*local, item], "why_untested": []}, receipts)

        self.assertFalse(review(equity))
        self.assertEqual(frame_check._equity_factors(equity, receipts), ["Place of residence", "Socioeconomic status"])
        self.assertTrue(review({**equity, "receipts": ["r3"]}))
        self.assertTrue(review({**equity, "quote": "The study compared attendance"}))
        self.assertTrue(review({**equity, "reason": "The study proves that patients face discrimination."}))
        leading = {**equity, "rating": "strong",
                   "reason": "Given that rural residents had poorer outcomes, should services be redirected?"}
        canonical = frame_check._canonical_appraisal({"appraisal": [*local, leading]}, receipts)
        self.assertEqual(canonical["appraisal"][-1]["rating"], "weak")
        self.assertNotIn("poorer", canonical["appraisal"][-1]["reason"])

    def test_public_health_scope_is_part_of_exact_search_and_requires_same_study_methods(self):
        design = frame_check.novelty.opportunity_design(self.context["opportunity"])
        scope = ("rural clinics", "district level")
        exact = frame_check._target(design, scope)
        self.assertIn("(rural clinics)", exact)
        self.assertIn("(district level)", exact)
        self.assertNotIn("rural clinics", frame_check._wider(design))
        parameter = {"quote": "Outcomes were compared at the district level in rural clinics.", "location": "Methods"}
        comparison = {"tool": "compare_novelty_methods", "value": {"citation": "PMID 27", "title": "Study",
                                                                     "fields": [parameter]}}
        self.assertTrue(frame_check._confirmed_scope({}, comparison, scope))
        self.assertFalse(frame_check._confirmed_scope({}, comparison, ("urban clinics", "district level")))
        parameter["quote"] = "Rural clinics were excluded and district-level outcomes were not estimated."
        self.assertFalse(frame_check._confirmed_scope({}, comparison, scope))
        parameter["quote"] = "Outcomes were compared at the district level in rural clinics."
        parameter["location"] = "Discussion"
        self.assertFalse(frame_check._confirmed_scope({}, comparison, scope))

    def test_idea_without_pico_fields_is_searched_but_no_gap_is_asserted(self):
        self.context["opportunity"]["fields"] = {}
        report = self.assess([self.appraisal()])
        self.assertEqual(report["status"], "done")
        self.assertEqual(report["verdict"], "could not check")
        self.assertIn("Recall", self.pubmed.call_args.kwargs["term"])
        self.assertEqual(self.trials.call_count, 1)

    def test_failed_registry_search_cannot_turn_an_empty_pubmed_result_into_a_gap(self):
        self.trials.side_effect = OSError("fixture registry down")
        report = self.assess([{"ready_for_synthesis": True}] * frame_check.CHECK.max_steps)
        self.assertEqual(report["verdict"], "could not check")
        self.assertIn("pubmed_search", {item["tool"] for item in report["receipts"]})
        self.assertNotIn("trials_search", {item["tool"] for item in report["receipts"]})

    def test_saved_full_text_location_is_not_exposed_as_a_verified_quote(self):
        self.context["full_text"] = [{"pmid": "27", "locator": "Researcher recorded a figure position."}]
        report = self.assess([{"ready_for_synthesis": True}, self.appraisal()])
        self.assertEqual(report["verdict"], "could not check")
        evidence = next(item for item in report["receipts"] if item["tool"] == frame_check.EVIDENCE)
        self.assertEqual(evidence["sources"][0]["source"], "PMID 27")
        self.assertEqual(evidence["sources"][0]["quote"], "")
        self.assertNotIn("Researcher recorded", json.dumps(report))

    def test_preview_without_metadata_cannot_hide_positive_pubmed_total(self):
        self.pubmed.return_value = json.dumps({"esearchresult": {"idlist": [], "count": "3"}})
        report = self.assess([{"ready_for_synthesis": True}, self.appraisal()])
        self.assertEqual(report["verdict"], "could not check")

    def test_an_empty_registry_preview_does_not_hide_unreviewed_or_invalid_records(self):
        for raw in ({"studies": [], "nextPageToken": "more"}, {"studies": [], "totalCount": 2},
                    {"studies": [{"protocolSection": {"identificationModule": {"nctId": "bad"}}}]}):
            with self.subTest(raw=raw):
                self.trials.return_value = raw
                self.context["opportunity"]["fields"]["exposure"] += " locally"
                report = self.assess([{"ready_for_synthesis": True}, self.appraisal()])
                self.assertEqual(report["verdict"], "could not check")

    def test_methods_match_does_not_prove_reported_outcomes_in_the_same_publication(self):
        design = frame_check.novelty.opportunity_design(self.context["opportunity"])
        fields = [{"field": field, "planned": value, "match": "match" if value else "unknown"}
                  for field, value in design["fields"].items()]
        receipts = {"r1": {"id": "r1", "tool": "novelty_design", "value": design},
                    "r2": {"id": "r2", "tool": "compare_novelty_methods",
                           "value": {"citation": "PMID 27", "title": "Study", "fields": fields}}}
        outcome = "Recall improved in the group receiving the intervention."
        assert_status = lambda: frame_check._verdict(receipts)[0]
        self.assertEqual(assert_status(), "partly answered")
        receipts["r3"] = {"id": "r3", "tool": "read_abstract", "value": {"pmid": "28", "results": [outcome]}}
        self.assertEqual(assert_status(), "partly answered")
        receipts["r3"]["value"] = {"pmid": "27", "results": ["Recall would be improved under the protocol."]}
        self.assertEqual(assert_status(), "partly answered")
        receipts["r3"]["value"]["results"] = [outcome]
        verdict, _, refs, item = frame_check._verdict(receipts)
        self.assertEqual(verdict, "already answered")
        self.assertIn("r3", refs)
        self.assertEqual(item[1]["quote"], outcome)

    def test_each_rating_cannot_borrow_public_ids_from_another_receipt(self):
        receipts = {"r1": {"id": "r1", "tool": frame_check.INPUT, "value": {"needs": "Study planning inputs."}},
                    "r2": {"id": "r2", "tool": frame_check.EVIDENCE,
                           "value": {"papers": [{"source": "PMID 27", "quote": "The published work reported recall."}],
                                     "full_text_locations": []}}}
        item = {"reason": "Could PMID 27 change the interpretation?", "quote": "", "receipts": ["r1"]}
        self.assertTrue(frame_check._validate_grounded(item, receipts, public=False))

    def test_appraisal_cannot_turn_a_source_sample_count_into_a_percentage(self):
        quote = "The cohort enrolled 40 participants."
        receipt = {"id": "r1", "tool": frame_check.EVIDENCE,
                   "value": {"papers": [{"source": "PMID 27", "quote": quote}], "full_text_locations": []}}
        item = {"reason": "The study had a 40% chance of loss to follow-up.", "quote": quote, "receipts": ["r1"]}
        self.assertTrue(frame_check._validate_grounded(item, {"r1": receipt}, public=True))


if __name__ == "__main__":
    unittest.main()
