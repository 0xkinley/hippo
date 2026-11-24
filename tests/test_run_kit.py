import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from evolab import design_workflow, experiment_design, lifecycle, project_agent, run_kit, study_types, virtual_mouse
from evolab.storage import Store, VIRTUAL_MOUSE_STAMP, read_json, write_json
from lab_demo import OUTCOME, prepare


class RunKitTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = Store(temporary.name)
        self.project, self.version = prepare(self.store)
        self.folder = lifecycle.project_dir(self.store, self.project["id"])

    def wait_for(self, match):
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            run = run_kit.state(self.store, self.project)["run"]
            if run and match(run):
                return run
            time.sleep(.02)
        self.fail("The run never reached the requested state.")

    @staticmethod
    def steps(run):
        return {step["id"]: step for step in run["steps"]}

    def start(self, **settings):
        return run_kit.start(self.store, self.project, {"seed": 42, **settings})["run"]

    def test_real_tools_approval_retry_notebook_and_downloads(self):
        started = self.start()
        identifier = started["id"]
        result = self.wait_for(lambda run: run["status"] == "failed")
        steps = self.steps(result)
        self.assertEqual({step["id"] for step in steps.values() if step["status"] == "failed"}, {"schedule"})
        self.assertIn("start date", steps["schedule"]["error"])
        self.assertEqual(steps["ethics"]["status"], "needs approval")
        self.assertIn("preview", steps["ethics"]["outputs"])
        self.assertEqual(steps["stats"]["outputs"]["verdict"], "Review needed")
        self.assertEqual(steps["ethics-check"]["outputs"]["verdict"], "Review needed")
        self.assertTrue(steps["virtual-mouse"]["outputs"]["summary"].startswith("No prediction available for 9 comparisons"))
        self.assertFalse(steps["virtual-mouse"]["outputs"]["findings"])
        self.assertNotIn("dry_run", steps["virtual-mouse"]["outputs"])
        self.assertEqual(steps["virtual-mouse"]["outputs"]["data_kind"], VIRTUAL_MOUSE_STAMP)
        self.assertNotIn("seed", result)
        with self.assertRaisesRegex(ValueError, "Release"):
            run_kit.download(self.store, self.project, identifier, "restricted-ethics-draft.docx")
        with self.assertRaises(FileNotFoundError):
            run_kit.download(self.store, self.project, identifier, "../state.json")
        with self.assertRaisesRegex(ValueError, "Only the ethics"):
            run_kit.approve(self.store, self.project, {"run_id": identifier, "step_id": "schedule"})

        pending = run_kit.retry(self.store, self.project, {"run_id": identifier, "step_id": "schedule",
                                                            "start_date": "2026-12-04"})["run"]
        self.assertEqual(pending["status"], "running")
        result = self.wait_for(lambda run: run["status"] == "needs approval")
        self.assertEqual(self.steps(result)["schedule"]["attempt"], 2)
        calendar, mime = run_kit.download(self.store, self.project, identifier, "assessment-calendar.ics")
        self.assertIn(b"DTSTART;VALUE=DATE:20261204", calendar)
        self.assertIn("text/calendar", mime)
        approved = run_kit.approve(self.store, self.project, {"run_id": identifier, "step_id": "ethics"})["run"]
        self.assertEqual(approved["status"], "done")
        self.assertEqual(set(step["status"] for step in approved["steps"]), {"done"})
        self.assertTrue(all(step["started"] and step["finished"] for step in approved["steps"]))
        draft, mime = run_kit.download(self.store, self.project, identifier, "restricted-ethics-draft.docx")
        self.assertTrue(draft.startswith(b"PK"))
        self.assertIn("wordprocessingml", mime)
        record = run_kit.template_record(self.store, self.project, identifier)
        self.assertEqual(record["seed"], 42)
        self.assertEqual(record["fingerprint"], self.version["fingerprint"])
        self.assertEqual(len(record["templates"]), 6)
        self.assertEqual(record["dry_run"]["data_kind"], VIRTUAL_MOUSE_STAMP)
        self.assertEqual(len(record["dry_run"]["entries"]), 12)
        notes = project_agent.notebook(self.store, self.project)
        self.assertEqual(len({note["id"] for note in notes}), len(notes))
        self.assertEqual({note["action"] for note in notes}, {step["title"] for step in approved["steps"]})
        self.assertEqual(len(notes), len(approved["steps"]) + 2)
        self.assertIsNone(self.project.get("lab_datasets"))
        self.assertFalse((self.store.root / "virtual-mouse" / "calibration.json").exists())

    def test_stop_keeps_completed_work_and_resume_retries_interrupted_step(self):
        entered, release = threading.Event(), threading.Event()

        def tool(store, project, version, run, step_id, stopped):
            if step_id == "randomise":
                entered.set()
                self.assertTrue(release.wait(10))
            return {"summary": step_id}, {}

        with patch.object(run_kit, "_tools", side_effect=tool):
            started = self.start(start_date="2026-12-04")
            identifier = started["id"]
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(run_kit.start(self.store, self.project, {})["run"]["id"], identifier)
                state = run_kit.stop(self.store, self.project, {"run_id": identifier})["run"]
                self.assertEqual(state["status"], "stopping")
            finally:
                release.set()
            stopped = self.wait_for(lambda run: run["status"] == "stopped")
            self.assertEqual(self.steps(stopped)["design"]["status"], "done")
            self.assertEqual(self.steps(stopped)["randomise"]["status"], "queued")
            self.assertEqual(self.steps(stopped)["randomise"]["outputs"], {})
            run_kit.retry(self.store, self.project, {"run_id": identifier})
            resumed = self.wait_for(lambda run: run["status"] == "needs approval")
            self.assertEqual(self.steps(resumed)["randomise"]["attempt"], 2)
            self.assertEqual(self.steps(resumed)["design"]["attempt"], 1)

    def test_helpers_run_in_parallel(self):
        barrier = threading.Barrier(3, timeout=4)

        def tool(store, project, version, run, step_id, stopped):
            if step_id in {"stats", "ethics-check", "virtual-mouse"}:
                barrier.wait()
            return {"summary": step_id}, {}

        with patch.object(run_kit, "_tools", side_effect=tool):
            self.start(start_date="2026-12-04")
            result = self.wait_for(lambda run: run["status"] not in run_kit.ACTIVE)
        self.assertEqual(result["status"], "needs approval")
        self.assertTrue(all(step["status"] == "done" for step in result["steps"] if step["group"] == "helpers"))

    def test_orphaned_worker_and_stale_design_are_distinct(self):
        with patch.object(run_kit, "_launch", side_effect=lambda store, project, folder, version, run, owner: owner.close()):
            original = self.start()
        # The launch target did not take ownership or execute.
        marker = run_kit._run_file(run_kit._folder(self.store, self.project), original["id"])
        self.assertEqual(read_json(marker)["status"], "running")
        state = run_kit.state(self.store, self.project)["run"]
        self.assertEqual(state["status"], "stopped")
        self.assertTrue(state["current"])
        self.relock()
        self.assertFalse(run_kit.state(self.store, self.project)["run"]["current"])
        with self.assertRaisesRegex(ValueError, "design changed"):
            run_kit.retry(self.store, self.project, {"run_id": original["id"]})

    def relock(self):
        next_version = {k: v for k, v in self.version.items() if k != "fingerprint"}
        next_version.update(version=2, parent=self.version["fingerprint"], reason="Amended protocol")
        next_version["fingerprint"] = experiment_design._hash(next_version)
        self.project["experiment_design"]["versions"].append(next_version)
        write_json(self.folder / "project.json", self.project)

    def test_a_new_lock_blocks_release_of_the_old_ethics_draft(self):
        def tool(store, project, version, run, step_id, stopped):
            return {"summary": step_id}, {"restricted-ethics-draft.docx": b"draft"} if step_id == "ethics" else {}

        with patch.object(run_kit, "_tools", side_effect=tool):
            started = self.start(start_date="2026-12-04")
            self.wait_for(lambda run: run["status"] == "needs approval")
        self.relock()
        identifier = started["id"]
        with self.assertRaisesRegex(ValueError, "design changed"):
            run_kit.approve(self.store, self.project, {"run_id": identifier, "step_id": "ethics"})
        with self.assertRaisesRegex(ValueError, "Release"):
            run_kit.download(self.store, self.project, identifier, "restricted-ethics-draft.docx")

    def test_partial_artifacts_stay_hidden_until_the_step_is_successful(self):
        write = run_kit.write_bytes

        def tool(store, project, version, run, step_id, stopped):
            files = {"assessment-schedule.csv": b"schedule", "assessment-calendar.ics": b"calendar"}
            return {"summary": step_id}, files if step_id == "schedule" else {}

        def fail_calendar(path, raw):
            if path.suffix == ".ics":
                raise OSError("simulated disk failure")
            write(path, raw)

        with patch.object(run_kit, "_tools", side_effect=tool):
            with self.assertLogs(run_kit.LOG, "ERROR"), patch.object(run_kit, "write_bytes", side_effect=fail_calendar):
                started = self.start(start_date="2026-12-04")
                self.wait_for(lambda run: run["status"] == "failed")
            identifier = started["id"]
            with self.assertRaises(FileNotFoundError):
                run_kit.download(self.store, self.project, identifier, "assessment-schedule.csv")
            run_kit.retry(self.store, self.project, {"run_id": identifier, "step_id": "schedule"})
            self.wait_for(lambda run: run["status"] == "needs approval")
            self.assertEqual(run_kit.download(self.store, self.project, identifier, "assessment-calendar.ics")[0], b"calendar")

    def test_no_start_for_unlocked_and_clinical_placeholder_projects(self):
        unlocked = lifecycle.create(self.store, "A study with a design to lock")
        self.assertFalse(run_kit.state(self.store, unlocked)["available"])
        with self.assertRaisesRegex(ValueError, "Lock"):
            run_kit.start(self.store, unlocked, {})
        clinical = lifecycle.create(self.store, "Chart study with future preparation", study_types.CLINICAL)
        state = run_kit.state(self.store, clinical)
        self.assertEqual(len(state["steps"]), 6)
        self.assertTrue(all(step["placeholder"] for step in state["steps"]))
        with self.assertRaisesRegex(ValueError, "coming soon"):
            run_kit.start(self.store, clinical, {})
        self.assertFalse(run_kit._folder(self.store, clinical).exists())

    def test_supported_dry_run_uses_locked_visit_and_actual_interval_engine(self):
        papers = [{"pmid": name, "digest": name + "-v1", "species": "mouse", "status": "checked",
                   "by": "checked by researcher", "producer": "EvoLab researcher edit",
                   "publication_types": ["Journal Article"], "findings": []} for name in ("101", "102")]
        design = self.version["design"]
        arm = design["arms"][1]
        query = design_workflow._arm_query(design, arm, OUTCOME, 28, arm["cumulative_dose_mg_kg"], arm["coexposure"])
        for index, paper in enumerate(papers):
            virtual_mouse.save_measurement(self.folder, papers, {**query, "pmid": paper["pmid"], "record_type": "arms",
                "locator": "Synthetic fixture table", "unit": "%", "control_mean": 60, "control_sd": 3, "control_n": 8,
                "treated_mean": 50 + index, "treated_sd": 4, "treated_n": 8})
        with patch.object(design_workflow, "current_evidence", return_value=(self.folder, papers)):
            output, files = run_kit._dry_run(self.store, self.project, self.version, lambda: False)
        entry = next(row for row in output["dry_run"]["entries"] if row["outcome"] == OUTCOME and row["group"] == arm["name"])
        self.assertEqual(entry["query"]["day"], 28)
        self.assertEqual(entry["visit"], "Week 4")
        self.assertEqual(entry["studies"], ["101", "102"])
        self.assertEqual(entry["status"], "predicted")
        self.assertAlmostEqual(entry["effect"], -9.5)
        self.assertLess(entry["prediction_interval"][0], entry["effect"])
        self.assertGreater(entry["prediction_interval"][1], entry["effect"])
        self.assertTrue(any("2 contributing publications" in finding and "Few independent studies" in finding
                            for finding in output["findings"]))
        self.assertIn(VIRTUAL_MOUSE_STAMP.encode(), next(iter(files.values())))
        self.assertFalse((self.store.root / "virtual-mouse" / "calibration.json").exists())

    def test_stats_recomputes_original_power_without_switching_the_blocked_analysis(self):
        locked = self.version["design"]
        design = {**locked, "layout": "two_group", "strategy": "replication", "arms": locked["arms"][:2]}
        inputs = {"mode": "manual", "source": "Planning fixture", "means": [60, 55], "sds": [3, 3]}
        power = design_workflow._power_estimate(design, inputs)
        design.update(n_per_group=power["n_per_group"], power={**power, "inputs": inputs})
        design["analysis_plan"] = experiment_design._analysis(design)
        output, _ = run_kit._stats({"design": design})
        self.assertEqual(output["verdict"], "Review needed")
        self.assertTrue(any("reproduce the locked enrolment" in finding for finding in output["findings"]))
        self.assertTrue(any("blocked analysis needs a separate power review" in finding for finding in output["findings"]))
