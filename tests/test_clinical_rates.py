import tempfile
import unittest
from unittest.mock import patch

from evolab import clinical_design, clinical_power, clinical_rates, lifecycle
from evolab.storage import Store
from test_clinical_design import PROTOCOL


class ClinicalRateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(temp.name)
        project = lifecycle.create(self.store, "Is an admission marker associated with transfer?", "clinical_retrospective")
        self.identifier = project["id"]
        fields = dict.fromkeys(lifecycle.FIELDS, "")
        self.project = lifecycle.confirm(self.store, self.identifier, {
            "fields": {**fields, "population": "patients", "exposure": "marker", "outcomes": "transfer"}, "query": "marker transfer",
        })

    def lock(self, protocol=PROTOCOL, **options):
        current = lifecycle.load(self.store, self.identifier)
        design = clinical_design.state(self.store, current)
        keys = ("revision", "review_id", "question_fingerprint")
        clinical_design.save(self.store, self.identifier, {**{key: design[key] for key in keys},
                             "protocol": protocol, **options}, locking=True)
        return lifecycle.load(self.store, self.identifier)

    def test_matching_published_count_is_checked_and_versioned(self):
        locked = self.lock()
        paper = {"pmid": "12345678", "title": "Test citation", "digest": "a" * 64,
                 "passages": ["Transfer occurred in 0 of 32 patients.", "Transfer occurred in 11 of 64 patients.",
                              "Transfer occurred in 30% of 20 patients."]}
        with patch.object(clinical_power, "sources", return_value=[paper]):
            state = clinical_rates.state(self.store, locked)
            self.assertEqual([(r["events"], r["total"]) for r in state["rates"]], [(0, 32), (11, 64)])
            self.assertFalse(state["matches"])
            choice = state["rates"][1]
            payload = {"fingerprint": state["fingerprint"], "rate_id": choice["id"], "group": "exposed",
                       "population": "Eligible adult inpatients", "outcome": "Transfer", "window": "Seven days",
                       "caveats": "Referral centre", "checked": True}
            with self.assertRaisesRegex(ValueError, "confirm"):
                clinical_rates.save_match(self.store, self.identifier, {**payload, "checked": False})
            match = clinical_rates.save_match(self.store, self.identifier, payload)["matches"][0]
            self.assertEqual((match["events"], match["total"], match["window"], match["caveats"]), (11, 64, "Seven days", ["Referral centre"]))
            later = self.lock({**PROTOCOL, "outcome_window": "Within fourteen days"}, reason="Extend follow-up")
            self.assertFalse(clinical_rates.state(self.store, later)["matches"])
            with self.assertRaisesRegex(ValueError, "current locked"):
                clinical_rates.save_match(self.store, self.identifier, payload)

    def test_registry_requires_posted_participant_counts(self):
        value = {"participants": "64", "value": "12"}
        base = {"distinct_arms": True, "stat": "NUMBER", "spread": None, "unit": "Participants",
                "time": "Day 14", "title": "Transfer within 14 days", "category": "Transfer", "values": [value]}
        rows = [base, {**base, "stat": "MEAN"}, {**base, "distinct_arms": False},
                {**base, "values": [{**value, "value": "12.4"}]}, {**base, "unit": "Events"},
                {**base, "values": [{**value, "participants": None}]}]
        trial = {"id": "NCT00000001", "title": "Mock posted trial", "url": "https://clinicaltrials.gov/study/NCT00000001",
                 "arms": ["Exposed"], "rows": rows}
        with patch.object(clinical_rates.trial_results, "saved", return_value=[trial]):
            found = clinical_rates.catalog(self.store, self.project)
        self.assertEqual(len(found), 1)
        self.assertEqual((found[0]["events"], found[0]["total"], found[0]["window"]), (12, 64, "Day 14"))
