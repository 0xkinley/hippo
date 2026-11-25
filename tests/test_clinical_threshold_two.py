"""At k=2 a lone two-person arm must not signal a one-event split."""
from copy import deepcopy
import unittest

from evolab import clinical_results as results
from test_clinical_results import LOCKED, pack


class ThresholdTwoTests(unittest.TestCase):
    def test_zero_one_and_two_events_produce_the_same_saved_output(self):
        protocol = {**LOCKED, "time_to_event": False}
        for group in results.GROUPS:
            packages = []
            for n_events in range(3):
                rows = [{"group": group, "outcome_event": int(i < n_events), "age": 35, "age_90_plus": False,
                         "binary_field": 0, "event_days": 7 if i < n_events else None, "followup_days": 7}
                        for i in range(2)]
                package, _, exact = pack(rows, locked=protocol, k=2)
                self.assertEqual(exact["incidence"][group]["events"], n_events)
                packages.append(package)
            self.assertEqual(packages[0], packages[1])
            self.assertEqual(packages[2], packages[1])
            counts = packages[1]["aggregates"]["counts"]
            self.assertTrue(all(counts[key] == results.UNREPORTED for key in results.PRIMARY_CELLS))
            self.assertEqual(packages[1]["aggregates"]["test"], {"direction": None, "p_band": None})
            tampered = deepcopy(packages[0])
            for g in results.GROUPS:
                tampered["aggregates"]["counts"][g + "/events"] = 0
                tampered["aggregates"]["counts"][g + "/non_events"] = counts[g + "/analysed"]
            with self.assertRaises(ValueError):
                results.validate_package(tampered, protocol, 2)
