import json
import tempfile
import unittest
from pathlib import Path

from evolab import memory, publish
from evolab.storage import Store, sha256, write_json


def digits_study(store, project_id, created, replayed=True, winner_accuracy=0.99):
    directory = store.project_dir(project_id)
    trials = [
        {"id": "baseline", "name": "Nearest centroid · pixels", "accuracy": 0.90, "status": "completed", "artifact": "trials/baseline.json"},
        {"id": "exp-01", "name": "Nearest centroid · edges", "accuracy": 0.85, "status": "completed", "artifact": "trials/exp-01.json",
         "parent": "baseline"},
        {"id": "exp-02", "name": "kNN (k=1) · pixels", "accuracy": winner_accuracy, "status": "completed", "artifact": "trials/exp-02.json",
         "parent": "baseline"},
    ]
    for row in trials:
        write_json(directory / row["artifact"], {"id": row["id"]})
    write_json(directory / "verification.json", {"status": "verified"})
    artifacts = {name: sha256(directory / name) for name in ("verification.json", *(row["artifact"] for row in trials))}
    write_json(directory / "manifest.json", {"artifacts": artifacts, "provenance": {"files": []}})
    state = {
        "id": project_id, "title": "Digits", "objective": "Improve accuracy.", "created": created, "finished": created,
        "status": "completed", "budget": {"candidates": 2, "seconds": 60}, "executor": "local", "trials": trials, "events": [],
        "verification": {"status": "verified", "winner": "exp-02", "candidate": 0.97, "baseline": 0.88, "gain": 0.09,
                         "interval": [0.05, 0.13], "test_examples": 242, "validation_reproduced": True, "test_reproduced": replayed},
        "provenance": {"workflow_version": "ordered-v1"},
    }
    store.save(state)
    return state


class MemoryTests(unittest.TestCase):
    def test_only_replayed_studies_enter_memory_and_repeats_replicate(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            digits_study(store, "aaaaaaaaaaaa", "2026-01-01T00:00:00+00:00")
            digits_study(store, "bbbbbbbbbbbb", "2026-01-02T00:00:00+00:00")
            digits_study(store, "cccccccccccc", "2026-01-03T00:00:00+00:00", replayed=False)
            entries = memory.findings(store)
            self.assertEqual({entry["type"] for entry in entries}, {"result", "negative"})
            result = next(entry for entry in entries if entry["type"] == "result")
            self.assertEqual([rep["study"] for rep in result["replications"]], ["aaaaaaaaaaaa", "bbbbbbbbbbbb"])
            self.assertTrue(result["evidence"]["intact"])
            self.assertNotIn("cccccccccccc", json.dumps(entries))

    def test_tampered_evidence_is_flagged(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            digits_study(store, "aaaaaaaaaaaa", "2026-01-01T00:00:00+00:00")
            (store.project_dir("aaaaaaaaaaaa") / "verification.json").write_text("{}")
            result = next(entry for entry in memory.findings(store) if entry["type"] == "result")
            self.assertFalse(result["evidence"]["intact"])

    def test_recall_only_sees_earlier_studies(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            first = digits_study(store, "aaaaaaaaaaaa", "2026-01-01T00:00:00+00:00")
            second = digits_study(store, "bbbbbbbbbbbb", "2026-01-02T00:00:00+00:00", winner_accuracy=0.98)
            self.assertEqual(memory.recall(store, first), [])
            self.assertEqual({entry["study"] for entry in memory.recall(store, second)}, {"aaaaaaaaaaaa"})


class PublishTests(unittest.TestCase):
    authors = {"authors": [{"name": "Ada Lovelace", "orcid": "0000-0002-1825-0097"}]}

    def test_unverified_study_cannot_be_published(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            digits_study(store, "aaaaaaaaaaaa", "2026-01-01T00:00:00+00:00", replayed=False)
            with self.assertRaisesRegex(ValueError, "did not replay"):
                publish.build(store, "aaaaaaaaaaaa", self.authors)

    def test_authors_are_validated(self):
        for authors in ([], [{"name": "A"}], [{"name": "Ada", "orcid": "1234"}]):
            with self.assertRaises(ValueError):
                publish.clean_authors(authors)

    def test_package_and_zenodo_draft_never_publish(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            digits_study(store, "aaaaaaaaaaaa", "2026-01-01T00:00:00+00:00")
            record = publish.build(store, "aaaaaaaaaaaa", self.authors)
            folder = Path(directory) / "projects" / "aaaaaaaaaaaa" / "publication"
            self.assertIn("hippo is not listed as an author", (folder / "paper.md").read_text())
            self.assertIn('orcid: "https://orcid.org/0000-0002-1825-0097"', (folder / "CITATION.cff").read_text())
            self.assertIsNone(record["doi"])
            calls = []

            def fake(method, url, token, body=None, content_type=None):
                calls.append((method, url))
                if method == "POST":
                    return {"id": 7, "metadata": {"prereserve_doi": {"doi": "10.5072/zenodo.7"}},
                            "links": {"bucket": "https://sandbox.zenodo.org/api/files/b", "html": "https://sandbox.zenodo.org/deposit/7"}}
                return {}

            with self.assertRaisesRegex(ValueError, "Zenodo credential"):
                publish.zenodo_draft(store, "aaaaaaaaaaaa", {}, environ={}, send=fake)
            with self.assertRaisesRegex(ValueError, "Confirm"):
                publish.zenodo_draft(store, "aaaaaaaaaaaa", {}, environ={"ZENODO_TOKEN": "t"}, send=fake)
            self.assertEqual(calls, [])
            result = publish.zenodo_draft(store, "aaaaaaaaaaaa", {"confirm_release": True},
                                          environ={"ZENODO_TOKEN": "t"}, send=fake)
            self.assertFalse(any("publish" in url for _, url in calls))
            self.assertEqual(result["zenodo"]["doi"], "10.5072/zenodo.7")
            self.assertIn("doi: 10.5072/zenodo.7", (folder / "CITATION.cff").read_text())

    def test_patient_derived_evidence_stays_out_of_zenodo(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            state = digits_study(store, "aaaaaaaaaaaa", "2026-01-01T00:00:00+00:00")
            state["kind"] = "icu"
            store.save(state)
            with self.assertRaisesRegex(ValueError, "patient-derived"):
                publish.zenodo_draft(store, "aaaaaaaaaaaa", {"confirm_release": True, "confirm_data_terms": True},
                                    environ={"ZENODO_TOKEN": "t"}, send=None)


if __name__ == "__main__":
    unittest.main()
