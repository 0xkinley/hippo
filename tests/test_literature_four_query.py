import json
import unittest
from unittest.mock import patch

from evolab import literature_four_query as candidate


def result(ids):
    return json.dumps({"esearchresult": {"count": len(ids), "idlist": ids}})


def records(ids):
    entries = [f"<PubmedArticle><MedlineCitation><PMID>{p}</PMID><Article>"
               f"<ArticleTitle>Example {p}</ArticleTitle></Article></MedlineCitation></PubmedArticle>" for p in ids]
    return "<PubmedArticleSet>" + "".join(entries) + "</PubmedArticleSet>"


def plan(*queries):
    return [{"name": query, "query": query} for query in queries]


def no_pause(seconds):
    pass


class FourQueryTests(unittest.TestCase):
    def test_four_queries_and_one_fetch_rerank_head_keep_all_candidates(self):
        calls = []
        ids = [str(number) for number in range(101, 151)]

        def get(endpoint, **params):
            calls.append((endpoint, params))
            if endpoint == "efetch.fcgi":
                return records(reversed(params["id"].split(",")))
            return result(ids)

        with (patch.object(candidate.literature_budget_plan, "initial", return_value=plan("a", "b")),
              patch.object(candidate.literature_budget_plan, "supplement", return_value={"variants": plan("c", "d")}),
              patch.object(candidate.literature_first_page, "rank", side_effect=lambda head, *_: list(reversed(head)))):
            row = candidate.search("question", get=get, pace=no_pause)
        window = candidate.literature_first_page.RERANK_LIMIT
        self.assertEqual([endpoint for endpoint, _ in calls], ["esearch.fcgi"] * 4 + ["efetch.fcgi"])
        self.assertEqual(calls[-1][1]["id"].split(","), ids[:window])
        self.assertEqual(row["pool_ids"], list(reversed(ids[:window])) + ids[window:])
        self.assertEqual(row["unreranked_ids"], ids)
        self.assertEqual([entry["pmid"] for entry in row["first_page"]], row["pool_ids"][:10])
        self.assertEqual(row["page_status"], "ready")
        self.assertEqual(row["search_calls"], 4)
        self.assertGreaterEqual(row["end_to_end_seconds"], row["discovery_seconds"])

    def test_exact_search_is_one_call_with_no_reranking(self):
        exact = '("renal failure"[tiab] NOT animals[mh])'
        requests = []

        def get(endpoint, **params):
            requests.append((endpoint, params))
            return result(["12", "11"]) if endpoint == "esearch.fcgi" else records(["11", "12"])

        row = candidate.search("unrelated", exact_query=exact, get=get, pace=no_pause)
        self.assertEqual(requests[0][1]["term"], exact)
        self.assertEqual(row["search_calls"], 1)
        self.assertEqual(row["ranked_ids"], ["12", "11"])
        self.assertIsNone(row["interpretation"])

    def test_failed_search_attempt_spends_a_slot_and_partial_fetch_keeps_ids(self):
        calls = []

        def get(endpoint, **params):
            calls.append((endpoint, params))
            if endpoint == "efetch.fcgi":
                return records(["22"])
            if params["term"] == "a":
                raise TimeoutError
            return result(["11", "22"])

        with (patch.object(candidate.literature_budget_plan, "initial", return_value=plan("a", "b")),
              patch.object(candidate.literature_budget_plan, "supplement", return_value={"variants": plan("c", "d")})):
            row = candidate.search("question", get=get, pace=no_pause)
        self.assertEqual(row["search_calls"], 4)
        self.assertEqual(len(calls), 5)
        self.assertEqual(row["discovery_errors"], 1)
        self.assertEqual(row["ranked_ids"], ["11", "22"])
        self.assertEqual(row["page_status"], "partial")

    def test_four_query_guard_runs_before_any_extra_requests(self):
        with (patch.object(candidate.literature_budget_plan, "initial", return_value=plan("a", "b")),
              patch.object(candidate.literature_budget_plan, "supplement", return_value={"variants": plan("c", "d", "e")}),
              self.assertRaisesRegex(ValueError, "four-query budget")):
            candidate.search("question", get=lambda *a, **kw: result([]), pace=no_pause)
