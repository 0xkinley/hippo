"""A restart retires clinical row snapshots before serving either kind of workspace."""

import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from evolab import clinical_disclosure_migration, clinical_migration, clinical_results, clinical_workflow, experiment_design, lifecycle, manuscript, paper_export, server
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

    def test_v1_estimates_and_draft_history_are_upgraded_before_serving_and_survive_a_restart(self):
        store = Store(self.root)
        project = lifecycle.create(store, "Is the outcome associated with exposure?", "clinical_retrospective")
        folder = lifecycle.project_dir(store, project["id"])
        locked = {"version": 1, "parent": None, "protocol": APPROVED, "analysis_plan": {"adjust": False}}
        locked["fingerprint"] = experiment_design._hash(locked)
        project["clinical_design"] = {"revision": 1, "versions": [locked]}
        old = read_json(Path(__file__).parent / "fixtures/clinical-results-v1.json")
        self.assertEqual(old["protocol_fingerprint"], locked["fingerprint"])
        account, when = "ab" * 32, "2026-05-08T00:00:00+00:00"
        receipt = {"text": clinical_workflow.ATTESTATION, "user_hash": account,
                   "time": when, "protocol_fingerprint": locked["fingerprint"]}
        envelope = {"attestation": receipt, "package": old, "literature": []}
        identifier = experiment_design._hash([old, [], account])[:16]
        run = {"id": identifier, "digest": experiment_design._hash(envelope), "created": when,
               "data_kind": "real", "fingerprint": locked["fingerprint"], "min_cell": 5,
               "dataset_fingerprint": old["dataset_fingerprint"]}
        project["clinical_runs"] = [run]
        write_json(folder / "project.json", project)
        path = folder / "clinical-results" / (identifier + ".json")
        write_json(path, envelope)
        archive = folder / "clinical-aggregate-archive/old.json"
        write_json(archive, {"aggregates": old["aggregates"], "data_kind": "real", "min_cell": 5, "figures": old["figures"],
                             "protocol_fingerprint": locked["fingerprint"], "provenance": "Pre-browser aggregate archive"})

        def read_v1(pkg, protocol, k):
            return clinical_results._validate_package(pkg, protocol, k, legacy=True)
        with patch.object(clinical_results, "validate_package", side_effect=read_v1):
            draft = manuscript.generate(store, project, {"run_id": identifier})["draft"]
        draft_path = folder / "manuscripts" / (draft["id"] + ".json")
        section = next(s for s in draft["sections"] if s["id"] == "results")
        self.assertIn("0.25", str(section["paragraphs"]))
        section["history"].append({"paragraphs": copy.deepcopy(section["paragraphs"])})
        author_text = "The risk ratio was 0.25 (95% CI 0.078408–0.797109). Check ascertainment."
        researcher = manuscript._paragraph(author_text, "researcher", manuscript.RESEARCHER)
        section["paragraphs"].append(researcher)
        section["history"][0]["paragraphs"].append(copy.deepcopy(researcher))
        section["status"] = "accepted"
        write_json(draft_path, draft)
        replace = Path.replace
        def interrupt_install(source, target):
            if source.suffix == ".upgrade":
                raise InterruptedError
            return replace(source, target)
        with patch.object(Path, "replace", interrupt_install), self.assertRaises(InterruptedError):
            clinical_migration.migrate(store.root, 5)
        clinical_migration.migrate(store.root, 5)
        self.assertFalse(path.with_suffix(".upgrade").exists())
        saved = read_json(path)
        safe, _ = reference(locked, "42" * 32, kind="real", n=30, events=(3, 12))
        self.assertEqual(saved, {**envelope, "package": safe})
        self.assertEqual(read_json(archive)["aggregates"], safe["aggregates"])
        self.assertNotIn("figures", read_json(archive))
        self.assertNotIn("dataset_fingerprint", read_json(archive))
        current = lifecycle.load(store, project["id"])
        self.assertEqual(current["stages"]["write"]["status"], "in progress")
        self.assertEqual(clinical_workflow.result_view(store, current, identifier)["attestation"], receipt)
        upgraded = manuscript.state(store, current)["draft"]
        section = next(s for s in upgraded["sections"] if s["id"] == "results")
        self.assertEqual(section["status"], "draft")
        self.assertEqual(upgraded["analysis_digest"], current["clinical_runs"][0]["digest"])
        self.assertIn("Check ascertainment.", str(section["paragraphs"]))
        self.assertNotIn("0.25", str(upgraded["sections"]))
        self.assertNotIn("0.078408", str(upgraded["sections"]))
        self.assertNotIn("0.797109", str(upgraded["sections"]))
        for revision in (section, section["history"][0]):
            kept = next(p for p in revision["paragraphs"] if p["id"] == researcher["id"])
            self.assertEqual(kept["by"], manuscript.RESEARCHER)
            self.assertEqual(kept["text"], "The risk ratio was {complete in local copy} (95% CI "
                             "{complete in local copy}–{complete in local copy}). Check ascertainment.")
        marker = upgraded["private_result_placeholders"][0]["marker"]
        self.assertIn(marker, str(section["paragraphs"]))
        self.assertNotIn("effects", [figure["id"] for figure in upgraded["figures"]])
        self.assertEqual(clinical_workflow.save_result(store, current, {"package": safe, "attested": True},
                                                     min_cell=5, account=account)["id"], identifier)
        self.assertEqual(len(lifecycle.load(store, project["id"])["clinical_runs"]), 1)
        clinical_migration.migrate(store.root, 5)
        self.assertEqual(manuscript.state(store, current)["draft"], upgraded)
        markdown, _ = paper_export.export(store, current, "md", upgraded["revision"], acknowledge_originality=True)
        self.assertIn(marker.encode(), markdown)
        self.assertNotIn(b"0.25", markdown)
        body = "\n\n".join(p["text"] for p in section["paragraphs"])
        with self.assertRaisesRegex(ValueError, "Keep the protected result placeholders"):
            manuscript.save(store, current, {"revision": upgraded["revision"], "section": "results", "text": body.replace(marker, "0.25")})
        manuscript.save(store, current, {"revision": upgraded["revision"], "section": "results", "text": body + " Check follow-up."})

    def test_withdrawn_numbers_keep_protocol_terms_and_pinned_citations_in_prose(self):
        labels = {"exposed": "Dose 0.25 mg", "comparison": "Control"}
        old = {"group_labels": labels, "comparison": {"test": {"p": .25}, "risk_ratio": {"estimate": 95}},
               "paired": [{"estimate": -.23456789}], "survival": {"points": [{"event_free": .725}]}}
        safe = {"comparison": {"test": {"p": None}, "risk_ratio": None}, "paired": [{"estimate": None}],
                "survival": {"points": [{"event_free": None}]}}
        redact = clinical_disclosure_migration._redactor(old, safe, self.lock)
        self.assertEqual(redact("Dose 0.25 mg [PMID 95]. p=0.25. Change −0.23457. Survival 72.5%."),
                         "Dose 0.25 mg [PMID 95]. p={complete in local copy}. Change {complete in local copy}. "
                         "Survival {complete in local copy}%.")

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
