import tempfile
import unittest
from unittest.mock import patch

from statsmodels.stats.proportion import power_proportions_2indep

from evolab import clinical_power, lifecycle, openai_review
from evolab.storage import Store, write_json


PASSAGE = "After follow-up, 12 of 60 evaluable patients had the prespecified event."
OTHER_PASSAGE = "For the comparison group, 18/60 (30%) had the outcome."
PAPER = {"pmid": "123", "title": "A human retrospective study", "digest": "current", "passages": [PASSAGE, OTHER_PASSAGE]}
ASSUMED = {"kind": "assumption", "reason": "Prespecified in the protocol"}
PRECISION = {"method": "one_proportion", "alpha": .05, "margin": .05, "rate_a": .5, "source_a": ASSUMED}
TWO_GROUPS = {"method": "two_proportions", "alpha": .05, "power": .8,
              "rate_a": .2, "rate_b": .3, "source_a": ASSUMED, "source_b": ASSUMED}


class ClinicalPowerTests(unittest.TestCase):
    def test_one_proportion_uses_two_sided_precision_and_retains_assumption(self):
        result = clinical_power.estimate(PRECISION, [])
        self.assertEqual(result["n_total"], 385)
        self.assertIsNone(result["n_per_group"])
        self.assertEqual(result["confidence_level"], .95)
        self.assertEqual(result["rates"], {"a": .5})
        self.assertEqual(result["refs"], {"a": ASSUMED})
        self.assertEqual(result["inputs"], PRECISION)

    def test_two_proportions_returns_smallest_balanced_sample(self):
        result = clinical_power.estimate(TWO_GROUPS, [])
        self.assertEqual((result["n_total"], result["n_per_group"]), (588, 294))
        self.assertGreaterEqual(result["achieved_power"], .8)
        self.assertLess(power_proportions_2indep(-.1, .3, 293, return_results=False), .8)
        exchanged = clinical_power.estimate({**TWO_GROUPS, "rate_a": .3, "rate_b": .2}, [])
        self.assertEqual(exchanged["n_total"], 588)

    def test_known_rate_is_derived_from_the_cited_counts_and_bound_to_the_source(self):
        know = {"kind": "know", "pmid": "123", "passage": PASSAGE, "events": 12, "total": 60,
                "applicability": "Same primary outcome, comparison group and follow-up window."}
        result = clinical_power.estimate({**PRECISION, "rate_a": .87, "source_a": know}, [PAPER])
        self.assertEqual(result["rates"], {"a": .2})
        ref = result["refs"]["a"]
        self.assertEqual((ref["pmid"], ref["digest"], ref["passage"]), ("123", "current", PASSAGE))
        self.assertEqual(ref["applicability"], know["applicability"])
        self.assertEqual(clinical_power.estimate(result["inputs"], [PAPER]), result)
        self.assertTrue(any("cited group" in warning for warning in result["warnings"]))
        for overrides in ({"digest": "superseded"}, {"pmid": "999"}, {"passage": "12 of 60 different patients"},
                          {"events": 13}, {"total": 12}, {"events": True}, {"total": 60.0}, {"applicability": ""}):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                clinical_power.estimate({**PRECISION, "source_a": {**know, **overrides}}, [PAPER])

    def test_sources_are_current_human_public_passages_with_plausible_counts(self):
        good = {"pmid": "123", "title": PAPER["title"], "digest": "current", "abstract": PASSAGE + " " + OTHER_PASSAGE,
                "by": openai_review.by("test"), "status": "extracted", "producer": "EvoLab extraction", "species": "human",
                "key_numbers": [PASSAGE, "30 of 80 patients (37.5%)"],
                "findings": [{"species": "human", "quote": OTHER_PASSAGE, "endpoint": "Outcome"}]}
        rows = [good, {**good, "pmid": "124", "species": "rat"}, {**good, "pmid": "125", "digest": "obsolete"},
                {**good, "pmid": "126", "by": "unverified"}, {**good, "pmid": "127", "publication_types": ["Retracted Publication"]},
                {**good, "pmid": "128"}]
        with tempfile.TemporaryDirectory() as root:
            store = Store(root)
            project = lifecycle.create(store, "Synthetic record question", "clinical_retrospective")
            write_json(lifecycle.evidence_dir(store, project) / "evidence.json", {"rows": rows})
            included = [{"pmid": paper["pmid"], "digest": "current"} for paper in rows[:-1]]
            with patch.object(clinical_power.know_job, "included_sources", return_value=included):
                self.assertEqual(clinical_power.sources(store, project), [PAPER])

    def test_rate_context_rejects_dates_and_inconsistent_percentages(self):
        for text in ("Admitted on 5/12/2021.", "5 of 50 mg of the compound.", "5 of 50 patients (20%).",
                     "5.5 of 60 patients.", "12/60 (40%) experienced the outcome."):
            with self.subTest(text=text):
                self.assertFalse(clinical_power._count_pairs(text))
        self.assertEqual(clinical_power._count_pairs("The outcome occurred in 1 out of 1,200 participants."), {(1, 1200)})
        self.assertEqual(clinical_power._count_pairs(OTHER_PASSAGE), {(18, 60)})

    def test_invalid_inputs_and_rare_outcome_warning(self):
        cases = ({"rate_a": 0}, {"rate_a": True}, {"alpha": float("nan")}, {"margin": 0}, {"source_a": None},
                 {"source_a": {"kind": "assumption", "reason": " "}})
        for overrides in cases:
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                clinical_power.estimate({**PRECISION, **overrides}, [])
        for overrides in ({"rate_b": .2}, {"power": .01}, {"source_b": None}, {"rate_b": .2 + 1e-15}):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                clinical_power.estimate({**TWO_GROUPS, **overrides}, [])
        tiny = clinical_power.estimate({**PRECISION, "rate_a": .001}, [])
        self.assertFalse(tiny["reliable_normal_approximation"])
        self.assertTrue(any("Fewer than 10" in warning for warning in tiny["warnings"]))
