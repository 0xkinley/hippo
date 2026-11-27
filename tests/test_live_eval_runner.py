import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import run_agent_evals as runner


class LiveEvalRunnerTests(unittest.TestCase):
    def test_expected_cases_match_the_scored_fixtures(self):
        cases = [case for suite in runner.SUITES for case in runner.expected_cases(suite)]
        self.assertEqual(len(cases), 62)
        self.assertEqual(len(set(cases)), len(cases))

    def test_suite_exception_preserves_completed_case_and_baseline(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reviews = root / "docs/reviews"
            reviews.mkdir(parents=True)
            baseline = reviews / "milestone-7-evals.md"
            baseline.write_text("Previous baseline.\n")
            def suite(*, case_results, **_):
                case_results.append({"case":"cardio","passed":True,"run":{"id":"fixture"}})
                raise ValueError("private diagnostic contents")
            with patch.object(runner, "ROOT", root), patch.object(runner, "expected_cases", return_value=["cardio","clinical"]):
                self.assertEqual(1, runner.run_live({"summary":suite}, 2))
            folder, = root.glob("evals/agents/live-runs/*/*")
            summary = json.loads((folder/"summary.json").read_text())
            self.assertEqual((summary["passed"], summary["failed"], summary["requests"] if "requests" in summary else 0),
                             (["cardio"], ["clinical"], 0))
            self.assertEqual(json.loads((folder/"summary-clinical.json").read_text())["omission"], "suite_error")
            self.assertTrue(baseline.read_text().startswith("Previous baseline.\n"))
            for path in folder.iterdir():
                self.assertNotIn("private diagnostic contents", path.read_text())
