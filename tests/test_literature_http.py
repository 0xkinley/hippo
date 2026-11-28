import io
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from evolab import egress, literature_http


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class LiteratureHttpTests(unittest.TestCase):
    def test_a_dropped_connection_is_retried(self):
        calls = [URLError("reset"), _Response(b"ok")]
        with patch.object(egress, "open", side_effect=calls) as opened, patch.object(literature_http, "sleep") as wait:
            self.assertEqual(literature_http.read("https://www.ebi.ac.uk/europepmc/webservices/rest/search?query=x"), b"ok")
        self.assertEqual(opened.call_count, 2)
        wait.assert_called_once_with(literature_http.RETRY_DELAYS[0])

    def test_persistent_failure_reports_after_the_retries(self):
        with patch.object(egress, "open", side_effect=URLError("down")) as opened, patch.object(literature_http, "sleep"):
            with self.assertRaisesRegex(ValueError, "Could not reach the literature service"):
                literature_http.read("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?term=x")
        self.assertEqual(opened.call_count, len(literature_http.RETRY_DELAYS) + 1)

    def test_client_errors_and_blocked_requests_are_not_retried(self):
        error = HTTPError("https://example.org", 400, "Bad Request", {}, None)
        with patch.object(egress, "open", side_effect=error) as opened, patch.object(literature_http, "sleep") as wait:
            with self.assertRaises(ValueError):
                literature_http.read("https://www.ebi.ac.uk/europepmc/webservices/rest/search?query=x")
        self.assertEqual(opened.call_count, 1)
        wait.assert_not_called()
        with patch.object(egress, "open", side_effect=egress.EgressBlocked("no")) as opened:
            with self.assertRaises(egress.EgressBlocked):
                literature_http.read("https://example.org/")
        self.assertEqual(opened.call_count, 1)


if __name__ == "__main__":
    unittest.main()
