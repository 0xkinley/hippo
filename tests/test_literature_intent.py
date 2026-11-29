import unittest

from evolab.literature_intent import interpret


class LiteratureIntentTests(unittest.TestCase):
    def test_surgical_population_endpoints_and_distinct_approaches(self):
        intent = interpret(
            "In women with stress urinary incontinence, does retropubic sling placement "
            "compared with transobturator sling placement reduce repeat surgery within 5 years?"
        )
        self.assertEqual(intent["fields"], {
            "population": "women with stress urinary incontinence",
            "exposure": "retropubic sling placement",
            "comparison": "transobturator sling placement",
            "outcomes": "repeat surgery",
            "time_frame": "within 5 years",
        })
        self.assertEqual(intent["topic_anchors"], {"population": ["stress urinary incontinence"]})
        self.assertEqual(intent["uncertainties"], [])

    def test_elliptical_procedure_approaches_share_the_stated_head(self):
        question = (
            "How does laparoscopic versus open colectomy compare for surgical site infection "
            "among adults with diverticular disease?"
        )
        parsed = interpret(question)["fields"]
        self.assertEqual(parsed["exposure"], "laparoscopic colectomy")
        self.assertEqual(parsed["comparison"], "open colectomy")
        self.assertEqual(parsed["outcomes"], "surgical site infection")

    def test_named_effect_and_trailing_clinical_population(self):
        parsed = interpret(
            "What is the effect of type II collagen supplementation on morning stiffness "
            "in older adults with hand osteoarthritis?"
        )["fields"]
        self.assertEqual(parsed, {
            "population": "older adults with hand osteoarthritis",
            "exposure": "type II collagen supplementation",
            "outcomes": "morning stiffness",
        })

    def test_early_and_delayed_approaches_preserve_exact_window(self):
        parsed = interpret(
            "For adults with traumatic peripheral nerve injury, early vs. delayed nerve repair "
            "for neuropathic pain at six months after surgery?"
        )["fields"]
        self.assertEqual(parsed, {
            "population": "adults with traumatic peripheral nerve injury",
            "exposure": "early nerve repair",
            "comparison": "delayed nerve repair",
            "outcomes": "neuropathic pain",
            "time_frame": "at six months after surgery",
        })

    def test_outcome_first_comparison_and_qualified_outcomes(self):
        parsed = interpret(
            "Is morning stiffness less common after aquatic therapy than after resistance training "
            "among people with knee osteoarthritis?"
        )["fields"]
        self.assertEqual(parsed, {
            "population": "people with knee osteoarthritis",
            "exposure": "aquatic therapy",
            "comparison": "resistance training",
            "outcomes": "morning stiffness",
        })

    def test_condition_and_frequency_first_questions(self):
        cases = [
            (
                "When someone has mild knee osteoarthritis, how often does morning stiffness persist "
                "after aquatic therapy versus resistance training?",
                {
                    "population": "someone has mild knee osteoarthritis",
                    "exposure": "aquatic therapy", "comparison": "resistance training",
                    "outcomes": "morning stiffness persist",
                },
            ),
            (
                "How do reoperation rates compare over the next few years between endoscopic repair "
                "and open repair in adults with an inguinal hernia?",
                {
                    "population": "adults with an inguinal hernia",
                    "exposure": "endoscopic repair", "comparison": "open repair",
                    "outcomes": "reoperation rates", "time_frame": "over the next few years",
                },
            ),
            (
                "Does intraoperative lidocaine yield better postoperative pain scores than saline?",
                {
                    "exposure": "intraoperative lidocaine", "comparison": "saline",
                    "outcomes": "better postoperative pain scores",
                },
            ),
        ]
        for question, fields in cases:
            with self.subTest(question=question):
                self.assertEqual(interpret(question)["fields"], fields)

    def test_preserves_alternatives_units_and_gene_notation(self):
        parsed = interpret(
            "Does 0.25 µM quercetin or kaempferol reduce CCL2 (MCP-1) in cultured murine macrophages?"
        )["fields"]
        self.assertEqual(parsed["exposure"], "0.25 µM quercetin or kaempferol")
        self.assertEqual(parsed["outcomes"], "CCL2 (MCP-1) in cultured murine macrophages")

    def test_preserves_position_and_age_parameters(self):
        parsed = interpret(
            "Does lateral versus anterior shoulder exposure affect 30-day wound outcomes "
            "in elderly patients aged 60 years or older?"
        )["fields"]
        self.assertEqual(parsed["population"], "elderly patients aged 60 years or older")
        self.assertEqual(parsed["exposure"], "lateral shoulder exposure")
        self.assertEqual(parsed["comparison"], "anterior shoulder exposure")
        self.assertEqual(parsed["outcomes"], "30-day wound outcomes")
        self.assertNotIn("time_frame", parsed)

    def test_structured_values_are_preserved_and_population_anchors_are_supplied(self):
        structured = {
            "population": "People undergoing autologous grafting for a soft tissue defect",
            "exposure": "Primary graft  OR  split-thickness graft",
            "outcomes": "",
            "time_frame": "Within 2 years ",
        }
        intent = interpret(
            "Does the graft reduce postoperative pain over 6 weeks?", structured,
        )
        self.assertEqual(intent["source"], "mixed")
        self.assertEqual(intent["fields"], {**structured, "outcomes": "postoperative pain"})
        self.assertEqual(structured["outcomes"], "")
        self.assertEqual(intent["topic_anchors"], {
            "population": ["autologous grafting", "soft tissue defect"],
        })

    def test_topical_search_and_question_uncertainty(self):
        self.assertEqual(
            interpret("What is known about nocturnal hypoxemia in children?")["fields"],
            {"population": "children", "exposure": "nocturnal hypoxemia"},
        )
        uncertain = interpret("Would the same procedure as above work for these patients?")
        self.assertTrue(uncertain["uncertainties"])
        self.assertNotIn("comparison", uncertain["fields"])

    def test_empty_question_does_not_invent_fields(self):
        self.assertEqual(interpret("??"), {
            "fields": {}, "source": "empty", "uncertainties": [], "topic_anchors": {},
        })


if __name__ == "__main__":
    unittest.main()
