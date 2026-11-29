import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from evolab import egress, literature_discovery
from scripts.eval_literature_phase1 import compare, evaluate


class PhaseOneEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.case = {
            "id": "synthetic", "domain": "clinical", "split": "development", "question": "Example question",
            "references": [{"pmid": "20", "relevance": 3}],
        }

    def test_scores_a_fresh_baseline_and_candidate_on_the_same_number_of_ranked_positions(self):
        batches = {"confirmed": [], "focused": ["30", "20"], "complement": ["20", "50"]}

        def get(endpoint, **params):
            self.assertEqual(endpoint, "esearch.fcgi")
            self.assertEqual((params["sort"], params["retmax"]), ("relevance", 100))
            ids = batches[params["term"]]
            return json.dumps({"esearchresult": {"count": str(len(ids)), "idlist": ids}})

        discover = literature_discovery.discover
        with (
            tempfile.TemporaryDirectory() as folder,
            patch("scripts.eval_literature_phase1.lifecycle.build_query", return_value="confirmed"),
            patch("scripts.eval_literature_phase1.literature_search_plan.plan", return_value=[
                {"name": "focused", "query": "focused"}, {"name": "complement", "query": "complement"},
            ]),
            patch("scripts.eval_literature_phase1.literature_discovery.discover",
                  side_effect=lambda variants, **kw: discover(variants, get=get, sleeper=lambda n: None, **kw)),
        ):
            row = evaluate(self.case, "original", {}, self.case["question"], Path(folder))
        self.assertEqual(row["baseline"]["status"], "zero")
        self.assertEqual(row["candidate"]["usable_ids"], ["20", "30", "50"])
        self.assertEqual(row["core_only"]["reference_ranks"]["20"], 2)
        self.assertEqual(compare([row])["baseline_empty_recovered_at_100"], 1)

    def test_advanced_query_reuses_its_exact_execution(self):
        exact = '(mapping[Title]) NOT "seismic"'
        calls = []

        def get(endpoint, **params):
            calls.append(params["term"])
            return '{"esearchresult":{"count":"0","idlist":[]}}'

        discover = literature_discovery.discover
        with (
            tempfile.TemporaryDirectory() as folder,
            patch("scripts.eval_literature_phase1.literature_discovery.discover",
                  side_effect=lambda variants, **kw: discover(variants, get=get, sleeper=lambda n: None, **kw)),
        ):
            row = evaluate({**self.case, "exact_query": exact}, "original", {}, self.case["question"], Path(folder))
        self.assertEqual(calls, [exact])
        self.assertEqual(row["candidate_queries"][0]["query"], exact)
        self.assertEqual(row["candidate"]["outcome"], "zero")

    def test_privacy_denial_is_not_scored_as_a_valid_empty_search(self):
        exact = "placeholder"
        with (
            tempfile.TemporaryDirectory() as folder,
            patch("scripts.eval_literature_phase1.literature_discovery.discover", side_effect=egress.EgressBlocked("denied")),
        ):
            row = evaluate({**self.case, "exact_query": exact}, "original", {}, self.case["question"], Path(folder))
        self.assertEqual(row["candidate"]["execution_status"], "denied")
        self.assertEqual(row["candidate"]["outcome"], "undetermined")


if __name__ == "__main__":
    unittest.main()
