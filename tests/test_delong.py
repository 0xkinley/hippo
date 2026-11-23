import math
import tempfile
import unittest

import numpy as np

from evolab.delong import holm_adjust, paired_delong, run_saved
from evolab.storage import Store, read_json, sha256, write_json


class DeLongTests(unittest.TestCase):
    def test_tied_scores_against_explicit_patient_pairs(self):
        y = np.array([1, 0, 1, 0, 1, 0, 0])
        a = np.array([3, 2, 2, 3, 4, 2, 1])
        b = np.array([1, 3, 1, 2, 3, 0, 2])
        wins = []
        for scores in (a, b):
            wins.append(np.array([[float(pos > neg) + .5 * (pos == neg)
                                   for neg in scores[y == 0]] for pos in scores[y == 1]]))
        diff = wins[0] - wins[1]
        variance = diff.mean(axis=1).var(ddof=1) / 3 + diff.mean(axis=0).var(ddof=1) / 4
        raw = paired_delong(y, a, b)
        self.assertAlmostEqual(raw["candidate"], wins[0].mean())
        self.assertAlmostEqual(raw["baseline"], wins[1].mean())
        self.assertAlmostEqual(raw["gain"], diff.mean())
        self.assertAlmostEqual(raw["standard_error"], math.sqrt(variance))
        self.assertAlmostEqual(raw["p"], math.erfc(abs(diff.mean()) / math.sqrt(2 * variance)))
        np.testing.assert_allclose(raw["interval"], diff.mean() + np.array([-1, 1]) * 1.95996398454 * math.sqrt(variance))
        reverse = paired_delong(y[::-1], b[::-1], a[::-1])
        self.assertAlmostEqual(raw["p"], reverse["p"])
        np.testing.assert_allclose(raw["interval"], -np.array(reverse["interval"][::-1]))

    def test_degenerate_scores_small_groups_and_invalid_inputs(self):
        for baseline in ([0, 0, 1, 1], [1, 1, 0, 0]):
            result = paired_delong([0, 0, 1, 1], [0, 0, 1, 1], baseline)
            self.assertIsNone(result["p"])
            self.assertIn("zero", result["reason"])
        self.assertIsNone(paired_delong([0, 1, 1], [1, 1, 2], [0, 1, 2])["interval"])
        for y, scores in (([0, 1], [math.nan, 2]), ([0, 2], [1, 2]), ([0, 0], [1, 2]), ([0, 1], [0])):
            with self.assertRaises(ValueError):
                paired_delong(y, scores, [1, 2])

    def test_holm_preserves_order_and_planned_family_size(self):
        self.assertEqual(holm_adjust([.35, .031, .01, .03]), [.35, .09, .04, .09])
        sparse = holm_adjust([None, .01, None, .2])
        self.assertEqual(sparse[:3], [None, .04, None])
        self.assertAlmostEqual(sparse[3], .6)

    def test_verified_inputs_and_stable_supplement(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            state = {"id": "abcdef012345", "kind": "multisite", "status": "completed"}
            folder = store.project_dir(state["id"])
            plan = {"metric": "auroc", "fingerprint": "locked", "mode": "pool", "basket": {"sources": [{"dataset": "X"}]}, "draws": 500}
            records = [dict(source="X", labelled_row=i+1, outcome=y, pool={"candidate": a, "baseline": b, "fold": 1})
                       for i, (y, a, b) in enumerate([(1, 2, 1), (0, 1, 2), (1, 0, 1), (0, 0, 0)])]
            scores = {"candidate": .625, "baseline": .5, "gain": .125, "interval": [-.5, .6], "replayed": True}
            verified = {"sites": [{"id": "X", "name": "Hospital X", "n": 4, "positive": 2, "pool": scores}], "rows": 4, "replayed": True}
            files = {"plan.json": plan, "predictions.json": records, "verification.json": verified}
            for name, data in files.items():
                write_json(folder / name, data)
            manifest = {"project": state["id"], "artifacts": {k: sha256(folder/k) for k in files}, "provenance": {"plan_fingerprint": "locked"}}
            write_json(folder / "manifest.json", manifest)
            result = run_saved(store, state)
            self.assertEqual(result["sites"][0]["pool"]["bootstrap_interval"], scores["interval"])
            self.assertNotIn("repeat", result["sites"][0])
            self.assertEqual(run_saved(store, state), result)
            records[0]["labelled_row"] = 2
            write_json(folder / "predictions.json", records)
            with self.assertRaisesRegex(ValueError, "differs from"):
                run_saved(store, state)
            manifest["artifacts"]["predictions.json"] = sha256(folder / "predictions.json")
            write_json(folder / "manifest.json", manifest)
            with self.assertRaisesRegex(ValueError, "identities"):
                run_saved(store, state)
            self.assertEqual(read_json(folder / "delong.json"), result)
