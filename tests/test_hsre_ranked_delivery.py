from unittest import TestCase

from evolab import hsre_ranked_delivery


class RankedDeliveryTests(TestCase):
    def test_evidence_order_uses_numeric_tie_break_without_moving_unassessed_paper(self):
        labels = {"11": {"label": "direct", "score": 81}, "33": {"label": "direct", "score": 94},
                  "44": {"label": "related", "score": 99}}
        self.assertEqual(hsre_ranked_delivery.reorder_assessed(["11", "22", "33", "44", "55"], labels),
                         ["33", "22", "11", "44", "55"])

    @staticmethod
    def discover(question, *, on_first_page):
        initial = {"id": "11", "title": "Early candidate"}
        on_first_page({"first_page": [initial]})
        return {"ranked_ids": ["11", "22"], "first_page": [initial]}

    def test_ranked_page_is_a_separate_update_and_retains_the_pool(self):
        events = []
        result = hsre_ranked_delivery.search(
            "Does timing change recovery?", discover=self.discover,
            hydrate=lambda _: {"22": {"title": "Newly ranked candidate"}},
            rerank=lambda *args: ["22", "11"], publish=events.append,
        )
        self.assertEqual([event["kind"] for event in events], ["first_page", "ranked_page_ready"])
        self.assertEqual(events[0]["papers"][0]["id"], "11")
        self.assertFalse(events[1]["replace_visible_page"])
        self.assertEqual(result["ranked_ids"], ["22", "11"])
        self.assertEqual(result["ranking_status"], "ready")

    def test_invalid_ranking_returns_the_existing_candidates_and_page(self):
        result = hsre_ranked_delivery.search(
            "Does timing change recovery?", discover=self.discover,
            hydrate=lambda _: {}, rerank=lambda *args: ["33"],
        )
        self.assertEqual(result["ranking_status"], "fallback")
        self.assertEqual(result["ranked_ids"], ["11", "22"])
        self.assertEqual([paper["id"] for paper in result["ranked_page"]["papers"]], ["11"])
