import tempfile
import unittest
from unittest.mock import patch

from evolab import journey, journey_history, know_job, lifecycle
from evolab.storage import Store, read_json, write_json
from test_journey import ask, complete_search


class JourneyHistoryTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.store = Store(root.name)
        for target in ("evolab.ai_gateway._transport", "evolab.egress.open"):
            guard = patch(target, side_effect=AssertionError("Unexpected external call"))
            guard.start()
            self.addCleanup(guard.stop)
        self.project = complete_search(self.store, ask(self.store, lifecycle.create(
            self.store, "Does light exposure change a memory score?")))
        folder = lifecycle.evidence_dir(self.store, self.project)
        review = self.store.root / "review-plans" / self.project["review_id"]
        decisions = read_json(review / "screening.json")
        decisions["decisions"]["20"]["status"] = "excluded"
        write_json(review / "screening.json", decisions)
        saved = read_json(folder / "know-job.json")
        write_json(folder / "know-job.json", {**saved, "total": 1})
        write_json(folder / "know-sources.json", {name: {"matches": []} for name in ("trials", "geo", "openml")})

    def test_same_search_change_preserves_read_only_map_and_fingerprint(self):
        prior = journey.evidence_source(self.store, self.project)
        before = journey_history.evidence_map(self.store, self.project, prior["fingerprint"])
        self.assertEqual(before["map"]["matrix"]["columns"], ["Recall score"])
        know_job.set_inclusion(self.store, self.project["id"], "20", digest="20-fixture", include=True)
        updated = lifecycle.load(self.store, self.project["id"])
        current = journey.evidence_source(self.store, updated)
        self.assertEqual(current["id"], prior["id"])
        self.assertNotEqual(current["fingerprint"], prior["fingerprint"])
        self.assertEqual(journey_history.evidence_map(self.store, updated, prior["fingerprint"]), before)
        history = journey.present(self.store, updated)["history"]["know"]
        self.assertEqual([item["fingerprint"] for item in history], [current["fingerprint"], prior["fingerprint"]])
        self.assertEqual(history[1]["href"], "history/know/" + prior["fingerprint"])

        archive = lifecycle.project_dir(self.store, updated["id"]) / "journey" / "evidence" / f"{prior['fingerprint']}.json"
        changed = read_json(archive)
        changed["map"]["matrix"]["columns"] = []
        write_json(archive, changed)
        with self.assertRaisesRegex(ValueError, "fingerprint check"):
            journey_history.evidence_map(self.store, updated, prior["fingerprint"])
