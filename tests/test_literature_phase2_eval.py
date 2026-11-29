import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import urlencode

from evolab import ai_gateway, egress
from scripts import eval_literature_phase2 as phase2


class PhaseTwoEvaluatorTests(unittest.TestCase):
    topic = {"id": "topic", "domain": "surgery", "split": "development",
             "question": "What improves recovery?", "fields": {"exposure": "exercise"},
             "references": [{"pmid": "42", "relevance": 3}]}

    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.path = Path(self.root.name)
        self.pubmed = {"candidate": phase2.score(self.topic, ["81", "99"], seconds=1, api_calls=1),
                       "candidate_queries": [{"ids": ["81", "99"], "name": "core", "status": "complete"}]}

    def test_federation_uses_same_pubmed_ranks_and_recovers_reference_from_europe(self):
        europe = {"ids": ["42", "81"], "api_calls": 2, "status": "complete"}
        with patch("evolab.literature_europe_pmc.search", return_value=europe) as search:
            row = phase2.run_europe(self.topic, "original", self.topic["fields"], self.topic["question"],
                                    self.pubmed, self.path)
        self.assertEqual(search.call_count, 1)
        self.assertEqual(row["pubmed"]["usable_ids"], ["81", "99"])
        self.assertEqual(row["federated"]["usable_ids"], ["81", "42", "99"])
        self.assertEqual(row["federated"]["metrics"]["recall_at"]["10"], 1)
        self.assertEqual(phase2.report([row], ["pubmed", "europe", "federated"])["weak_categories"]
                         ["federated"]["with_known_top_10"], 1)

    def test_exact_query_uses_no_europe_requests_and_retains_its_pubmed_rank(self):
        case = {**self.topic, "exact_query": "exercise NOT aerobics"}
        with patch("evolab.literature_europe_pmc.search") as search:
            row = phase2.run_europe(case, "original", case["fields"], case["question"], self.pubmed, self.path)
        self.assertEqual(row["europe"]["status"], "skipped")
        self.assertEqual(row["federated"]["usable_ids"], row["pubmed"]["usable_ids"])
        search.assert_not_called()

    def test_europe_query_keeps_technical_phrase_and_allows_terms_across_text(self):
        plan = phase2.europe_plan({"population": "adult frogs", "exposure": "exercise in low light"}, "", None)
        self.assertEqual(len(plan), 1)
        self.assertIn('"adult frogs"', plan[0]["query"])
        self.assertIn('("exercise in low light" OR ("exercise" AND "low" AND "light"))', plan[0]["query"])

    def test_fixture_transport_only_sends_the_approved_query_and_cursor(self):
        base = "https://www.ebi.ac.uk/europepmc/webservices/rest/search?"
        params = {"query": "exercise", "pageSize": "10", "cursorMark": "*", "format": "json", "resultType": "lite"}
        payload = json.dumps({"hitCount": 0}).encode()
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value.read.return_value = payload
        with patch.object(phase2, "build_opener", return_value=opener), patch.object(phase2, "sleep"):
            read = phase2.europe_reader("exercise")
            for invalid in (
                base.replace("www.ebi.ac.uk", "example.org") + urlencode(params),
                base + urlencode({**params, "query": "new term"}),
                base + urlencode({**params, "cursorMark": "https://example.org"}),
                base + urlencode({**params, "pageSize": "100"}),
                base + urlencode(params) + "&query=exercise",
            ):
                with self.assertRaises(egress.EgressBlocked):
                    read(invalid)
            opener.open.assert_not_called()
            with ai_gateway.scope(self.path):
                self.assertEqual(read(base + urlencode(params)), payload)
            args, _ = opener.open.call_args
            self.assertEqual(args[0].get_method(), "GET")
            self.assertIsNone(args[0].data)

    def test_retry_reuses_successful_requests_and_keeps_old_cost(self):
        query = phase2.europe_plan(self.topic["fields"], self.topic["question"], None)[0]["query"]
        received = {"name": "core", "query": query, "ids": ["42"], "status": "complete", "api_calls": 1,
                    "retryable": False, "error": None, "pages": [{"cursor": "*"}]}
        earlier = {"europe_queries": [received], "europe": {"seconds": 3, "api_calls": 1}}
        with patch("evolab.literature_europe_pmc.search") as search:
            row = phase2.run_europe(self.topic, "original", self.topic["fields"], self.topic["question"],
                                    self.pubmed, self.path, previous=earlier)
        search.assert_not_called()
        self.assertEqual((row["europe_retry_calls"], row["europe"]["api_calls"], row["europe"]["seconds"]), (0, 1, 3))

        earlier["europe_queries"][0] = {**received, "retryable": True, "error": "timeout"}
        with patch("evolab.literature_europe_pmc.search", return_value=dict(received)) as search:
            row = phase2.run_europe(self.topic, "original", self.topic["fields"], self.topic["question"],
                                    self.pubmed, self.path, previous=earlier)
        search.assert_called_once()
        self.assertEqual((row["europe_retry_calls"], row["europe"]["api_calls"]), (1, 2))
        self.assertEqual(row["europe_queries"][0]["retry"]["previous_error"], "timeout")

    def test_pubmed_control_replans_without_europe_and_replays_only_identical_queries(self):
        shared = {"name": "compact", "query": "exercise", "ids": ["42"], "status": "complete"}
        new = {"name": "alternate", "query": "recovery", "ids": ["90"], "status": "complete"}
        paired = {"adaptive_queries": [shared], "europe_queries": [{"ids": ["64"]}]}
        decision = {"variants": [{k: v for k, v in item.items() if k in {"name", "query"}} for item in (shared, new)]}
        with (patch("evolab.literature_adaptive.adapt", return_value=decision) as adapt,
              patch("evolab.literature_discovery.discover", return_value={"variants": [new], "api_calls": 1}) as fetch):
            row = phase2.run_pubmed_adaptive(self.topic, "original", self.topic["fields"], self.topic["question"],
                                             self.pubmed, paired, self.path)
        self.assertEqual(adapt.call_args.kwargs["receipts"], self.pubmed["candidate_queries"])
        self.assertEqual(fetch.call_args.args[0], [decision["variants"][1]])
        self.assertTrue(row["pubmed_adaptive_queries"][0]["reused"])
        self.assertEqual(row["pubmed_adaptive"]["api_calls"], 1)
        self.assertNotIn("64", row["pubmed_adaptive"]["usable_ids"])


if __name__ == "__main__":
    unittest.main()
