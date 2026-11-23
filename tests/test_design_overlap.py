import unittest

from evolab.design_workflow import _published_design_overlap
from evolab.project_agent import _design_alternatives


class DesignOverlapTests(unittest.TestCase):
    def setUp(self):
        self.design = {
            "species": "mouse", "strain": "A", "sex": "female", "primary_outcome": "Ejection fraction",
            "time_points": ["Baseline", "Day 8"],
            "arms": [
                {"name": "Vehicle"},
                {"intervention": "A", "coexposure": "", "cumulative_dose_mg_kg": 10},
                {"intervention": "", "coexposure": "B", "cumulative_dose_mg_kg": None},
                {"intervention": "A", "coexposure": "B", "cumulative_dose_mg_kg": 10},
            ],
        }
        base = {"pmid": "1", "cohort_id": "cohort A", "species": "mouse", "strain": "A", "sex": "female",
                "endpoint": "EF", "comparator": "vehicle", "scale": "percentage_points", "day": 7,
                "exposure": "A", "coexposure": "", "dose_mg_kg": 10, "dose_status": "reported"}
        self.records = [
            base,
            {**base, "exposure": "B", "dose_mg_kg": None, "dose_status": "not applicable"},
            {**base, "coexposure": "B"},
        ]
        self.publications = {"1": {"author": "Example", "date": "2026"}}

    def overlap(self, records=None):
        return _published_design_overlap(self.design, self.records if records is None else records, self.publications)

    def test_documented_comparisons_match_at_a_nearby_visit(self):
        self.assertEqual(self.overlap(), {"pmid": "1", "label": "Example, 2026", "day": 7, "planned_day": 8})
        self.design["time_points"] = ["Day 7"]
        self.assertEqual(self.overlap()["planned_day"], 7)

    def test_different_comparison_cohort_dose_or_animals_do_not_match(self):
        for override in ({"cohort_id": "other cohort"}, {"dose_mg_kg": 20}, {"day": 6}, {"sex": "male"},
                         {"dose_status": "unreported"}, {"coexposure": "C"}, {"comparator": "Placebo"}):
            with self.subTest(override=override):
                self.assertIsNone(self.overlap([*self.records[:2], {**self.records[2], **override}]))
        self.assertIsNone(self.overlap(self.records[:2]))

    def test_evo_proposes_another_sex_only_if_the_comparison_is_missing(self):
        match = self.overlap()
        alternate = _design_alternatives(self.design, match, self.records)
        self.assertEqual([item["label"] for item in alternate],
                         ["Compare the same exposures in male mice", "Measure recovery after day 8",
                          "Compare a different cumulative dose"])

        later = {**self.records[2], "day": 21}
        male = {**self.records[2], "sex": "male"}
        alternate = _design_alternatives(self.design, match, [*self.records, later, male])
        self.assertEqual([item["label"] for item in alternate],
                         ["Measure recovery after day 21", "Compare a different cumulative dose"])
