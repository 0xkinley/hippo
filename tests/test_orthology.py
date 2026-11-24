import tempfile
import unittest
from unittest.mock import patch

from evolab import lab_workflow, literature_http, orthology, review_plan, trial_results
from evolab.storage import Store


NCT = "NCT01234567"
OUTCOME = {"outcome": "Ejection fraction", "assay": "continuous", "assessment_time": "Week 4",
           "plot_unit": "%", "group_summaries": [{"group": group, "time_point": "Week 4", "mean": mean}
                                                for group, mean in (("Vehicle", 70), ("Treated", 60))]}
DESIGN = {"species": "Mouse", "time_points": ["Baseline", "Week 4"], "arms": [
    {"name": "Vehicle", "intervention": "Vehicle", "coexposure": ""},
    {"name": "Treated", "intervention": "Treatment", "coexposure": "Coexposure"},
]}


def registry_study(*, endpoint="Ejection fraction", visit="28 days", unit="Percent", statistic="MEAN",
                   category="", model="PARALLEL", coexposure="Other: Coexposure", control="Vehicle",
                   treated_mean="52", n="12", group_id="B", ambiguous_count=False):
    counts = [{"groupId": "A", "value": n}, {"groupId": "B", "value": n}]
    if ambiguous_count:
        counts.append({"groupId": "A", "value": "2"})
    return {"protocolSection": {
        "identificationModule": {"nctId": NCT, "briefTitle": "A registered study"},
        "statusModule": {}, "designModule": {"designInfo": {"interventionModel": model}},
        "armsInterventionsModule": {"armGroups": [
            {"label": "A", "type": "EXPERIMENTAL", "interventionNames": ["Drug: Treatment", coexposure]},
            {"label": control, "type": "PLACEBO_COMPARATOR", "interventionNames": ["Other: Vehicle"]},
        ]},
    }, "resultsSection": {"outcomeMeasuresModule": {"outcomeMeasures": [{
        "reportingStatus": "POSTED", "title": endpoint, "type": "PRIMARY", "timeFrame": visit, "paramType": statistic,
        "unitOfMeasure": unit, "groups": [{"title": "A", "id": "A"}, {"title": control, "id": group_id}],
        "denoms": [{"units": "Participants", "counts": counts}],
        "classes": [{"categories": [{"title": category, "measurements": [
            {"groupId": "A", "value": treated_mean}, {"groupId": "B", "value": "61"},
        ]}]}],
    }]}}}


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
        self.assertEqual(orthology._human_papers(papers, {"nppa"}, "nppa", mouse, observed=True)[0]["consistency"],
                         "Same observed direction.")
        result = orthology._human_papers(papers, {"nppa"}, "nppa", mouse, observed=False)[0]
        self.assertIn("Practice data", result["consistency"])
        self.assertIn("123456", result["url"])
        broad_match = orthology._human_papers(papers, {"nppa"}, "nppa expression", mouse, observed=True)[0]
        self.assertIn("123456", broad_match["url"])
        self.assertIn("needs a comparable group", broad_match["consistency"])

    def test_imported_trial_appears_without_discovery_and_supplies_traceable_direction(self):
        review = review_plan.draft(self.store, {"question": "Does treatment change ejection fraction?"})
        trial_results.import_for_review(self.store, review["id"], NCT, download=lambda _: registry_study())
        project = {"id": "project", "review_id": review["id"]}
        analysis = {"design_fingerprint": "locked", "data_kind": "real", "outcomes": [OUTCOME]}
        versions = [{"fingerprint": "locked", "design": DESIGN}]
        source = {"id": NCT, "title": "Ejection fraction", "url": "https://clinicaltrials.gov/"}
        geo = {"id": "GSE1", "title": "Ejection fraction", "organism": "Homo sapiens", "url": "https://www.ncbi.nlm.nih.gov/"}
        resources = {"trials": [], "geo": [geo]}
        with (patch.object(orthology.experiment_design, "state", return_value={"versions": versions}),
              patch.object(orthology.design_workflow, "current_evidence", return_value=({}, [])),
              patch.object(orthology.know_job, "resources", return_value=resources)):
            records = orthology.translate(self.store, project, analysis)["outcomes"][0]["evidence"]
            self.assertNotIn("direction", records[0])
            self.assertEqual(records[1]["id"], NCT)
            self.assertEqual(records[1]["kind"], "Posted trial result")
            self.assertEqual(records[1]["direction"], "decrease")
            self.assertEqual(records[1]["consistency"], "Same direction in the reported group means.")
            self.assertIn("A 52 versus Vehicle 61 Percent", records[1]["by"])
            resources["trials"].append(source)
            records = orthology.translate(self.store, project, {**analysis, "data_kind": "synthetic"})["outcomes"][0]["evidence"]
            self.assertEqual([record["id"] for record in records], ["GSE1", NCT])
            self.assertNotIn("direction", records[1])
            self.assertIn("Practice data", records[1]["consistency"])

    def test_trial_direction_needs_a_unique_comparable_result(self):
        mouse = orthology._mouse_comparisons(OUTCOME, DESIGN)

        def trial(**settings):
            snapshot = {"record": registry_study(**settings), "imported": "2026-11-24"}
            imported = trial_results.comparison(snapshot)
            return orthology._supporting_resources({"trials": [], "geo": []}, [imported],
                                                   {"ejection fraction"}, "ejection fraction", OUTCOME, mouse,
                                                   observed=True)[0]

        self.assertEqual(trial(treated_mean="82")["consistency"], "Opposite direction in the reported group means.")
        for settings in ({"endpoint": "Change from baseline in ejection fraction"}, {"visit": "Baseline"},
                         {"visit": "Week 5"}, {"unit": "Fraction"}, {"statistic": "MEDIAN"},
                         {"category": "Participants who responded"}, {"model": "CROSSOVER"},
                         {"coexposure": "Other: Another therapy"}, {"control": "Usual care"},
                         {"group_id": "A"}, {"treated_mean": "61"}, {"treated_mean": "NA"}, {"treated_mean": "130"},
                         {"treated_mean": "-5"},
                         {"treated_mean": "1e999"}, {"n": "0"}, {"ambiguous_count": True}):
            with self.subTest(settings=settings):
                record = trial(**settings)
                self.assertNotIn("direction", record)
                self.assertIn("comparable outcome", record["consistency"])

    def test_trial_result_groups_require_unique_source_ids_and_titles(self):
        for settings in ({"control": "a"}, {"group_id": "A"}, {"ambiguous_count": True}):
            with self.subTest(settings=settings):
                trial = trial_results.comparison({"record": registry_study(**settings), "imported": "2026-11-24"})
                self.assertFalse(trial["rows"][0]["distinct_arms"])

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
