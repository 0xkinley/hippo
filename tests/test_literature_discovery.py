from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from evolab import ai_gateway, egress, literature_discovery as discovery


def response(ids, total=None, **details):
    return json.dumps({"esearchresult": {"count": str(len(ids) if total is None else total),
                                        "idlist": ids, **details}})


def strategy(query, **details):
    return {"name": query, "query": query, **details}


class LiteratureDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.sleep = Mock()

    def discover(self, planned, get, base_ids=(), **options):
        return discovery.discover(planned, base_ids, get, sleeper=self.sleep, **options)

    def test_fuses_distinct_ranked_lists_and_keeps_receipts_and_base_candidates(self):
        plan = [strategy("focused", rationale="Use both concept groups"), strategy("focused"),
                strategy("synonym"), strategy("spelling")]
        get = Mock(side_effect=[response(["93", "40", "14"], 56, querytranslation="mapped focus"),
                                response(["17", "40", "29"]), response(["93", "40", "14"], 56)])
        report = self.discover(plan, get, ["101", "93", "7"], limit=3)
        self.assertEqual(report["ids"], ["40", "93", "17", "14", "29", "101", "7"])
        self.assertEqual(discovery.interleave_ranked(report["variants"], base_ids=["101", "93", "7"]),
                         ["93", "17", "40", "14", "29", "101", "7"])
        self.assertEqual([call.kwargs["term"] for call in get.call_args_list], ["focused", "synonym", "spelling"])
        self.assertEqual(report["api_calls"], 3)
        self.assertEqual(self.sleep.call_count, 3)
        for call in get.call_args_list:
            self.assertEqual(call.args, ("esearch.fcgi",))
            self.assertEqual({k: v for k, v in call.kwargs.items() if k != "term"},
                             {"retmax": 3, "sort": "relevance", "retmode": "json"})
        first, _, last = report["variants"]
        self.assertEqual((first["query"], first["translation"], first["total"], first["returned"],
                          first["capped"], first["rationale"], first["provider"]),
                         ("focused", "mapped focus", 56, 3, True, "Use both concept groups", "PubMed"))
        self.assertEqual(last["ids"], ["93", "40", "14"])
        self.assertEqual((report["status"], report["outcome"]), ("partial", "candidates"))
        self.assertTrue(report["capped"])
        self.assertFalse(report["retryable"])

    def test_distinguishes_zero_failed_and_partially_available_searches(self):
        plan = [strategy("condition"), strategy("context")]
        success = self.discover(plan, Mock(side_effect=[response([]), response([])]))
        self.assertEqual((success["status"], success["outcome"]), ("complete", "zero"))
        for bad in (b"<eSearchResult><ERROR>busy</ERROR></eSearchResult>",
                    response(["01"]), response(["9", "9"]), response([], 1),
                    response(["9"], count=True), response([], errorlist={"fieldsnotfound": ["bad"]})):
            with self.subTest(bad=bad):
                get = Mock(side_effect=[bad, OSError("service unavailable")])
                failed = self.discover(plan, get)
                self.assertEqual((failed["status"], failed["outcome"]), ("failed", "undetermined"))
                self.assertTrue(all(receipt["total"] is None for receipt in failed["variants"]))
                self.assertTrue(failed["retryable"])
        partial = self.discover(plan, Mock(side_effect=[response([]), OSError()]), ["20", "2"])
        self.assertEqual((partial["status"], partial["outcome"], partial["ids"]),
                         ("partial", "candidates", ["20", "2"]))
        self.assertTrue(partial["retryable"])

    def test_resume_reuses_successes_until_new_plan_budget_or_corrupt_checkpoint(self):
        plan = [strategy("one"), strategy("two"), strategy("three")]
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp) / "strategy.json"
            interruption = Mock(side_effect=[response(["40"]), KeyboardInterrupt()])
            with self.assertRaises(KeyboardInterrupt):
                self.discover(plan, interruption, checkpoint=state)
            second = Mock(side_effect=[ValueError("private string"), response(["3", "5"])])
            partial = self.discover(plan, second, checkpoint=state)
            self.assertEqual([call.kwargs["term"] for call in second.call_args_list], ["two", "three"])
            self.assertNotIn("private string", str(partial))
            third = Mock(return_value=response(["55"]))
            complete = self.discover(plan, third, checkpoint=state)
            self.assertEqual([call.kwargs["term"] for call in third.call_args_list], ["two"])
            self.assertEqual([r["ids"] for r in complete["variants"]], [["40"], ["55"], ["3", "5"]])
            self.assertEqual(complete["status"], "complete")
            self.assertEqual(complete["api_calls"], 1)
            fresh = Mock(return_value=response([]))
            self.discover(plan, fresh, checkpoint=state, limit=20)
            self.assertEqual(fresh.call_count, 3)
            corrupt = json.loads(state.read_text())
            corrupt["successful"]["two"]["ids"].append("414")
            state.write_text(json.dumps(corrupt))
            rebuilt = self.discover(plan, fresh, checkpoint=state, limit=20)
            self.assertEqual(rebuilt["ids"], [])
            self.assertEqual(fresh.call_count, 6)
            new = self.discover([strategy("four")], Mock(return_value=response(["99"])),
                                checkpoint=state, limit=20)
            self.assertEqual(new["ids"], ["99"])

    def test_unmapped_phrase_preserves_hits_and_exposes_incomplete_coverage(self):
        plan = [strategy('condition OR "synonym"')]
        result = response(["81"], errorlist={"phrasesnotfound": ["synonym"], "fieldsnotfound": []})
        report = self.discover(plan, Mock(return_value=result))
        self.assertEqual(report["ids"], ["81"])
        self.assertEqual(report["variants"][0]["warnings"], {"unmapped_phrases": ["synonym"]})
        self.assertEqual(report["status"], "complete")
        self.assertFalse(report["retryable"])
        missing = response([], warninglist={"quotedphrasesnotfound": ["synonym"]})
        empty = self.discover(plan, Mock(return_value=missing))
        self.assertEqual((empty["status"], empty["outcome"]), ("complete", "zero"))
        self.assertEqual(empty["variants"][0]["warnings"], {"quotedphrasesnotfound": ["synonym"]})
        ordinary = response([], warninglist={"outputmessages": ["No items found."]})
        empty = self.discover(plan, Mock(return_value=ordinary))
        self.assertEqual((empty["status"], empty["outcome"]), ("complete", "zero"))

    def test_blocked_egress_aborts_additional_attempts(self):
        get = Mock(side_effect=egress.EgressBlocked("denied"))
        with self.assertRaises(egress.EgressBlocked):
            self.discover([strategy("one"), strategy("two")], get)
        get.assert_called_once()

    def test_default_transport_gates_requests_and_preserves_exact_terms(self):
        query = '  "spinal cord"[Title]  AND asthma\n'
        with tempfile.TemporaryDirectory() as workspace, patch.object(egress, "build_opener") as opener:
            with self.assertLogs("evolab.egress", level="WARNING"), self.assertRaises(egress.EgressBlocked):
                discovery.discover([strategy(query)], sleeper=self.sleep)
            opener.assert_not_called()
            opener.return_value.open.return_value = BytesIO(response(["31"]).encode())
            with ai_gateway.scope(workspace, "123456abcdef", "researcher"):
                report = discovery.discover([strategy(query)], sleeper=self.sleep)
            request = opener.return_value.open.call_args.args[0]
            parts = urlsplit(request.full_url)
            self.assertEqual(parts.hostname, "eutils.ncbi.nlm.nih.gov")
            self.assertEqual(parse_qs(parts.query)["term"], [query])
            self.assertEqual(report["variants"][0]["query"], query)

    def test_rejects_invalid_budgets_before_provider_access(self):
        get = Mock()
        with self.assertRaisesRegex(ValueError, "four"):
            self.discover([strategy(str(i)) for i in range(5)], get)
        for limit in (0, 101, True, 10.0):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                self.discover([strategy("one")], get, limit=limit)
        get.assert_not_called()

    def test_empty_plan_preserves_original_results_and_does_not_claim_zero(self):
        get = Mock()
        report = self.discover([], get, ["99", "17", "99"])
        self.assertEqual(report["ids"], ["99", "17"])
        get.assert_not_called()
        self.assertEqual(self.discover([], get)["outcome"], "undetermined")


if __name__ == "__main__":
    unittest.main()
