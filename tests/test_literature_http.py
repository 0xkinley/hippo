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

    def test_a_timed_out_request_is_retried_through_the_real_egress_check(self):
        # A first attempt mutates its Request (urllib adds a Host header). The retry
        # must still pass the egress header policy rather than be blocked.
        url = "https://www.ebi.ac.uk/europepmc/webservices/rest/search?query=x&pageSize=10&format=json&resultType=lite"
        attempts = []

        def opener(*handlers):
            class Opener:
                def open(self, request, timeout):
                    request.add_unredirected_header("Host", "www.ebi.ac.uk")
                    attempts.append(request)
                    if len(attempts) == 1:
                        raise TimeoutError("timed out")
                    return _Response(b"ok")
            return Opener()

        from evolab import ai_gateway
        with patch.object(egress, "build_opener", opener), patch.object(literature_http, "sleep"), \
                patch.object(ai_gateway, "check_search_term"):
            self.assertEqual(literature_http.read(url), b"ok")
        self.assertEqual(len(attempts), 2)
        self.assertIsNot(attempts[0], attempts[1])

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
