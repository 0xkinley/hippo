"""End-to-end offline checks for the Frame evaluation and its safety limits."""

from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from evolab import brief_jobs, journey, lifecycle
from evolab.agents import brief_writer, runtime
from evolab.storage import Store
from scripts import eval_frame


class FrameEvaluationTests(unittest.TestCase):
    def test_replay_scores_saved_projects_and_signed_artifacts(self):
        with tempfile.TemporaryDirectory() as scratch, redirect_stdout(StringIO()):
            output = Path(scratch) / "report"
            with patch.object(eval_frame.brief_jobs, "start", wraps=eval_frame.brief_jobs.start) as generate:
                results = eval_frame.evaluate(output)
            on_disk = json.loads((output / "summary.json").read_text())
            self.assertEqual(on_disk["gap_matches"], 10)
            self.assertEqual(on_disk["gap_total"], 10)
            self.assertEqual(on_disk["brief_target"], 3)
            self.assertEqual([request.args[3]["target_count"] for request in generate.call_args_list], [3, 3, 3])
            self.assertTrue(results["passed"])
            self.assertIn("Independent researcher approval is pending", on_disk["label_provenance"])
            store = Store(on_disk["workspace"])
            self.assertEqual(len(lifecycle.projects(store)), 3)
            for row in on_disk["projects"].values():
                project = lifecycle.load(store, row["id"])
                self.assertTrue(journey.handoff(store, project, "frame")["ready"])
                self.assertEqual(row["alternatives"], 3)
                self.assertTrue(row["traceable"] and row["three_distinct"])
                run = runtime.load_run(store, project["id"], row["run_id"])
                receipt = next(item for item in run["receipts"] if item["tool"] == brief_writer.INPUT)
                self.assertEqual(run["output"]["receipts"], [receipt["id"]])
                self.assertEqual(row["writer_input_receipt"], receipt["id"])
                self.assertGreaterEqual(row["frame_seconds"], row["seconds_to_locked_brief"])
                self.assertLess(row["frame_seconds"], eval_frame.TIME_TARGET)
            self.assertEqual(on_disk["projects"]["cardio"]["repetition_check"]["positive_control"], "42977987")
            self.assertIsNone(on_disk["projects"]["cardio"]["repetition_check"]["locked_design_overlap"])
            self.assertTrue(on_disk["projects"]["chart"]["chart_handoff"]["approval_unfilled"])
            self.assertTrue(on_disk["projects"]["population"]["catalog_reference"])

            # A valid-looking set cannot borrow citations from another request or
            # a variant from a previous binding.
            cardio = on_disk["projects"]["cardio"]
            project = lifecycle.load(store, cardio["id"])
            states = brief_jobs.view(store, project)
            run = runtime.load_run(store, project["id"], cardio["run_id"])
            self.assertTrue(eval_frame._quality(project, states, run)["traceable"])
            source_step = next(index for index, step in enumerate(run["steps"]) if step["tool"] == brief_writer.INPUT)
            for path, value in ((("status",), "failed"), (("launch", "job"), "other-job"),
                                (("launch", "brief_target_count"), None),
                                (("launch", "brief_binding"), {}), (("output", "receipts"), ["r999"]),
                                (("steps", source_step, "result_digest"), "changed-result"),
                                (("output", "variants", "first", "title"), "Changed proposal title"),
                                (("output", "variants", "first", "route"), "user_data")):
                with self.subTest(path=path):
                    altered = deepcopy(run)
                    container = altered
                    for key in path[:-1]:
                        container = container[key]
                    container[path[-1]] = value
                    self.assertFalse(eval_frame._quality(project, states, altered)["traceable"])
            states["variants"][0]["based_on"] = {}
            self.assertFalse(eval_frame._quality(project, states, run)["traceable"])

    def test_rejects_live_in_ci_and_over_budget_before_creating_output(self):
        with tempfile.TemporaryDirectory() as scratch, patch.dict(os.environ, {"CI": "true"}):
            output = Path(scratch) / "report"
            with self.assertRaisesRegex(ValueError, "recorded evaluation"):
                eval_frame.evaluate(output, live=True)
            self.assertFalse(output.exists())
            with self.assertRaisesRegex(ValueError, "at most USD 2"):
                eval_frame.evaluate(output, budget=2.5)
            self.assertFalse(output.exists())
