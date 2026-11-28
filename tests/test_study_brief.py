import tempfile
import unittest
from unittest.mock import patch

from evolab import brief_design
from evolab import design_workflow, frame, frame_jobs, hosting, journey, journey_changes, lifecycle, manuscript_text, study_brief
from evolab.storage import Store, write_json
from test_journey import ask, complete_search, locked_lab


def alternative(route="animal_experiment", title="Recall after light exposure"):
    return {
        "title": title, "question": {"population": "Adult mice", "comparison": "Ordinary handling"},
        "hypothesis": "Recall is stronger in the exposed group.",
        "primary_outcome": {"name": "Recall score", "definition": "Correct choices on a recall task",
                            "measurement": "Score the task recordings", "timing": "End of follow-up"},
        "route": route, "what_it_can_show": "The design can compare recall across exposure groups.",
        "why_this_brief": "The comparison addresses the saved question. The outcome can be scored from recordings.",
    }


class StudyBriefTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.store = Store(workspace.name)
        for target in ("evolab.egress.open", "evolab.ai_gateway._transport"):
            model = self.enterContext(patch(target, side_effect=AssertionError("Unexpected network call")))
            self.addCleanup(model.assert_not_called)
        project = lifecycle.create(self.store, "Does light exposure change recall in mice?")
        project = complete_search(self.store, ask(self.store, project))
        self.identifier = project["id"]
        candidates = self.shortlist("idea", title="Recall after different light exposures", fields={
            "exposure": "Light exposure", "outcomes": "Recall score", "time_frame": "End of follow-up",
            "species": "mouse", "comparison": "Ordinary handling"})
        self.ref = candidates["pins"][0]["ref"]
        self.shortlist("choose", ref=self.ref)

    def project(self):
        return lifecycle.load(self.store, self.identifier)

    def state(self):
        return study_brief.state(self.store, self.project())

    def shortlist(self, action, **payload):
        revision = frame.state(self.store, self.project())["revision"]
        return frame.apply(self.store, self.identifier, {"action": action, "revision": revision, **payload})

    def brief(self, action, **payload):
        revision = self.state()["revision"]
        return study_brief.apply(self.store, self.identifier, {"action": action, "revision": revision, **payload})

    def draft(self):
        self.brief("start")
        editable = alternative()
        editable["smallest_meaningful_difference"] = {"unknown": True}
        return self.brief("edit", brief=editable)

    def report(self, action, **report):
        source = study_brief.context(self.store, self.project())
        self.assertTrue(frame_jobs._store_result(self.store, self.identifier, action, self.ref,
                                                source["inputs_fingerprint"], report))

    def test_rejects_invented_numbers_and_accepts_exact_evidence(self):
        evidence = {"id": "paper", "source": "PMID 10", "quote": "Recall scores were higher by 12 points."}
        calculator = {"id": "power", "tool": "power", "value": {"n_per_group": 18}}
        options = [alternative(), alternative("user_data")]
        def validate():
            return study_brief.validate_suggestions(self.project(), options, [evidence, calculator])

        options[0]["hypothesis"] = "Recall is higher by 27 points."
        with self.assertRaisesRegex(ValueError, "numerical claim"):
            validate()
        options[0]["hypothesis"] = "Recall is higher by twelve points."
        options[0]["prior_evidence"] = [{"source": "PMID 10", "quote": "Recall scores were higher by 77 points."}]
        with self.assertRaisesRegex(ValueError, "saved publication receipt exactly"):
            validate()
        options[0]["prior_evidence"][0]["quote"] = evidence["quote"]
        with self.assertRaisesRegex(ValueError, "numerical claim"):
            validate()
        options[0]["hypothesis"] = "Recall is higher after exposure."
        options[0]["feasibility"] = {"cost_band": "USD 18", "receipts": ["power"]}
        with self.assertRaisesRegex(ValueError, "for that field"):
            validate()
        options[0]["feasibility"] = {"sample_size": "24 per group", "receipts": ["power"]}
        with self.assertRaisesRegex(ValueError, "feasibility calculation or power result"):
            validate()
        options[0]["feasibility"]["sample_size"] = "18 per group"
        self.assertEqual(validate()[0]["feasibility"]["sample_size"], "18 per group")

    def test_model_cannot_invent_meaningful_difference_or_reword_same_brief(self):
        first, second = alternative(), alternative(title="My alternative brief")
        second["question"] = {"population": "The adult MICE!", "comparison": "Ordinary HANDLING Group"}
        second["primary_outcome"]["name"] = "RECALL Scores"
        with self.assertRaisesRegex(ValueError, "meaningfully different"):
            study_brief.validate_suggestions(self.project(), [first, second], [])
        second["question"].update(population="Mature mouse", comparison="")
        second["primary_outcome"]["name"] = "Recall task metric"
        with self.assertRaisesRegex(ValueError, "meaningfully different"):
            study_brief.validate_suggestions(self.project(), [first, second], [])
        second["route"] = "user_data"
        second["smallest_meaningful_difference"] = {"value": 3, "unit": "points"}
        with self.assertRaisesRegex(ValueError, "Only the researcher"):
            study_brief.validate_suggestions(self.project(), [first, second], [])
        second["smallest_meaningful_difference"] = {"unknown": True}
        with self.assertRaisesRegex(ValueError, "Only the researcher"):
            study_brief.validate_suggestions(self.project(), [first, second], [])

    def test_lock_checks_researcher_confirmation_replication_and_full_challenge(self):
        self.report("check", verdict="already answered")
        high = {"kind": "measurement", "severity": "high", "reason": "Could unmasked scoring bias assessments?",
                "receipts": ["assessment"]}
        self.report("challenge", issues=[high], receipts=[{"id": "assessment", "tool": "saved evidence"}])
        self.brief("start")
        with self.assertRaisesRegex(ValueError, "Confirm"):
            self.brief("lock")
        with self.assertRaisesRegex(ValueError, "Define, measure and time"):
            self.brief("lock", confirm=True)
        draft = alternative("trial")
        self.brief("edit", brief=draft)
        with self.assertRaisesRegex(ValueError, "smallest meaningful difference"):
            self.brief("lock", confirm=True)
        draft["smallest_meaningful_difference"] = {"unknown": True}
        self.brief("edit", brief=draft)
        with self.assertRaisesRegex(ValueError, "route available"):
            self.brief("lock", confirm=True)
        draft["route"] = "animal_experiment"
        self.brief("edit", brief=draft)
        with self.assertRaisesRegex(ValueError, "already answered"):
            self.brief("lock", confirm=True)
        replication = "Replication in a different laboratory."
        with self.assertRaisesRegex(ValueError, "high-priority"):
            self.brief("lock", confirm=True, proceed_reason=replication)
        issue = self.state()["checks"]["issues"][0]["id"]
        state = self.brief("lock", confirm=True, proceed_reason=replication, acknowledged=[issue])
        self.assertEqual(state["active"]["n"], 1)
        self.assertEqual(state["active"]["proceed_reason"], replication)
        self.assertEqual(state["active"]["acknowledged"], [issue])
        self.assertFalse(state["checks"]["missing"])
        self.assertEqual(study_brief.locked(self.store, self.project()), state["active"])

    def test_combine_discard_reopen_and_park_preserve_history(self):
        first, second = alternative(), alternative("user_data")
        second["primary_outcome"]["measurement"] = "Use a masked assessor to score the video."
        state = self.state()
        proposals = study_brief.publish_suggestions(self.store, self.identifier, [first, second], by="Fixture model",
                                                     binding=state["based_on"], revision=state["revision"])["variants"]
        self.brief("start", variant_id=proposals[0]["id"])
        state = self.brief("combine", variant_id=proposals[1]["id"], fields=["primary_outcome.measurement"])
        self.assertIn("primary_outcome.measurement", state["draft"]["edited_fields"])
        draft = state["draft"]["brief"]
        self.assertEqual(draft["primary_outcome"]["measurement"], second["primary_outcome"]["measurement"])
        draft["smallest_meaningful_difference"]["unknown"] = True
        self.brief("edit", brief=draft)
        version = self.brief("lock", confirm=True)["active"]
        self.assertEqual(version["combined_fields"]["primary_outcome.measurement"], proposals[1]["id"])
        self.assertEqual(self.brief("reopen")["draft"]["reopened_from"], version["fingerprint"])
        with self.assertRaisesRegex(ValueError, "current locked"):
            study_brief.locked(self.store, self.project())
        self.assertEqual(self.brief("discard")["active"], version)
        self.assertEqual(self.project()["stages"]["frame"]["status"], "done")
        self.brief("reopen")
        later = self.brief("lock", confirm=True)["active"]
        self.assertEqual(later["previous_fingerprint"], version["fingerprint"])
        with self.assertRaisesRegex(ValueError, "Change the gap"):
            self.shortlist("park", ref=self.ref)
        state = self.brief("change_gap")
        self.assertEqual(state["versions"], [version, later])
        self.assertIsNone(state["active"])
        shortlist = frame.state(self.store, self.project())
        self.assertFalse(shortlist["pins"])
        self.assertEqual(shortlist["parked"][0]["ref"], self.ref)
        self.shortlist("idea", title="Assess a different task")
        shortlist = frame.state(self.store, self.project())
        self.shortlist("choose", ref=shortlist["pins"][0]["ref"])
        self.assertEqual(frame.state(self.store, self.project())["parked"][0]["ref"], self.ref)

    def test_researcher_edits_and_copied_model_text_keep_separate_authorship(self):
        first, second = alternative(), alternative("user_data")
        second["hypothesis"] = "Recall is weaker in the comparison group."
        state = self.state()
        suggestions = study_brief.publish_suggestions(self.store, self.identifier, [first, second],
            by="fixture (AI, check before relying)", binding=state["based_on"], revision=state["revision"])["variants"]
        self.brief("start", variant_id=suggestions[0]["id"])
        draft = self.brief("combine", variant_id=suggestions[1]["id"], fields=["hypothesis"])["draft"]["brief"]
        draft["primary_outcome"]["name"] = "Delayed recall score"
        draft["smallest_meaningful_difference"]["unknown"] = True
        self.brief("edit", brief=draft)
        active = self.brief("lock", confirm=True)["active"]
        preview = manuscript_text.brief_rationale(active)
        self.assertEqual(preview[1]["by"], "Researcher")
        self.assertEqual(preview[2]["by"], "fixture (AI, check before relying)")

    def test_invalid_signed_metadata_or_unusable_design_fields_are_rejected(self):
        project = self.project()
        source = journey.artifacts(self.store, project)["know"]["fingerprint"]
        for invalid in ({"by": "Researcher", "based_on": {}}, {"based_on": [source]}, {"by": "Researcher", "based_on": "invalid"}):
            version = {"n": 1, "brief": {"title": "Bad shape"}, "locked_at": "2026-11-01", **invalid}
            project["study_brief"] = {"versions": [{**version, "fingerprint": journey._hash(version)}]}
            self.assertFalse(journey.handoff(self.store, project, "frame")["ready"])
        draft = self.draft()["draft"]["brief"]
        draft["secondary_outcomes"] = ["RECALL SCORE"]
        draft["question"].update(exposure="Light", comparison="light")
        draft["reporting_standard"] = "CONSORT"
        state = self.brief("edit", brief=draft)
        self.assertEqual({item["field"] for item in state["checks"]["missing"]},
                         {"distinct_outcomes", "comparison", "reporting_standard"})
        with self.assertRaisesRegex(ValueError, "distinct names"):
            self.brief("lock", confirm=True)

    def test_relock_updates_the_design_handoff_without_rewriting_old_versions(self):
        self.draft()
        initial = self.brief("lock", confirm=True)["active"]
        with patch.object(hosting, "start_worker", side_effect=lambda _, work, **kwargs: work()):
            design_workflow.start_proposal(self.store, self.project(), {"revision": 0, "brief_fingerprint": initial["fingerprint"]})
        proposal = design_workflow.design_state(self.store, self.project())
        locked = design_workflow.save_design(self.store, self.project(), {
            "revision": proposal["revision"], "design": proposal["draft"]}, True)["versions"][0]
        self.brief("reopen")
        state = journey.present(self.store, self.project())
        self.assertFalse(state["handoffs"]["frame"]["ready"])
        self.assertEqual(state["staleness"]["design"]["upstream_stage"], "frame")
        self.assertEqual(state["started_from"]["design"][0]["fingerprint"], initial["fingerprint"])
        update = {"stage": "design", "action": "update", "fingerprint": locked["fingerprint"],
                  "upstream_fingerprint": None, "reason": "Review the revised outcome."}
        with self.assertRaisesRegex(ValueError, "Lock the updated study brief"):
            journey_changes.apply(self.store, self.identifier, update)
        draft = self.state()["draft"]["brief"]
        draft["primary_outcome"]["name"] = "Delayed recall"
        self.brief("edit", brief=draft)
        current = self.brief("lock", confirm=True)["active"]
        update["upstream_fingerprint"] = current["fingerprint"]
        for action in ("update", "restart"):
            project = journey_changes.apply(self.store, self.identifier, {**update, "action": action})
            saved = project["experiment_design"]
            self.assertEqual(saved["versions"], [locked])
            self.assertEqual(saved["draft"]["brief_fingerprint"], current["fingerprint"])
            self.assertEqual(saved["draft"]["primary_outcome"], "Delayed recall")
        old, new = reversed(journey.present(self.store, self.project())["history"]["frame"])
        self.assertEqual(old["downstream"][0]["fingerprint"], locked["fingerprint"])
        self.assertEqual(new["fingerprint"], current["fingerprint"])

    def test_a_pre_data_draft_reason_cannot_authorize_a_post_data_lock(self):
        project, design = locked_lab(self.store, self.project())
        self.brief("start", reason="This reason was recorded before analysis.")
        brief = alternative()
        brief["smallest_meaningful_difference"] = {"unknown": True}
        self.brief("edit", brief=brief)
        project = self.project()
        project["lab_runs"] = [{"data_kind": "real", "fingerprint": design["fingerprint"]}]
        write_json(lifecycle.project_dir(self.store, self.identifier) / "project.json", project)
        with self.assertRaisesRegex(ValueError, "HARKing"):
            self.brief("lock", confirm=True)
        reason = "This is an exploratory follow-up after the first analysis."
        self.brief("lock", confirm=True, reason=reason)
        self.assertEqual(journey_changes.post_data_changes(self.project())[-1]["reason"], reason)

    def test_new_source_invalidates_draft_and_late_publication(self):
        old = self.draft()
        self.report("check", verdict="confirmed gap")
        self.assertTrue(self.state()["inputs_changed"])
        with self.assertRaisesRegex(ValueError, "current opportunity"):
            self.brief("lock", confirm=True)
        with self.assertRaisesRegex(ValueError, "changed before the suggestions"):
            study_brief.publish_suggestions(self.store, self.identifier, [alternative(), alternative("user_data")],
                                             by="Fixture model", binding=old["based_on"], revision=old["revision"])
        self.assertEqual(self.state()["draft"], old["draft"])

    def test_switching_lens_keeps_the_public_health_brief_and_its_appraisal(self):
        self.shortlist("lens", lens="public_health")
        shortlist = self.shortlist("idea", title="Population outcomes across settings", fields={
            "population": "Adults", "setting": "Community services", "population_scale": "Regional",
            "exposure": "Receiving outreach", "comparison": "Usual referrals", "outcomes": "Participation"})
        self.ref = shortlist["pins"][-1]["ref"]
        self.shortlist("choose", ref=self.ref)
        self.report("check", verdict="confirmed gap")
        draft = self.brief("start")["draft"]["brief"]
        self.assertEqual(draft["question"]["setting"], "Community services")
        self.assertEqual(draft["question"]["population_scale"], "Regional")
        draft.update(route="user_data", primary_outcome=alternative()["primary_outcome"],
                     smallest_meaningful_difference={"unknown": True})
        self.brief("edit", brief=draft)
        self.shortlist("lens", lens="clinical_lab")
        self.assertEqual((self.state()["lens"], self.state()["display_lens"]), ("public_health", "clinical_lab"))
        self.assertFalse(self.state()["inputs_changed"])
        version = self.brief("lock", confirm=True)["active"]
        self.report("check", verdict="already answered")
        current = study_brief.locked(self.store, self.project())
        self.assertEqual(current, version)
        self.assertTrue(journey.handoff(self.store, self.project(), "frame")["ready"])
        self.assertEqual(brief_design.present(self.store, self.project())["brief_prefill"]["notes"]["setting"], "Community services")

    def test_real_data_guard_and_legacy_draft(self):
        project, design = locked_lab(self.store, self.project())
        project["lab_runs"] = [{"data_kind": "real", "fingerprint": design["fingerprint"]}]
        write_json(lifecycle.project_dir(self.store, self.identifier) / "project.json", project)
        self.assertTrue(journey_changes.guard(self.project())["required"])
        reason = "Amend the timing to match collection."
        with self.assertRaisesRegex(ValueError, "HARKing"):
            self.brief("start")
        journey_changes.apply(self.store, self.identifier, {"action": "legacy_brief", "stage": "frame",
                              "fingerprint": design["fingerprint"], "reason": reason})
        legacy = self.state()["draft"]
        self.assertEqual(legacy["source_design_fingerprint"], design["fingerprint"])
        self.assertEqual(legacy["brief"]["primary_outcome"]["name"], design["design"]["primary_outcome"])
        self.assertEqual(self.state()["versions"], [])
        with self.assertRaisesRegex(ValueError, "HARKing"):
            self.brief("change_gap")
        self.brief("change_gap", reason="Study a remaining question with independent measurements.")
        self.assertEqual(journey_changes.post_data_changes(self.project())[-1]["action"], "change_frame_gap")
