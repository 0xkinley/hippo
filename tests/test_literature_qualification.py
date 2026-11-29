import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from evolab import lifecycle
from scripts import eval_literature_qualification as qualification


def records(*pmids):
    entries = []
    for pmid in pmids:
        entries.append(
            f"<PubmedArticle><MedlineCitation><PMID>{pmid}</PMID><Article>"
            f"<ArticleTitle>Example {pmid}</ArticleTitle></Article></MedlineCitation></PubmedArticle>"
        )
    return ("<PubmedArticleSet>" + "".join(entries) + "</PubmedArticleSet>").encode()


class QualificationTests(unittest.TestCase):
    config = {"initial_per_query": 100, "initial_max_queries": 4, "supplemental_per_query": 20,
              "supplemental_max_queries": 2, "presented_cap": 100, "hydrated_first_page": 10}

    def test_hydration_follows_ranking_and_allows_records_without_an_abstract(self):
        requests = []

        def get(endpoint, **params):
            requests.append((endpoint, params))
            if endpoint == "efetch.fcgi":
                return records("11", "22")
            return json.dumps({"esearchresult": {"count": "2", "idlist": ["22", "11"]}})

        row = qualification.run_arm("best_match", {"exact_query": "(example)"}, "", {}, self.config,
                                    get=get, pace=lambda delay: None)
        self.assertEqual(row["ranked_ids"], ["22", "11"])
        self.assertEqual([p["pmid"] for p in row["first_page"]], row["ranked_ids"])
        self.assertEqual(row["first_page"][0]["abstract"], [])
        self.assertEqual(row["page_status"], "ready")
        self.assertEqual(requests[1], ("efetch.fcgi", {"id": "22,11", "retmode": "xml"}))
        self.assertGreaterEqual(row["end_to_end_seconds"], row["ranked_seconds"])

    def test_incomplete_hydration_does_not_drop_candidate_ids(self):
        def get(endpoint, **params):
            if endpoint == "efetch.fcgi":
                return records("11")
            return json.dumps({"esearchresult": {"count": "2", "idlist": ["22", "11"]}})

        row = qualification.run_arm("best_match", {"exact_query": "example"}, "", {}, self.config,
                                    get=get, pace=lambda delay: None)
        self.assertEqual(row["ranked_ids"], ["22", "11"])
        self.assertEqual(row["page_status"], "failed")
        self.assertEqual(row["first_page"], [])

    def test_raw_question_branch_passes_no_curator_fields(self):
        fields = {**dict.fromkeys(lifecycle.FIELDS, ""), "population": "adults"}
        with patch.object(qualification.literature_search_plan, "plan",
                          return_value=[{"name": "core", "query": "contrast"}]) as planner:
            row = qualification.run_arm(
                "adaptive_question_only", {}, "Does contrast help?", fields, self.config,
                get=lambda *a, **kw: '{"esearchresult":{"count":"0","idlist":[]}}', pace=lambda delay: None,
            )
            self.assertTrue(planner.called)
            self.assertTrue(all(call.args == ({}, "Does contrast help?") for call in planner.call_args_list))
        self.assertEqual(row["hydration_calls"], 0)
        self.assertEqual(row["outcome"], "zero")

    def test_fixture_loader_refuses_reference_labels_at_retrieval_time(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "mixed.json"
            path.write_text(json.dumps([{"id": "topic", "question": "Question", "references": [{"pmid": "11"}]}]))
            with self.assertRaisesRegex(ValueError, "no labels"):
                qualification.load_inputs([path], None)


if __name__ == "__main__":
    unittest.main()
