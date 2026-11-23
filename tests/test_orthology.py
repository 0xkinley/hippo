import tempfile
import unittest
from unittest.mock import patch

from evolab import lab_workflow, literature_http, orthology
from evolab.storage import Store


class OrthologyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = Store(directory.name)

    def test_bundled_table_checks_its_source_and_preserves_multiple_identifiers(self):
        metadata, pairs = orthology._load(self.store)
        self.assertEqual(metadata["pair_count"], 16_536)
        self.assertEqual(len(pairs), metadata["pair_count"])
        self.assertEqual(orthology._ortholog("Nppa expression", pairs)["human"], "NPPA")
        self.assertEqual(orthology._ortholog("Bax protein abundance", pairs)["human"], "BAX")
        self.assertEqual(len(pairs["slc35f3"]["mouse_entrez"]), 2)
        self.assertIsNone(orthology._ortholog("Ejection fraction", pairs))

    def test_refresh_uses_the_named_report_and_preserves_last_good_cache(self):
        report = b"MGI:123\tTest\t567\tHGNC:987\tTEST\t890\n"
        with patch.object(literature_http, "read", return_value=report) as source:
            metadata = orthology.refresh(self.store)
        source.assert_called_once_with(orthology.SOURCE)
        self.assertEqual(metadata["pairs"], 1)
        before = orthology._load(self.store)
        with patch.object(literature_http, "read", return_value=b"<html>Maintenance</html>"):
            with self.assertRaisesRegex(ValueError, "unexpected identifiers"):
                orthology.refresh(self.store)
        self.assertEqual(orthology._load(self.store), before)

    def test_direction_requires_comparable_exposure_and_controls(self):
        mouse = [{"terms": ["treatment", "coexposure"], "control": "vehicle", "direction": "increase"}]
        finding = {"intervention": "Treatment and coexposure", "comparator": "Vehicle", "direction": "increase"}
        self.assertEqual(orthology._consistency(finding, mouse), "Same observed direction.")
        self.assertEqual(orthology._consistency({**finding, "direction": "decrease"}, mouse), "Opposite observed direction.")
        self.assertIn("needs a comparable group", orthology._consistency({**finding, "comparator": "Earlier visit"}, mouse))
        self.assertIn("needs a comparable group", orthology._consistency(finding, [{**mouse[0], "terms": ["treatment"]}]))

    def test_practice_papers_keep_citations_without_directional_claims(self):
        finding = {"species": "human", "endpoint": "NPPA", "direction": "increase",
                   "intervention": "Treatment", "comparator": "Vehicle"}
        papers = [{"pmid": "123456", "title": "Human reference", "by": "Test fixture", "findings": [finding]}]
        mouse = [{"terms": ["treatment"], "control": "vehicle", "direction": "increase"}]
        self.assertEqual(orthology._human_papers(papers, {"nppa"}, mouse, observed=True)[0]["consistency"],
                         "Same observed direction.")
        result = orthology._human_papers(papers, {"nppa"}, mouse, observed=False)[0]
        self.assertIn("Practice data", result["consistency"])
        self.assertIn("123456", result["url"])

    def test_repeated_visits_do_not_create_independent_calibration_votes(self):
        query = {"endpoint": "Ejection fraction", "scale": "percentage_points", "species": "mouse",
                 "exposure": "treatment", "coexposure": "", "comparator": "vehicle"}

        def entry(day, animals):
            return {"eligible": True, "visit": f"Day {day}", "measurement": {**query, "cohort_members": animals}}

        first = entry(3, ["a", "b", "c"])
        last = entry(5, ["a", "b"])
        independent = entry(3, ["d", "e"])
        selected = lab_workflow._calibration_measurements([first, last, independent], ["Day 3", "Day 5"])
        self.assertEqual(selected, [last["measurement"], independent["measurement"]])
        self.assertFalse(first["eligible"])
