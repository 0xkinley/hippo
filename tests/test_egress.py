import io
import os
import re
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlencode
from email.message import Message
from urllib.request import HTTPSHandler, Request, build_opener
from urllib.response import addinfourl
from unittest.mock import patch

from evolab import (ai_gateway, datasources, egress, geo_search, hosting, literature_http,
                    orthology, publish, pubmed_review, tabular, trial_results)
from evolab.storage import Store, read_json, write_json


class EgressTests(unittest.TestCase):
    def setUp(self):
        # Fail before either DNS or connection. The only successful responses in
        # this suite are recordings returned by the explicitly substituted opener.
        self.socket = self.enterContext(patch("socket.socket", side_effect=AssertionError("Unexpected socket")))
        self.dns = self.enterContext(patch("socket.getaddrinfo", side_effect=AssertionError("Unexpected DNS")))
        self.requests = []

    def record(self, request, *, timeout):
        self.requests.append(request)
        return io.BytesIO(b'{}')

    def test_host_scheme_public_query_and_method_are_checked_before_io(self):
        bad = [
            ("http://www.openml.org/api/v1/json/data/7", "openml"),
            ("https://openml.org/api/v1/json/data/7", "openml"),
            ("https://www.openml.org.evil.invalid/api/v1/json/data/7", "openml"),
            ("https://www.openml.org@evil.invalid/api/v1/json/data/7", "openml"),
            ("https://api.openml.org:1234/api/v1/json/data/7", "openml"),
            ("https://api.openml.org/api/v1/json/data/7?private=secret", "openml"),
            ("https://api.openml.org/api/v1/json/data/private", "openml"),
            (Request("https://api.openml.org/data/get_csv/7/", method="GET", data=b"private"), "openml"),
            (Request("https://www.openml.org/data/get_csv/7/", method="POST"), "openml"),
            (Request("https://www.openml.org/data/get_csv/7/", headers={"Cookie": "private"}), "openml"),
            (Request("https://pubmed.ncbi.nlm.nih.gov/1234/", data=b"private"), "literature"),
            ("https://pubmed.ncbi.nlm.nih.gov/1234/?notes=private", "literature"),
            ("https://www.informatics.jax.org/downloads/reports/HOM_ProteinCoding.rpt?token=private", "literature"),
            ("https://clinicaltrials.gov/api/v2/studies/NCT12345678", "publication"),
            ("https://clinicaltrials.gov/api/v2/studies?query.term=unscoped", "literature"),
            ("https://example.invalid/secret-path?secret-query", "literature"),
        ]
        with self.assertLogs("evolab.egress", level="WARNING") as entries:
            for target, purpose in bad:
                with self.subTest(target=target), self.assertRaises(egress.EgressBlocked):
                    egress.open(target, purpose=purpose)
        logged = "\n".join(entries.output)
        self.assertIn("host=example.invalid caller=literature", logged)
        for private in ("secret-path", "secret-query", "private"):
            self.assertNotIn(private, logged)
        self.socket.assert_not_called()
        self.dns.assert_not_called()

    def test_redirect_checked_before_next_socket_and_credentialled_calls_never_follow(self):
        origin = "https://www.openml.org/api/v1/json/data/7"
        req = Request(origin)
        redirect = egress._Redirect("openml")
        other_openml = "https://api.openml.org/api/v1/json/data/7"
        self.assertEqual(redirect.redirect_request(req, None, 302, "", {}, other_openml).full_url, other_openml)
        with self.assertLogs("evolab.egress", level="WARNING"):
            for target in ("https://outside.invalid/", "http://api.openml.org/data/download/7",
                           "https://api.openml.org/data/download/7?user=leak"):
                with self.subTest(target=target), self.assertRaises(egress.EgressBlocked):
                    redirect.redirect_request(req, None, 302, "", {}, target)
            for purpose in ("publication", "certificates", "openai", "azure_openai"):
                with self.subTest(purpose=purpose), self.assertRaises(egress.EgressBlocked):
                    egress._Redirect(purpose).redirect_request(
                        Request("https://api.openai.com/v1/responses", headers={"Authorization": "test"}),
                        None, 302, "", {}, "https://zenodo.org/api/deposit/depositions")
        self.socket.assert_not_called()

    def test_opener_rejects_disallowed_location_before_following_any_redirect(self):
        requests = []
        origin = "https://www.openml.org/data/get_csv/1/"

        class RedirectingService(HTTPSHandler):
            def https_open(self, request):
                requests.append(request.full_url)
                headers = Message()
                headers["Location"] = location
                response = addinfourl(io.BytesIO(), headers, request.full_url, code=302)
                response.msg = "Found"
                return response

        def transport(*handlers):
            return build_opener(*handlers, RedirectingService())

        with patch.object(egress, "build_opener", side_effect=transport), self.assertLogs("evolab.egress") as logs:
            for location in ("https://blocked.invalid/private-query", "file:///private-query"):
                with self.subTest(location=location), self.assertRaises(egress.EgressBlocked):
                    egress.open(origin, purpose="openml")
        self.assertEqual(requests, [origin, origin])
        self.assertNotIn("private-query", str(logs.output))
        self.socket.assert_not_called()

    def test_openml_and_literature_clients_and_certs_use_the_same_control(self):
        workspace = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(ai_gateway.scope(workspace, "123456abcdef", "researcher"))
        with patch.object(egress, "build_opener") as opener:
            opener.return_value.open.side_effect = self.record
            datasources._get("https://www.openml.org/api/v1/json/data/37")
            datasources._get("https://api.openml.org/data/get_csv/37/")
            pubmed_review._get("esearch.fcgi", term="cardiac monitoring", retmode="json", retmax=9999)
            pubmed_review._get("efetch.fcgi", id="12345678,21345678", retmode="xml")
            geo_search._get("esearch.fcgi", term="(cardiac) AND gse[Entry Type]", retmax=20, sort="relevance")
            geo_search._get("esummary.fcgi", id="12345678")
            trial_results._search("cardiac")
            trial_results._download("NCT12345678")
            literature_http.read(orthology.SOURCE)
            issuer = "https://example.cloudflareaccess.com"
            hosting._download_keys(issuer + "/cdn-cgi/access/certs", issuer=issuer)
        self.assertEqual(len(self.requests), 10)
        self.assertTrue(all(req.get_method() == "GET" and req.data is None for req in self.requests))
        self.socket.assert_not_called()

    def test_decoded_search_terms_checked_for_identifiers_and_project_canaries(self):
        project_id = "abcdef654321"
        with tempfile.TemporaryDirectory() as workspace, ai_gateway.scope(workspace, project_id):
            ai_gateway.save_canaries(workspace, project_id, ["animal-sentinel-xy"])
            with self.assertLogs("evolab.egress", level="WARNING") as records:
                for value in ("recovered animal-sentinel-xy", "id 7654321", "private@example.org"):
                    for url, name in (("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi", "term"),
                                      ("https://clinicaltrials.gov/api/v2/studies", "query.term")):
                        with self.subTest(value=value, url=url), self.assertRaises(egress.EgressBlocked):
                            egress.open(url + "?" + urlencode({name: value}), purpose="literature")
            self.assertNotIn("sentinel", str(records.output))
        self.socket.assert_not_called()

    def test_private_prediction_csvs_protect_searches_and_identifier_prompts_across_projects(self):
        store = Store(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(ai_gateway.scope(store.root, "123456abcdef", "researcher"))
        self.enterContext(patch.dict(os.environ, {"EVOLAB_AI_PROVIDER": "openai"}))
        raw = b"animal_id,measurement,label\npilot-animal-A,61.23457,violet marker\npilot-animal-B,2.0,violet marker"
        dataset = tabular.upload(store, "practice.csv", raw)["dataset"]
        # Old CSV uploads have only the original data and metadata. First use indexes them.
        index_dir = tabular.data_dir(store) / ".ai-canaries"
        self.assertFalse(index_dir.is_dir())
        prefix = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?"
        with patch.object(egress, "build_opener") as opener:
            opener.return_value.open.side_effect = self.record
            with self.assertLogs("evolab.egress", level="WARNING"):
                for term in ("pilot-animal-B", "6.123457e1", "Violet MARKER"):
                    with self.subTest(term=term), self.assertRaises(egress.EgressBlocked):
                        egress.open(prefix + urlencode({"term": term}))
            self.assertEqual(self.requests, [])
            egress.open(prefix + urlencode({"term": "Public mouse literature"})).close()
        self.assertEqual(len(self.requests), 1)
        with self.assertRaises(ai_gateway.GatewayRefused) as error:
            ai_gateway.complete("Review prediction study", [{"class": "user_text", "text": "Explain pilot-animal-B"}],
                                schema={"type": "string"}, send=self.fail)
        self.assertEqual(error.exception.rule, "project_canary")
        index, = index_dir.glob("*.json")
        for literal in ["pilot-animal", "61.23457", "violet marker"]:
            self.assertNotIn(literal, index.read_text())
        # A malformed binding cannot turn an older private table into a public table.
        meta_path = tabular.data_dir(store) / (dataset + ".json")
        meta = read_json(meta_path)
        write_json(meta_path, {**meta, "source": {"provider": "OpenML", "sha256": "0" * 64}})
        with self.assertRaises(ai_gateway.GatewayRefused):
            ai_gateway.check_search_term("violet marker")
        self.socket.assert_not_called()

    def test_verified_openml_public_csv_does_not_block_related_search_terms(self):
        store = Store(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(ai_gateway.scope(store.root, "123456abcdef", "researcher"))
        response = b'{"data_set_description":{"status":"active","licence":"CC0","file_id":"31","name":"Public"}}'
        with patch.object(datasources, "_get") as get:
            get.side_effect = [response, b"common_term,score\ncardiac,61.23457\ncardiac,55"]
            datasources.fetch(store, 7, get=get)
        ai_gateway.check_search_term("cardiac 61.23457")
        self.assertFalse((tabular.data_dir(store) / ".ai-canaries").exists())
        self.socket.assert_not_called()

    def test_publication_requires_confirmation_and_binds_the_credential_to_one_origin(self):
        sandbox = "https://sandbox.zenodo.org"
        url = sandbox + "/api/deposit/depositions"
        with self.assertLogs("evolab.egress", level="WARNING"):
            with self.assertRaises(egress.EgressBlocked):
                publish.zenodo_request("POST", url, "fixture", b"{}")
            with egress.confirmed_publication(sandbox):
                with self.assertRaises(egress.EgressBlocked):
                    publish.zenodo_request("PUT", "https://zenodo.org/api/files/b/manuscript.zip", "fixture", b"data")
                with self.assertRaises(egress.EgressBlocked):
                    publish.zenodo_request("POST", url + "/1/actions/publish", "fixture")
                with patch.object(egress, "build_opener") as opener:
                    opener.return_value.open.side_effect = self.record
                    publish.zenodo_request("POST", url, "fixture", b"{}")
                    publish.zenodo_request("PUT", sandbox + "/api/files/b/manuscript.zip", "fixture", b"data")
        self.assertEqual(len(self.requests), 2)
        self.socket.assert_not_called()

    def test_configured_provider_and_certificate_origin_paths_are_exact(self):
        issuer = "https://my-pilot.cloudflareaccess.com"
        azure = "https://pilot.openai.azure.com"
        prefix = "/cdn-cgi/access/certs"
        with self.assertLogs("evolab.egress", level="WARNING"):
            for url in ("https://other.cloudflareaccess.com" + prefix, issuer + prefix + "?user=x", issuer + "/secret"):
                with self.assertRaises(egress.EgressBlocked):
                    egress.open(url, purpose="certificates", cert_issuer=issuer)
            for url in ("https://other.openai.azure.com/openai/v1/responses", azure + "/secrets"):
                with self.assertRaises(egress.EgressBlocked):
                    egress.open(Request(url, data=b"{}"), purpose="azure_openai", azure_endpoint=azure)
            with patch.dict(os.environ, {"EVOLAB_DEV": "0"}), self.assertRaises(egress.EgressBlocked):
                egress.open(Request("http://127.0.0.1:11434/api/chat", data=b"{}"), purpose="dev_ollama")
            with patch.dict(os.environ, {"EVOLAB_DEV": "1", "EVOLAB_TRUST_CF_ACCESS": "1"}), self.assertRaises(egress.EgressBlocked):
                egress.open(Request("http://127.0.0.1:11434/api/chat", data=b"{}"), purpose="dev_ollama")
        with patch.object(egress, "build_opener") as opener:
            opener.return_value.open.side_effect = self.record
            with egress.open(Request(azure + "/openai/v1/responses", data=b"{}"), purpose="azure_openai", azure_endpoint=azure):
                pass
            with patch.dict(os.environ, {"EVOLAB_DEV": "1", "EVOLAB_TRUST_CF_ACCESS": "0"}):
                with egress.open(Request("http://127.0.0.1:11434/api/generate", data=b"{}"), purpose="dev_ollama"):
                    pass
        self.assertEqual(len(self.requests), 2)
        self.socket.assert_not_called()

    def test_no_direct_network_transports_in_other_production_modules(self):
        package = Path(egress.__file__).parent
        forbidden = re.compile(r"\b(urlopen|urlretrieve|build_opener|create_connection|get_chat_model|HTTPConnection|HTTPSConnection)\b"
                               r"|^\s*(?:import|from)\s+(?:httpx|requests|urllib3|aiohttp|openai|socket)\b", re.M)
        offenders = []
        for path in sorted(package.rglob("*.py")):
            if path.name == "egress.py":
                continue
            matches = forbidden.findall(path.read_text())
            if matches:
                offenders.append((path.name, matches))
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
