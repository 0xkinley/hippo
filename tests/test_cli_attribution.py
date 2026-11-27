"""Check the terminal entry point and reports without a model or a worker."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ai_identity_scan import scan
from evolab import __main__ as cli, ai_display, comparison, research
from evolab.storage import Store, sha256


class CliAttributionTests(unittest.TestCase):
    def command(self, *arguments, code=0):
        stdout, stderr = StringIO(), StringIO()
        with patch("sys.argv", ["hippo", *map(str, arguments)]), redirect_stdout(stdout), redirect_stderr(stderr):
            try:
                result = cli.main()
            except SystemExit as error:
                result = error.code
        self.assertEqual(code, result, stderr.getvalue())
        for name, stream in (("stdout", stdout), ("stderr", stderr)):
            scan(self, name, stream.getvalue().encode())
        return stdout.getvalue(), stderr.getvalue()

    def test_help_errors_and_existing_url_option(self):
        for command in ("run", "compare-workflows", "profile-comparison"):
            with self.subTest(command=command):
                self.assertIn("--ai-url", self.command(command, "--help")[0])
        self.assertIn("--ai-url", self.command("run", "--ollama-url", code=2)[1])
        for option in ("--ai-url", "--ollama-url"):
            with self.subTest(option=option), patch.object(cli, "create_project", side_effect=ValueError(
                    "OpenAI failed to respond for private-deployment.")) as create:
                self.assertIn("failed to respond", self.command("run", "--evoscientist", "private-deployment", option,
                                                               "http://localhost:5050", code=1)[1])
                self.assertEqual({"model": "private-deployment", "url": "http://localhost:5050"},
                                 create.call_args.args[1]["evoscientist"])

    def test_resuming_old_study_keeps_signed_report_and_exact_provenance(self):
        with TemporaryDirectory() as folder:
            store = Store(folder)
            state = research.create_project(store, {})
            project = store.project_dir(state["id"])
            state.update(status="completed", events=[{"message": "Finished (private-deployment)."}],
                         hypothesis_generation={"provider": "azure", "model": "private-deployment", "count": 3,
                                                "source": "EvoScientist", "version": "1.0"},
                         code_generation={"provider": "OpenAI", "model": "gpt-4.1", "attempts": 2})
            store.save(state)
            original = project / "report.md"
            original.write_text("# Results\n\n## Research protocol\nGenerated with private-deployment via Ollama.\n")
            digest = sha256(original)
            output, _ = self.command("--root", folder, "resume", state["id"])
            result = json.loads(output)
            visible = Path(result["report"])
            scan(self, "report.md", visible.read_bytes())
            self.assertIn("Generated with AI assistance", visible.read_text())
            self.assertEqual({"count": 3, "source": "Evo"}, result["hypotheses"])
            self.assertEqual({"attempts": 2}, result["code_generation"])
            self.assertEqual(digest, sha256(original))
            self.assertEqual(state, store.load(state["id"]))

    def test_new_study_report_is_neutral_and_hashes_the_delivered_report(self):
        with TemporaryDirectory() as folder:
            store = Store(folder)
            state = research.create_project(store, {})
            project = store.project_dir(state["id"])
            state.update(research_protocol={}, provenance={"files": {}, "container_limits": {
                "cpu_cores": 1, "memory_mib": 256, "pids": 3}},
                hypothesis_generation={"provider": "openai", "model": "private-deployment", "count": 3, "seconds": 2},
                code_generation={"provider": "bedrock", "model": "claude-3", "source_file": "estimator.py", "seconds": 3},
                verification={"reason": "No reply from private-deployment."})
            research.report(project, state)
            report = project / "report.md"
            scan(self, report.name, report.read_bytes())
            self.assertIn(ai_display.DRAFT, report.read_text())
            self.assertIn("3 baseline interventions", report.read_text())
            self.assertEqual(sha256(report), json.loads((project / "manifest.json").read_text())["artifacts"]["report.md"])

    def test_profile_prints_cost_measurements_and_omits_service_details(self):
        with TemporaryDirectory() as folder:
            totals = {"wall_seconds": 2, "worker_cpu_seconds": 1, "container_attempts": 3}
            cost = {"evaluation": {}, "optimization": {
                "full": totals, "extra": totals, "original_development": totals, "input_tokens": 0, "output_tokens": 0,
                "model_calls": 0, "host_python_cpu_seconds": 1}, "shared_generation": {
                "model": "private-deployment", "model_calls": 1, "input_tokens": 42, "output_tokens": 18,
                "model_eval_seconds": 1, "wall_seconds": 2, "same_code_sha256": True}}
            summary = {"protocol": {"original": "first", "optimized": "second", "prior_uci_duplicates_removed": 0},
                       "shared_setup_seconds": 2, "tasks": {}, "mean_difference": 0,
                       "passed_workflow_gate": False, "cost_profile": cost}
            comparison.write_report(Path(folder), summary, {})
            with patch("evolab.profiling.profile_comparison", return_value=cost):
                output, _ = self.command("profile-comparison", folder)
            result = json.loads(output)
            self.assertEqual(42, result["shared_generation"]["input_tokens"])
            self.assertNotIn("model", result["shared_generation"])
            report = Path(result["report"])
            self.assertIn("42 input tokens", report.read_text())
            scan(self, report.name, report.read_bytes())
