import tempfile
import unittest
from unittest.mock import patch

from evolab import (evidence, frame, full_text_evidence, journey, journey_changes, journey_history, know_job, lifecycle,
                    openai_review, opportunity_plan, project_agent, screening)
from evolab.storage import Store, read_json, write_json
from test_journey import analyse_lab, ask, complete_search, locked_lab


class FrameShortlistTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.store = Store(work.name)
        self.project = complete_search(self.store, ask(self.store, lifecycle.create(
            self.store, "Does light exposure change memory scores?")))
        for target in ("evolab.ai_gateway._transport", "evolab.egress.open"):
            guard = patch(target, side_effect=AssertionError("Unexpected external call"))
            transport = guard.start()
            self.addCleanup(guard.stop)
            self.addCleanup(transport.assert_not_called)

    def view(self):
        return frame.state(self.store, lifecycle.load(self.store, self.project["id"]))

    def action(self, name, **payload):
        return frame.apply(self.store, self.project["id"], {"action": name, "revision": self.view()["revision"], **payload})

    def rerun(self, *, empty=False):
        project = lifecycle.load(self.store, self.project["id"])
        project = lifecycle.save_search(self.store, project,
            {"fields": project["question_structured"], "query": "light AND memory", "review_id": project["review_id"]},
            rerun=True)
        self.assertFalse(self.view()["ready"])
        if empty:
            folder = lifecycle.evidence_dir(self.store, project)
            review = self.store.root / "review-plans" / project["review_id"]
            write_json(review / "pubmed.json", {"query": project["query"], "records": []})
            write_json(folder / "know-job.json", {**know_job.IDLE, "status": "done", "total": 0,
                                                  "screening_version": screening.VERSION, "review_id": project["review_id"]})
        else:
            complete_search(self.store, project)
        self.assertTrue(self.view()["ready"])

    def partial_review(self):
        folder = lifecycle.evidence_dir(self.store, self.project)
        review = self.store.root / "review-plans" / self.project["review_id"]
        source = read_json(review / "pubmed.json")
        screening_data = read_json(review / "screening.json")
        saved = read_json(folder / "evidence.json")
        paper = {**source["records"][0], "pmid": "30", "digest": "30-fixture", "title": "Unresolved fixture"}
        source["records"].append(paper)
        screening_data["decisions"]["30"] = {**screening_data["decisions"]["10"], "digest": paper["digest"]}
        unchecked = {**saved["rows"][0]["findings"][0], "endpoint": "Unsupported endpoint"}
        saved["rows"].append({**saved["rows"][0], **paper, "status": "needs attention",
                              "reason": "A passage could not be verified.", "findings": [unchecked]})
        job = read_json(folder / "know-job.json")
        job.update(status="needs attention", step="Extraction", total=3, done=2, errors={"Extraction": "Retry pending"})
        write_json(review / "pubmed.json", source)
        write_json(review / "screening.json", screening_data)
        write_json(folder / "evidence.json", saved)
        write_json(folder / "know-job.json", job)
        write_json(folder / "know-sources.json", {
            key: {"matches": [], "terms": "Synthetic search", "searched_at": "2020-01-01"}
            for key in ("trials", "geo", "openml")
        })
        self.project = lifecycle.update_stage(self.store, self.project["id"], "know",
                                              {"status": "needs attention", "summary": "One extraction needs review."})
        return folder

    def test_frame_can_use_verified_papers_when_one_extraction_needs_review(self):
        folder = self.partial_review()
        project = lifecycle.present(self.store, self.project)
        self.assertEqual(project["stages"]["know"]["status"], "needs attention")
        self.assertEqual(know_job.status(self.store, self.project["id"])["status"], "needs attention")
        handoff = project["journey"]["handoffs"]["know"]
        self.assertTrue(handoff["ready"])
        self.assertEqual(handoff["next_label"], "Go ahead: frame with verified papers")
        artifact = project["journey"]["started_from"]["frame"][0]
        self.assertEqual(artifact["coverage"], {"verified": 2, "included": 3})
        next_step = project_agent.suggest(self.store, self.project, "know")
        self.assertEqual((next_step["stage"], next_step["coverage"]), ("frame", artifact["coverage"]))
        state = self.view()
        self.assertEqual(state["coverage"], artifact["coverage"])
        self.assertEqual(state["evidence_fingerprint"], artifact["fingerprint"])
        candidate = state["recommendations"][0]
        self.action("pin", ref=candidate["ref"])
        context = frame.context(self.store, self.project, candidate["ref"])
        self.assertEqual({row["pmid"] for row in context["rows"]}, {"10", "20"})
        self.assertNotIn("30", {receipt["id"] for receipt in candidate["receipts"]})
        raw = evidence.current_rows(folder, {pmid: pmid + "-fixture" for pmid in ("10", "20", "30")})
        current_map = evidence.gap_map(raw)
        self.assertNotIn("Unsupported endpoint", current_map["matrix"]["columns"])
        self.assertIn(candidate["plan_id"], opportunity_plan.attach(folder, current_map["matrix"]))
        archive = journey_history.evidence_map(self.store, self.project, artifact["fingerprint"])["map"]
        self.assertTrue(any(note["code"] == "incomplete" for note in archive["reviewer"]))

    def test_unattempted_papers_and_missing_searches_still_block_the_handoff(self):
        folder = self.partial_review()
        source = read_json(folder / "know-sources.json")
        write_json(folder / "know-sources.json", {"trials": source["trials"]})
        self.assertFalse(self.view()["ready"])
        write_json(folder / "know-sources.json", source)
        data = read_json(folder / "evidence.json")
        data["rows"][-1]["awaiting_manual"] = True
        write_json(folder / "evidence.json", data)
        self.assertFalse(self.view()["ready"])
        self.assertFalse(journey.handoff(self.store, self.project, "know")["ready"])

    def test_cap_atomic_swap_and_notes(self):
        for title in ("First idea", "Second idea", "Third idea", "Fourth idea", "Fifth idea"):
            self.action("idea", title=title)
        before = self.view()
        path = frame.folder(self.store, self.project) / "shortlist.json"
        saved = path.read_bytes()
        target = before["recommendations"][0]["ref"]
        for action, extra, error in (("pin", {}, "shortlist is full"), ("swap", {"replace": "other"}, "swap out")):
            with self.assertRaisesRegex(ValueError, error):
                self.action(action, ref=target, **extra)
            self.assertEqual(saved, path.read_bytes())
        replaced = before["pins"][1]["ref"]
        self.action("note", ref=replaced, note="Keep the alternate population.")
        after = self.action("swap", ref=target, replace=replaced)
        self.assertEqual(len(after["pins"]), 5)
        self.assertEqual(after["pins"][-1]["ref"], target)
        self.assertEqual(after["parked"][0]["note"], "Keep the alternate population.")
        self.action("park", ref=target)
        restored = self.action("pin", ref=replaced)["pins"][-1]
        self.assertEqual((restored["ref"], restored["note"]), (replaced, "Keep the alternate population."))
        with self.assertRaisesRegex(ValueError, "shortlist changed"):
            frame.apply(self.store, self.project["id"], {"action": "park", "revision": before["revision"], "ref": replaced})

    def test_parked_item_and_missing_pin_survive_a_real_search_version_change(self):
        first, second = self.view()["recommendations"]
        self.action("pin", ref=first["ref"])
        self.action("pin", ref=second["ref"])
        self.action("note", ref=second["ref"], note="Review the earlier time point.")
        self.action("park", ref=second["ref"])
        self.rerun(empty=True)
        active = self.view()
        self.assertEqual(active["search_version"], 2)
        self.assertEqual(active["total"], 0)
        self.assertEqual((active["pins"][0]["ref"], active["pins"][0]["status"]), (first["ref"], "missing"))
        self.assertEqual((active["parked"][0]["ref"], active["parked"][0]["note"]),
                         (second["ref"], "Review the earlier time point."))
        self.assertEqual(self.action("pin", ref=second["ref"])["pins"][-1]["status"], "missing")
        with self.assertRaisesRegex(ValueError, "current opportunity"):
            frame.context(self.store, lifecycle.load(self.store, self.project["id"]), second["ref"])

    def test_full_text_resolution_removes_only_the_resolved_candidate(self):
        candidate = self.view()["recommendations"][0]
        self.action("pin", ref=candidate["ref"])
        folder = lifecycle.evidence_dir(self.store, self.project)
        artifact = journey.evidence_source(self.store, self.project)
        report = journey_history.evidence_map(self.store, self.project, artifact["fingerprint"])["map"]
        rows, _ = journey_history.manuscript_rows(self.store, self.project, artifact["fingerprint"])
        comparison = candidate["comparison"]
        gap = next(gap for gap in report["untested"] if
                   full_text_evidence._identity(gap, gap["endpoint"]) ==
                   full_text_evidence._identity(comparison, comparison["endpoint"]))
        full_text_evidence.save(folder, report, rows, {"gap": gap, "pmid": candidate["receipts"][0]["id"],
             "locator": "Table 1", "timing": "confirmed", "time_point": gap["time_point"]})
        result = self.view()
        self.assertNotIn(candidate["ref"], {item["ref"] for item in result["recommendations"]})
        self.assertEqual(result["pins"][0]["status"], "missing")
        self.assertTrue(result["recommendations"])

    def test_excludes_know_aliases_and_already_reported_comparisons(self):
        for reason, options in (
                ("The same publication describes this comparison and reports the outcome under another time-point label.", {}),
                ("This comparison already reports a similarly named outcome.", {}),
                ("Possible alias", {"review": {"visit_alias": True}}),
                ("Reported", {"count": 1})):
            with self.subTest(reason=reason):
                cell = {"count": 0, **options}
                cell["review"] = {"reason": reason, "priority": "check", "plan_id": "plan", **options.get("review", {})}
                self.assertFalse(frame._eligible(cell))

    def test_suggestions_validate_receipts_and_preserve_parked_decisions(self):
        current = self.view()
        first, second = current["recommendations"]
        self.assertTrue(first["receipts"][0]["quote"])
        author = openai_review.by("model-replay")

        def suggest(view, ref):
            return frame.apply_suggestions(self.store, self.project["id"], [{"ref": ref, "by": author}],
                revision=view["revision"], evidence_fingerprint=view["evidence_fingerprint"])

        with self.assertRaisesRegex(ValueError, "supporting evidence"):
            suggest(current, "invented-ref")
        self.assertEqual(self.view()["revision"], current["revision"])
        self.assertEqual(suggest(current, first["ref"])["pins"][0]["pinned_by"], author)
        parked = self.action("park", ref=first["ref"])
        self.assertEqual(suggest(parked, first["ref"])["pins"], [])
        self.rerun()
        after = self.view()
        self.assertFalse(after["suggested"])
        self.assertEqual(after["parked"][0]["ref"], first["ref"])
        self.assertEqual(suggest(after, first["ref"])["pins"], [])
        self.assertNotEqual(first["ref"], second["ref"])

    def test_check_context_is_bound_to_the_lens_but_not_personal_notes(self):
        result = self.action("idea", title="Use an existing cohort", fields={"outcomes": "Follow-up appointments"})
        ref = result["pins"][0]["ref"]
        self.assertEqual(result["pins"][0]["source"], "researcher")
        self.assertEqual(result["pins"][0]["receipts"], [])

        def current():
            return frame.context(self.store, lifecycle.load(self.store, self.project["id"]), ref)

        before = current()
        self.action("note", ref=ref, note="Check whether the archive is available.")
        self.assertEqual(current()["inputs_fingerprint"], before["inputs_fingerprint"])
        self.action("lens", lens="public_health")
        self.assertEqual(current()["lens"], "public_health")
        self.assertNotEqual(current()["inputs_fingerprint"], before["inputs_fingerprint"])
        result = self.action("choose", ref=ref)
        self.assertEqual(result["selection"], ref)
        self.assertNotIn("study_brief", lifecycle.load(self.store, self.project["id"]))
        self.assertEqual(read_json(frame.folder(self.store, self.project) / "shortlist.json")["lens"], "public_health")

    def test_public_health_setting_and_population_scale_survive_lens_switches(self):
        fields = {"population": "Working-age adults", "setting": "Rural district clinics", "population_scale": "District"}
        with self.assertRaisesRegex(ValueError, "question fields"):
            self.action("idea", title="Compare attendance", fields=fields)
        public_health = self.action("lens", lens="public_health")
        self.assertEqual(self.action("lens", lens="public_health")["revision"], public_health["revision"])
        item = self.action("idea", title="Compare attendance", fields=fields)["pins"][0]
        self.assertEqual(item["fields"], fields)
        ref = item["ref"]
        self.action("lens", lens="clinical_lab")
        project = lifecycle.load(self.store, self.project["id"])
        context = frame.context(self.store, project, ref, lens="public_health")
        self.assertEqual(context["lens"], "public_health")
        self.assertEqual(context["opportunity"]["inputs_fingerprint"], item["inputs_fingerprint"])
        self.assertEqual(context["opportunity"]["fields"], fields)
        self.assertEqual(self.view()["lens"], "clinical_lab")

    def test_researcher_idea_reads_matching_saved_sources_without_using_other_visits(self):
        fields = {"species": "mouse", "exposure": "Light exposure", "comparison": "Control",
                  "outcomes": "Recall score", "time_frame": "Day 14"}
        current = self.action("idea", title="Check the published recall comparison", fields=fields)
        pinned = current["pins"][0]
        context = frame.context(self.store, self.project, pinned["ref"])
        self.assertEqual([receipt["id"] for receipt in context["opportunity"]["receipts"]], ["10"])
        self.assertIn("higher recall score", context["opportunity"]["receipts"][0]["quote"])
        self.assertEqual(pinned["receipts"], [])  # The idea remains authored by the researcher.
        different = self.action("idea", title="Check a separate visit", fields={**fields, "time_frame": "Day 7"})
        context = frame.context(self.store, self.project, different["pins"][-1]["ref"])
        self.assertEqual(context["opportunity"]["receipts"], [])

    def test_changing_the_selected_opportunity_after_analysis_requires_a_reason(self):
        project, locked = locked_lab(self.store, self.project)
        project = journey_changes.apply(self.store, project["id"], {"stage": "frame", "action": "legacy_brief",
                                        "fingerprint": locked["fingerprint"]})
        brief = project["study_brief"]
        analyse_lab(self.store, project, locked, "real")
        state = self.action("idea", title="Review an alternate endpoint")
        ref = state["pins"][0]["ref"]
        with self.assertRaisesRegex(ValueError, "HARKing"):
            self.action("choose", ref=ref)
        self.assertIsNone(self.view()["selection"])
        reason = "Plan an independent follow-up study."
        self.assertEqual(self.action("choose", ref=ref, reason=reason)["selection"], ref)
        current = lifecycle.load(self.store, project["id"])
        decision, = journey_changes.post_data_changes(current)
        self.assertEqual((decision["action"], decision["reason"], decision["result_fingerprint"]),
                         ("choose_frame", reason, ref))
        self.assertEqual(journey.design_versions(current), [locked])
        self.assertEqual(current["study_brief"], brief)
