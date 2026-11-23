import copy
import json
import unittest

from evolab import dox_ef_model as ef
from evolab.storage import VIRTUAL_MOUSE_STAMP


class CardiacCurveTests(unittest.TestCase):
    def test_future_administrations_do_not_change_the_past(self):
        model = {"onset": 7, "slope": .8, "reference": 65}
        full = [[0, 3], [7, 3], [14, 3]]
        self.assertEqual(ef.prediction(model, 6, full), ef.prediction(model, 6, full[:1]))
        self.assertEqual(ef.prediction(model, 0, full)["ef"], 65)
        self.assertGreater(ef.prediction(model, 20, full[:1])["ef"], ef.prediction(model, 20, full)["ef"])

    def test_frozen_study_has_no_path_into_training(self):
        rows = ef.training_data()
        data = ef.report()
        self.assertGreaterEqual(data["studies"], 2)
        self.assertNotIn(ef.VALIDATION_STUDY, [r["study"] for r in rows])
        self.assertEqual(ef.fit(rows), data["model"])
        held_out = json.loads((ef.DATA / "dox_ef_validation.json").read_text())
        with self.assertRaisesRegex(ValueError, "Reserved"):
            ef.fit(rows + held_out)
        frozen = json.loads((ef.DATA / "dox_ef_fit.json").read_text())
        changed = copy.deepcopy(held_out)
        changed[0]["treated"] = 0
        result = ef.validate(frozen, changed)
        self.assertNotEqual(result["mae"], data["validation"]["mae"])
        self.assertEqual(result["visits"][0]["predicted_ef"], data["validation"]["visits"][0]["predicted_ef"])
        self.assertAlmostEqual(data["validation"]["mae"],
                               sum(abs(v["predicted_contrast"] - (v["treated"] - v["control"]))
                                   for v in data["validation"]["visits"]) / len(held_out))
        changed[0]["day"] += 1
        with self.assertRaisesRegex(ValueError, "schedule"):
            ef.validate(frozen, changed)

    def test_curve_changes_with_dose_and_guards_unsupported_inputs(self):
        data = ef.report()
        dose = data["schedules"][0]["original_dose"]
        full = ef.trajectory(data, 0, dose)
        half = ef.trajectory(data, 0, dose/2)
        zero = ef.trajectory(data, 0, 0)
        self.assertEqual(full["data_kind"], VIRTUAL_MOUSE_STAMP)
        self.assertEqual(full["points"][0]["contrast"], 0)
        self.assertEqual(zero["points"][-1]["ef"], data["model"]["reference"])
        self.assertLess(full["points"][-1]["ef"], half["points"][-1]["ef"])
        for invalid in (True, -1, float("nan"), 250, 10**500, None):
            with self.assertRaises(ValueError):
                ef.trajectory(data, 0, invalid)
        with self.assertRaises(ValueError):
            ef.trajectory(data, -1, dose)
