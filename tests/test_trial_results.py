import json
import tempfile
import unittest
from unittest.mock import Mock

from evolab import pubmed_review, review_plan, screening, trial_results
from evolab.storage import Store, write_json

NCT = "NCT01234567"


def study(nct=NCT):
    outcome = {
        "reportingStatus": "POSTED", "type": "SECONDARY", "title": "Change in Vasopressor Dose",
        "timeFrame": "3 hours", "paramType": "MEDIAN", "unitOfMeasure": "micrograms per kilogram per minute",
        "dispersionType": "Inter-Quartile Range",
        "groups": [{"title": "Placebo", "id": "B"}, {"title": "Drug", "id": "A"}],
        "denoms": [{"units": "Participants", "counts": [{"groupId": "B", "value": "9"}, {"groupId": "A", "value": "10"}]}],
        "classes": [{"categories": [{"measurements": [{"groupId": "B", "value": "10"},
            {"groupId": "A", "value": "-28", "lowerLimit": "-677", "upperLimit": "-12"}]}]}],
    }
    return {"protocolSection": {"identificationModule": {"nctId": nct, "briefTitle": "Trial"},
            "statusModule": {"resultsFirstPostDateStruct": {"date": "2026-05-27"}}},
            "resultsSection": {"outcomeMeasuresModule": {"outcomeMeasures": [outcome]}}}


class TrialResultsTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(self.directory.name)
        self.plan = review_plan.draft(self.store, {"question": "Drug X in septic shock?"})

    def tearDown(self):
        self.directory.cleanup()

    def test_any_trial_imports_with_registry_arms_units_and_reuse(self):
        other = review_plan.draft(self.store, {"question": "Another research question?"})
        download = Mock(side_effect=[{}, study()])
        with self.assertRaises(ValueError):
            trial_results.import_for_review(self.store, self.plan["id"], NCT, download)
        imported = trial_results.import_for_review(self.store, self.plan["id"], NCT.lower(), download)
        self.assertEqual(imported["arms"], ["Placebo", "Drug"])
        row = imported["rows"][0]
        self.assertEqual([v["value"] for v in row["values"]], ["10", "-28"])
        self.assertEqual([v["participants"] for v in row["values"]], ["9", "10"])
        self.assertEqual(row["values"][1]["lowerLimit"], "-677")
        self.assertEqual(pubmed_review.view(self.store, self.plan["id"])["trial_results"], [imported])
        self.assertNotIn("trial_results", pubmed_review.view(self.store, other["id"]))
        self.assertEqual(trial_results.import_for_review(self.store, self.plan["id"], NCT, download), imported)
        self.assertEqual(download.call_count, 2)

    def test_bad_ids_and_mismatched_records_are_refused(self):
        with self.assertRaisesRegex(ValueError, "ClinicalTrials.gov ID"):
            trial_results.import_for_review(self.store, self.plan["id"], "12345", Mock())
        with self.assertRaisesRegex(ValueError, "different study"):
            trial_results.import_for_review(self.store, self.plan["id"], NCT, Mock(return_value=study("NCT07654321")))

    def test_trial_search_keeps_only_valid_registry_ids(self):
        found = trial_results.find_trials(self.store, self.plan["id"], search=lambda terms: {"studies": [
            {"protocolSection": {"identificationModule": {"nctId": NCT, "briefTitle": "A trial"}}},
            {"protocolSection": {"identificationModule": {"nctId": "bogus", "briefTitle": "x"}}}]})
        self.assertEqual([trial["id"] for trial in found["trials"]], [NCT])


class ScreeningTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(self.directory.name)
        self.plan = review_plan.draft(self.store, {"question": "Does drug X protect the heart from chemotherapy?"})
        records = [
            {"pmid": "1", "title": "Drug X in mice given doxorubicin", "abstract": ["Mice treated..."], "types": ["Journal Article"], "digest": "a"},
            {"pmid": "2", "title": "A review of cardioprotection", "abstract": ["We review..."], "types": ["Review"], "digest": "b"},
            {"pmid": "3", "title": "Drug X case report", "abstract": [], "types": ["Case Reports"], "digest": "c"},
        ]
        for record in records:
            record.update(journal="J", date="2025", author="Smith")
        write_json(self.store.root / "review-plans" / self.plan["id"] / "pubmed.json",
                   {"searched_at": "2026-11-23", "query": self.plan["terms"], "translation": "", "records": records})

    def tearDown(self):
        self.directory.cleanup()

    def test_ai_screening_is_labelled_cannot_include_without_abstract_and_cites_only_included(self):
        def model(method, url, body, timeout):
            prompt = body["messages"][0]["content"]
            if "Write up to 4 short findings" in prompt:
                reply = {"points": [{"title": "Protective in mice", "text": "One mouse study.", "pmids": ["1", "2", "999"]}],
                         "gaps": ["No human trial."]}
            elif "review of cardioprotection" in prompt:
                reply = {"status": "excluded", "reason": "Review.", "design": "review or meta-analysis", "population": "unclear"}
            else:
                reply = {"status": "included", "reason": "Relevant.", "design": "animal study", "population": "animal"}
            return {"message": {"content": json.dumps(reply)}}

        screening.run(self.store, self.plan["id"], send=model)
        view = pubmed_review.view(self.store, self.plan["id"])
        status = {row["pmid"]: row["status"] for row in view["rows"]}
        self.assertEqual(status, {"1": "included", "2": "excluded", "3": "uncertain"})
        self.assertEqual(view["summary"][0]["pmids"], ["1"])
        self.assertEqual(view["gaps"], ["No human trial."])
        self.assertTrue(all("local AI" in by for by in view["screened_by"]))
        self.assertIn("check before citing", view["summary_by"])
        self.assertEqual(next(row for row in view["rows"] if row["pmid"] == "1")["population"], "animal")

    def test_hand_written_screening_is_reported_as_unverified(self):
        folder = self.store.root / "review-plans" / self.plan["id"]
        write_json(folder / "screening.json", {"query": self.plan["terms"], "summary": [{"title": "t", "text": "x", "pmids": ["1"]}],
                                               "decisions": {key: {"status": "excluded", "reason": "r", "digest": digest}
                                                             for key, digest in (("1", "a"), ("2", "b"), ("3", "c"))}})
        view = pubmed_review.view(self.store, self.plan["id"])
        self.assertIn("unverified", view["screened_by"][0])
        self.assertIn("unverified", view["summary_by"])


if __name__ == "__main__":
    unittest.main()
