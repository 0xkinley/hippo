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

    def test_consistency_runs_once_then_three_pairs_on_one_settled_allowance(self):
        from scripts.eval_meter import NANO
        calls = []
        def batch(suites, budget, directory):
            calls.append((directory.name, tuple(suites), budget))
            # An unconfirmed charge must reduce the next batch's available funds.
            return {"provider_cost_nano_usd": NANO // 2, "unknown_max_nano_usd": NANO // 10,
                    "passed": ["case"], "failed": ["failure"] if directory.name == "sweep" else []}
        with tempfile.TemporaryDirectory() as temp, patch.object(runner, "live_directory", return_value=Path(temp)), \
                patch.object(runner, "live_batch", side_effect=batch):
            with patch("subprocess.check_output", return_value="feed123\n"), patch("subprocess.run"):
                self.assertEqual(runner.consistency_run(3), 1)
            record = json.loads((Path(temp) / "campaign.json").read_text())
        self.assertEqual(calls, [("sweep", tuple(runner.SUITES), 2),
                                 ("consistency-1", ("novelty", "extraction"), 2),
                                 ("consistency-2", ("novelty", "extraction"), 1.8),
                                 ("consistency-3", ("novelty", "extraction"), 1.2)])
        self.assertEqual(record["commit"], "feed123")
        self.assertEqual(record["provider_cost_nano_usd"], 2 * NANO)
        self.assertEqual(record["unknown_max_nano_usd"], 4 * NANO // 10)
        self.assertEqual(record["batches"][0]["failed"], 1)

    def test_three_dollar_sweep_keeps_suite_ceiling(self):
        def suite(*, live, budget, case_results):
            self.assertTrue(live)
            self.assertEqual(budget, 2)
            case_results.append({"case": "cardio", "passed": True, "run": {"id": "fixture"}})

        with tempfile.TemporaryDirectory() as tmp, patch.object(runner, "expected_cases", return_value=["cardio"]):
            summary = runner.live_batch({"summary": suite}, 3, Path(tmp))
            ledger = (Path(tmp) / "usage.jsonl").read_text().splitlines()
        self.assertEqual(json.loads(ledger[0])["budget_nano_usd"], 3_000_000_000)
        self.assertEqual(summary["passed"], ["cardio"])
