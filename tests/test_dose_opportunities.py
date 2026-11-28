import unittest

from evolab import evidence
from test_evidence import example


class DoseOpportunityTests(unittest.TestCase):
    def test_alternative_doses_remain_in_the_evidence_but_do_not_form_a_new_combination(self):
        for low, high in (
            ("D-allulose 0.3 g/kg orally for 12 weeks", "D-allulose 0.6 g/kg orally for 12 weeks"),
            ("0.3 g/kg of D-allulose", "D-allulose (600 mg/kg)"),
            ("low-dose D-allulose", "high dose of D-allulose"),
        ):
            with self.subTest(low=low, high=high):
                arms = [low, high, "vitamin B6", "vitamin B12"]
                papers = [example(str(i), intervention=arm, species="rat", comparator="high-fat diet",
                                  time_point="12 weeks") for i, arm in enumerate(arms, start=1)]
                report = evidence.gap_map(papers)
                rows = report["matrix"]["rows"]
                self.assertEqual({r["intervention"] for r in rows if not r.get("derived")}, set(arms))
                combined = {frozenset(gap["basis_pmids"]) for gap in report["untested"] if gap.get("derived")}
                self.assertEqual(combined, {frozenset(pair) for pair in (
                    ("1", "3"), ("1", "4"), ("2", "3"), ("2", "4"), ("3", "4"))})
