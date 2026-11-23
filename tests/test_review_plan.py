import tempfile
import unittest

from evolab import review_plan
from evolab.storage import Store


class ReviewPlanTests(unittest.TestCase):
    def test_review_from_question_alone_can_be_reopened_and_terms_edited(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            payload = {"question": "What is the evidence of vitamin B12 in septic shock?"}
            plan = review_plan.draft(store, payload)
            self.assertEqual(plan["terms"], "vitamin B12 AND septic shock")
            self.assertEqual(review_plan.load(store, plan["id"]), plan)
            self.assertEqual(store.list(), [])
            edited = review_plan.draft(store, {**payload, "terms": "(B12 OR cobalamin) AND septic shock"})
            self.assertNotEqual(edited["id"], plan["id"])
            self.assertEqual(review_plan.load(store, plan["id"]), plan)
            with self.assertRaises(ValueError):
                review_plan.load(store, "..")
