"""End-to-end offline checks for the Frame evaluation and its safety limits."""

from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from evolab import journey, lifecycle
from evolab.storage import Store
from scripts import eval_frame


class FrameEvaluationTests(unittest.TestCase):
    def test_replay_scores_saved_projects_and_signed_artifacts(self):
        with tempfile.TemporaryDirectory() as scratch, redirect_stdout(StringIO()):
            output = Path(scratch) / "report"
            results = eval_frame.evaluate(output)
            on_disk = json.loads((output / "summary.json").read_text())
            self.assertEqual(on_disk["gap_matches"], 10)
            self.assertEqual(on_disk["gap_total"], 10)
            self.assertTrue(results["passed"])
            self.assertIn("Independent researcher approval is pending", on_disk["label_provenance"])
            store = Store(on_disk["workspace"])
            self.assertEqual(len(lifecycle.projects(store)), 3)
            for row in on_disk["projects"].values():
                project = lifecycle.load(store, row["id"])
                self.assertTrue(journey.handoff(store, project, "frame")["ready"])
                self.assertEqual(row["alternatives"], 3)
                self.assertTrue(row["traceable"] and row["three_distinct"])
                self.assertGreaterEqual(row["frame_seconds"], row["seconds_to_locked_brief"])
                self.assertLess(row["frame_seconds"], eval_frame.TIME_TARGET)
            self.assertEqual(on_disk["projects"]["cardio"]["repetition_check"]["positive_control"], "42977987")
            self.assertIsNone(on_disk["projects"]["cardio"]["repetition_check"]["locked_design_overlap"])
            self.assertTrue(on_disk["projects"]["chart"]["chart_handoff"]["approval_unfilled"])
            self.assertTrue(on_disk["projects"]["population"]["catalog_reference"])

    def test_rejects_live_in_ci_and_over_budget_before_creating_output(self):
        with tempfile.TemporaryDirectory() as scratch, patch.dict(os.environ, {"CI": "true"}):
            output = Path(scratch) / "report"
            with self.assertRaisesRegex(ValueError, "recorded evaluation"):
                eval_frame.evaluate(output, live=True)
            self.assertFalse(output.exists())
            with self.assertRaisesRegex(ValueError, "at most USD 2"):
                eval_frame.evaluate(output, budget=2.5)
            self.assertFalse(output.exists())
