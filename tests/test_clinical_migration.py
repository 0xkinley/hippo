"""A restart retires clinical row snapshots before serving either kind of workspace."""

import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from evolab import clinical_migration, experiment_design, server
from evolab.storage import Store, read_json, write_json
from clinical_fixtures import APPROVED, reference


class ClinicalMigrationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "workspace"
        self.canary = "CANARY-LEGACY-ROW-9381"
        self.lock = {"version": 1, "parent": None, "protocol": APPROVED}
        self.lock["fingerprint"] = experiment_design._hash(self.lock)

    def test_startup_projects_verifiable_aggregates_and_deletes_the_other_legacy_analyses(self):
        _, exact = reference(self.lock, "12" * 32, kind="real", events=(3, 20))
        folder = self.root / "research" / ("a" * 12)
        old = folder / "clinical-analysis"
        runs = []

        def legacy_run(digit, result):
            identifier = digit * 16
            write_json(old / (identifier + ".json"), result)
            runs.append({"id": identifier, "digest": experiment_design._hash(result), "fingerprint": self.lock["fingerprint"],
                         "dataset_id": self.canary})
            return identifier

        valid = legacy_run("a", exact)
        injected = copy.deepcopy(exact)
        injected["flow"]["record_code"] = self.canary
        unsafe = legacy_run("b", injected)
        unbinned = {**exact, "survival": {"groups": {"exposed": {"points": [{"day": 3, "at_risk": 1}]}}}}
        legacy_run("c", unbinned)
        write_json(old / ("d" * 16 + ".json"), {"rows": [{"mrn": self.canary}]})
        row_file = folder / "clinical-data" / (self.canary + ".json")
        write_json(row_file, {"rows": [self.canary]})
        hosted_rows = self.root / "users" / ("9" * 64) / "research" / ("f" * 12) / "clinical-data"
        write_json(hosted_rows / "nested" / "another.json", {"rows": [self.canary]})
        write_json(folder / "project.json", {"study_type": "clinical_retrospective",
            "clinical_design": {"versions": [self.lock], "revision": 1}, "clinical_runs": runs,
            "stages": {"analyse": {"status": "done"}, "write": {"status": "done"}}})
        write_json(folder / "manuscripts" / "current.json", {"id": unsafe})
        write_json(folder / "manuscripts" / (unsafe + ".json"), {"run_id": unsafe, "text": "Author's draft"})

        with patch.object(server, "ThreadingHTTPServer"), patch("builtins.print"), self.assertLogs(
                "evolab.clinical_migration", level="WARNING") as logs:
            server.serve(Store(self.root), 8765, hosting_options={"env": {}})
        self.assertIn("2 record files and 4 old analysis files", logs.output[0])
        self.assertNotIn(self.canary, str(logs.output))
        self.assertFalse(hosted_rows.exists())
        self.assertFalse(row_file.parent.exists())
        self.assertFalse(old.exists())
        retained = list((folder / "clinical-aggregate-archive").iterdir())
        self.assertEqual([p.stem for p in retained], [valid])
        archive = read_json(retained[0])
        self.assertEqual(archive["aggregates"]["counts"]["exposed/events"], "<5")
        self.assertNotIn("dataset_fingerprint", archive)
        self.assertNotIn("source", archive)
        project = read_json(folder / "project.json")
        self.assertEqual(project["clinical_runs"], [])
        self.assertTrue(all(project["stages"][s]["status"] == "not started" for s in ("analyse", "write")))
        self.assertFalse((folder / "manuscripts" / "current.json").exists())
        self.assertTrue((folder / "manuscripts" / (unsafe + ".json")).exists())
        for path in self.root.rglob("*"):
            if path.is_file():
                self.assertNotIn(self.canary.encode(), path.read_bytes(), path.name)
        self.assertEqual(clinical_migration.migrate(self.root, 5), {"row_files": 0, "old_analyses": 0, "aggregate_archives": 0})
        self.assertEqual(read_json(retained[0]), archive)

    def test_symlinks_cannot_remove_files_outside_a_project_and_browser_results_remain_usable(self):
        folder = self.root / "research" / ("e" * 12)
        outside = self.root.parent / "outside"
        write_json(outside / "keep.json", {"original": True})
        current = {"id": "123456789abcdef0", "dataset_fingerprint": "ab" * 32}
        original = {"clinical_runs": [current], "stages": {"analyse": {"status": "done"}}}
        write_json(folder / "project.json", original)
        write_json(folder / "clinical-results" / (current["id"] + ".json"), {"package": "current"})
        (folder / "clinical-data").symlink_to(outside, target_is_directory=True)
        (folder / "clinical-analysis").symlink_to(outside, target_is_directory=True)
        totals = clinical_migration.migrate(self.root, 9)
        self.assertEqual(totals, {"row_files": 1, "old_analyses": 1, "aggregate_archives": 0})
        self.assertFalse((folder / "clinical-data").is_symlink())
        self.assertFalse((folder / "clinical-analysis").is_symlink())
        self.assertTrue(read_json(outside / "keep.json")["original"])
        self.assertEqual(read_json(folder / "project.json"), original)
        self.assertTrue((folder / "clinical-results" / (current["id"] + ".json")).is_file())
