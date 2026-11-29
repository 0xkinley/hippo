import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from evolab import ai_gateway, data_policy, egress, literature_europe_pmc


def rows(first, end):
    return [{"source": "MED", "id": str(pmid), "title": f"Article {pmid}"} for pmid in range(first, end)]


def reply(total, records=(), cursor=None):
    return json.dumps({"hitCount": total, "resultList": {"result": records}, "nextCursorMark": cursor,
                       "request": {"queryString": "recorded provider query"}}).encode()


class EuropePMCSearchTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.scope = ai_gateway.scope(self.root)
        self.scope.__enter__()
        self.addCleanup(self.scope.__exit__, None, None, None)

    def test_existing_gated_reader_needs_no_new_parameters(self):
        with patch("evolab.literature_europe_pmc.literature_http.read", return_value=reply(42, rows(1, 11))) as read:
            result = literature_europe_pmc.search('(neural tissue) AND imaging', limit=10)
        url, = read.call_args.args
        self.assertTrue(url.startswith(literature_europe_pmc.SEARCH_URL + "?"))
        self.assertEqual(parse_qs(urlsplit(url).query), {
            "query": ['(neural tissue) AND imaging'], "format": ["json"], "resultType": ["lite"], "pageSize": ["10"],
        })
        self.assertEqual((result["status"], result["capped"], result["api_calls"]), ("partial", True, 1))
        with self.assertRaises(ValueError):
            literature_europe_pmc.search("test", limit=20)
        with self.assertRaises(ValueError):
            literature_europe_pmc.search("test", synonyms=True)

    def test_pages_preserve_original_ranks_and_only_feed_valid_provider_cursors(self):
        transport = Mock(side_effect=[
            reply(25, rows(1, 11), "AoII+/="), reply(25, rows(11, 21), "Bs8_="), reply(25, rows(21, 26)),
        ])
        result = literature_europe_pmc.search("tissue imaging", limit=24, synonyms=True, read=transport)
        params = [parse_qs(urlsplit(call.args[0]).query) for call in transport.call_args_list]
        self.assertEqual([values["cursorMark"][0] for values in params], ["*", "AoII+/=", "Bs8_="])
        self.assertTrue(all(values["synonym"] == ["true"] and values["pageSize"] == ["10"] for values in params))
        self.assertEqual(result["ids"], [str(i) for i in range(1, 25)])
        self.assertEqual([candidate["rank"] for candidate in result["candidates"]], list(range(1, 25)))
        self.assertEqual((result["returned"], result["provider_returned"], result["api_calls"]), (24, 25, 3))
        self.assertEqual(result["pages"][0]["provider_query"], "recorded provider query")
        self.assertEqual(result["pages"][-1]["candidates"][-1]["rank"], 25)

    def test_deduplicates_linked_identifiers_and_keeps_preprint_distinct(self):
        transport = Mock(return_value=reply(4, [
            {"source": "MED", "id": "42", "pmcid": "PMC1234", "doi": "10.1234/RECORD"},
            {"source": "PMC", "id": "PMC1234", "pmid": "42"},
            {"source": "PPR", "id": "PPR123", "pmid": "42", "doi": "10.1234/DRAFT"},
            {"source": "PMC", "id": "PMC1235"},
        ]))
        result = literature_europe_pmc.search("tissue imaging", read=transport)
        self.assertEqual(result["ids"], ["42", "PPR:PPR123", "PMC1235"])
        self.assertEqual([candidate["rank"] for candidate in result["candidates"]], [1, 2, 3, 4])
        self.assertEqual(result["candidates"][0]["doi"], "10.1234/record")
        self.assertTrue(result["candidates"][2]["preprint"])

    def test_checkpoints_save_completed_pages_and_retry_only_the_failed_page(self):
        checkpoint = self.root / "checkpoint.json"
        first = Mock(side_effect=[reply(12, rows(1, 11), "page2"), OSError("private exception data")])
        partial = literature_europe_pmc.search("tissue imaging", limit=20, read=first, checkpoint=checkpoint)
        self.assertEqual((partial["status"], partial["retryable"], partial["api_calls"]), ("partial", True, 2))
        self.assertNotIn("private exception data", str(partial))
        next_page = Mock(return_value=reply(12, rows(11, 13)))
        result = literature_europe_pmc.search("tissue imaging", limit=20, read=next_page, checkpoint=checkpoint)
        self.assertEqual(parse_qs(urlsplit(next_page.call_args.args[0]).query)["cursorMark"], ["page2"])
        self.assertEqual((result["status"], result["returned"], result["api_calls"]), ("complete", 12, 1))

    def test_stops_incomplete_paging_if_cursor_repeats_or_is_invalid(self):
        for cursor, pages in (("page2", 2), ("https://outside.invalid/?private", 1)):
            with self.subTest(cursor=cursor):
                read = Mock(side_effect=[reply(50, rows(1, 11), cursor), reply(50, rows(11, 21), cursor)])
                result = literature_europe_pmc.search("tissue imaging", limit=30, read=read)
                self.assertEqual(result["status"], "partial")
                self.assertEqual(result["api_calls"], pages)
                self.assertFalse(result["capped"])
                self.assertTrue(result["warnings"])

    def test_empty_is_distinct_from_bad_response_or_privacy_denial(self):
        zero = literature_europe_pmc.search("unmatched", read=Mock(return_value=reply(0)))
        self.assertEqual((zero["status"], zero["outcome"]), ("complete", "zero"))
        bad = literature_europe_pmc.search("unmatched", read=Mock(return_value=b"{bad json"))
        self.assertEqual((bad["status"], bad["outcome"], bad["retryable"]), ("failed", "undetermined", True))
        blocked = Mock(side_effect=egress.EgressBlocked("denied"))
        with self.assertRaises(egress.EgressBlocked):
            literature_europe_pmc.search("unmatched", read=blocked)
        with ai_gateway.scope(self.root, literature_search=False):
            transport = Mock()
            with self.assertRaises(data_policy.PolicyViolation):
                literature_europe_pmc.search("unmatched", read=transport)
            transport.assert_not_called()


if __name__ == "__main__":
    unittest.main()
