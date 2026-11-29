import json
import unittest

from scripts.eval_literature_retrieval import evaluate, metrics, summarize


class LiteratureRetrievalEvaluationTests(unittest.TestCase):
    case = {"exact_query": "(exercise) AND (asthma)", "references": [
        {"pmid": "11", "relevance": 3}, {"pmid": "12", "relevance": 3}, {"pmid": "13", "relevance": 2},
    ]}

    def test_scores_known_references_and_does_not_call_unjudged_results_irrelevant(self):
        scores = metrics(self.case, ["13", "99", "11"])
        self.assertEqual(scores["recall"], .5)
        self.assertEqual(scores["reciprocal_rank"], 1 / 3)
        self.assertEqual(scores["graded_judgment_fraction_at_10"], 2 / 3)
        self.assertEqual(scores["reference_ranks"], {"11": 3, "12": None})
        self.assertNotIn("pooled_ndcg_at_10", scores)

    def test_records_actual_provider_ranks_and_same_query_for_sort_comparison(self):
        def get(endpoint, **params):
            self.assertEqual(endpoint, "esearch.fcgi")
            self.assertEqual(params["term"], self.case["exact_query"])
            self.assertEqual(params["retmax"], 9999)
            self.assertEqual(params["sort"], "relevance")
            return json.dumps({"esearchresult": {"count": "2", "idlist": ["13", "11"], "querytranslation": "translated"}})

        row = evaluate(self.case, {}, get, best_match=True)
        self.assertEqual(row["status"], "complete")
        self.assertEqual(row["usable_ids"], ["13", "11"])
        self.assertEqual(row["translation"], "translated")
        self.assertEqual(row["api_calls"], 1)

    def test_distinguishes_zero_and_truncation_and_transport_failure(self):
        def response(count, ids):
            return lambda *a, **k: json.dumps({"esearchresult": {"count": count, "idlist": ids}})

        zero = evaluate(self.case, {}, response("0", []))
        truncated = evaluate(self.case, {}, response("10000", ["11"]))
        failed = evaluate(self.case, {}, response("2", ["11"]))
        self.assertEqual((zero["status"], truncated["status"], failed["status"]), ("zero", "truncated", "failed"))
        self.assertEqual(truncated["usable_ids"], [])
        self.assertEqual(truncated["metrics"]["reference_returned_but_unusable"], ["11"])
        self.assertEqual(truncated["metrics"]["recall_at"]["10"], 0.0)

    def test_aggregates_originals_and_reports_paraphrases_separately(self):
        row = evaluate(self.case, {}, lambda *a, **k: '{"esearchresult":{"count":"1","idlist":["11"]}}')
        rows = [{**row, "form": form, "domain": "clinical", "id": "topic"} for form in ("original", "paraphrase")]
        totals = summarize(rows)
        self.assertEqual(totals["overall"]["questions"], 1)
        self.assertEqual(totals["by_domain"]["clinical"]["macro_recall"], .5)
        self.assertEqual(totals["paraphrases"][0]["recall_at_10"], .5)


if __name__ == "__main__":
    unittest.main()
