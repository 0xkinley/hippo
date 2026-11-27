import ast
import io
import json
import os
import re
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch

from evolab import ai_gateway, data_policy, datasources, hosting, lifecycle, project_agent, run_kit, server
from evolab.storage import Store, write_json


class PageAssets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


class DashboardProtectionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(folder.name)
        with patch.object(server, "ThreadingHTTPServer") as http, patch("builtins.print"):
            server.serve(self.store, 8765)
        self.handler = http.call_args.args[1]

    def request(self, path, payload=None, method=None, extra_headers=""):
        method = method or ("GET" if payload is None else "POST")
        body = json.dumps(payload).encode() if payload is not None else b""
        head = (f"{method} {path} HTTP/1.0\r\nHost: localhost:8765\r\nOrigin: http://localhost:8765\r\n"
                f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n{extra_headers}\r\n")
        source, result = io.BytesIO(head.encode() + body), io.BytesIO()

        class Connection:
            def makefile(self, *args):
                return source

            def sendall(self, chunk):
                result.write(chunk)

        with patch("sys.stderr", new_callable=io.StringIO) as logs:
            self.handler(Connection(), ("127.0.0.1", 12345), None)
        head, body = result.getvalue().split(b"\r\n\r\n", 1)
        lines = head.decode().split("\r\n")
        return int(lines[0].split()[1]), dict(line.split(": ", 1) for line in lines[1:]), body, logs.getvalue()

    def test_html_api_and_errors_apply_headers(self):
        expected = {
            "default-src": "'self'", "script-src": "'self' 'wasm-unsafe-eval'", "worker-src": "'self' blob:",
            "connect-src": "'self'", "img-src": "'self' data: blob:", "style-src": "'self' 'unsafe-inline'",
            "font-src": "'self'", "object-src": "'none'", "base-uri": "'none'", "frame-ancestors": "'none'",
            "form-action": "'self'",
        }
        for route, status in [("/", 200), ("/api/privacy", 200), ("/api/missing", 404)]:
            with self.subTest(route=route):
                code, headers, _, _ = self.request(route)
                self.assertEqual(code, status)
                policy = dict(directive.strip().split(" ", 1) for directive in headers["Content-Security-Policy"].split(";"))
                self.assertEqual(policy, expected)
                self.assertEqual(headers["Referrer-Policy"], "no-referrer")
                self.assertEqual(headers["Permissions-Policy"], "camera=(), microphone=(), geolocation=()")
                self.assertEqual(headers["Cross-Origin-Opener-Policy"], "same-origin")
                self.assertEqual(headers["Cache-Control"], "no-store")

    def test_policy_and_terms_explain_every_active_data_class_and_provider(self):
        with patch.dict(os.environ, {"EVOLAB_AI_PROVIDER": "azure_openai", "AZURE_OPENAI_DEPLOYMENT": "gpt-test"}, clear=True):
            self.assertFalse(ai_gateway.status()["available"])
            status, _, privacy, _ = self.request("/privacy")
            self.assertEqual(status, 200)
            self.assertIn(b"TODO(owner/lawyer)", privacy)
            self.assertEqual(privacy.count(b"Azure OpenAI"), 1)
            self.assertNotIn(b"gpt-test", privacy)
            self.assertIn(b"local development workspace", privacy)
            self.assertIn(b"14 days", privacy)
            self.assertIn(b"/#data-flow", privacy)
            status, _, body, _ = self.request("/api/data-policy")
            self.assertEqual(status, 200)
            self.assertNotRegex(body.lower(), rb"azure|openai|gpt-")
        rows = {row["id"]: row for row in json.loads(body)["classes"]}
        self.assertEqual(rows.keys(), data_policy.CLASSES.keys())
        for key, rule in data_policy.CLASSES.items():
            self.assertEqual(rows[key]["description"], rule.description)
            self.assertIn(rows[key]["name"].encode(), privacy)
            self.assertEqual(rows[key]["to_ai"], data_policy.may_send_to_ai(key))
            self.assertEqual(rows[key]["server_origin"], rule.storage == "environment only")
        self.assertEqual(rows["patient_rows"]["browser"], "Stays in this tab")
        self.assertEqual(rows["secret"]["ai"], "Never included in AI prompts")
        self.assertIn("environment only", rows["secret"]["server"])
        self.assertIn("feature you request", rows["user_text"]["ai"])
        status, _, terms, _ = self.request("/terms")
        self.assertEqual(status, 200)
        for term in (b"TODO(owner/lawyer)", b"medical advice", b"ethics", b"uptime"):
            self.assertIn(term, terms)
        dashboard = self.request("/")[2]
        for link in (b'href="/privacy"', b'href="/terms"', b'href="#data-flow"'):
            self.assertIn(link, dashboard)

    def test_allocation_key_and_unblinding_worksheet_require_an_audited_confirmed_download(self):
        project = lifecycle.create(self.store, "Private test question")
        run_id = "a" * 16
        folder = lifecycle.project_dir(self.store, project["id"]) / "run-kit" / run_id
        files = sorted(run_kit.UNBLINDING_FILES | {"blinded-allocation.csv"})
        write_json(folder / "state.json", {"steps": [{"status": "done", "outputs": {"files": [{"filename": f} for f in files]}}]})
        (folder / "files").mkdir()
        for name in files:
            body = b"CANARY-private-blinding-key" if name in run_kit.UNBLINDING_FILES else b"blinded"
            (folder / "files" / name).write_bytes(body)
        path = f"/api/research-projects/{project['id']}/run-kit/download/{run_id}/"
        for filename in run_kit.UNBLINDING_FILES:
            for payload in (None, {"confirm": False}, {"confirm": 1}, {"confirm": True, "extra": 1}):
                status, _, data, _ = self.request(path + filename, payload=payload)
                self.assertEqual(status, 400)
                self.assertNotIn(b"CANARY", data)
        self.assertEqual(project_agent.notebook(self.store, project), [])
        for filename in sorted(run_kit.UNBLINDING_FILES) * 2:
            status, headers, data, logs = self.request(path + filename, {"confirm": True})
            self.assertEqual(status, 200)
            self.assertIn(filename, headers["Content-Disposition"])
            self.assertEqual(data, b"CANARY-private-blinding-key")
            self.assertNotIn("CANARY", logs)
        self.assertEqual(self.request(path + "blinded-allocation.csv")[2], b"blinded")
        entries = project_agent.notebook(self.store, project)
        self.assertEqual(len(entries), 4)
        self.assertTrue(all("investigator-only allocation key" in e["action"] for e in entries))
        self.assertNotIn("CANARY", str(entries))

    def test_clinical_runtime_has_versioned_cache_and_private_state_uses_no_store(self):
        base = "/" + server.PYODIDE_BASE
        for path, mime in [("/manifest.json", "application/json"), ("/pyodide.asm.wasm", "application/wasm"),
                           ("/clinical-stdlib.zip.gz", "application/zip")]:
            status, headers, _, _ = self.request(base + path)
            self.assertEqual(status, 200)
            self.assertEqual(headers["Content-Type"], mime)
            self.assertIn("immutable", headers["Cache-Control"])
            if path.endswith(".gz"):
                self.assertEqual(headers["Content-Encoding"], "gzip")
        for path in ("/clinical-worker.js", "/py/manifest.json", "/py/evolab_clinical.zip", base + "/../private"):
            _, headers, _, _ = self.request(path)
            self.assertEqual(headers["Cache-Control"], "no-store")

    def test_api_errors_and_access_logs_omit_private_values(self):
        secret = "CANARY-private-file-name"
        for exception, code in [(RuntimeError, 500), (ValueError, 400), (TypeError, 400)]:
            with self.subTest(exception=exception), patch.object(lifecycle, "create", side_effect=exception("/private/tmp/" + secret)):
                status, _, raw, logs = self.request("/api/research-projects?token=" + secret, {"question": secret})
                self.assertEqual(status, code)
                self.assertNotIn(secret, raw.decode() + logs)
                self.assertNotIn("/private/", raw.decode() + logs)
                self.assertNotIn("Traceback", raw.decode() + logs)
                self.assertLess(len(json.loads(raw)["error"]), 100)
        status, _, raw, logs = self.request("/api/" + secret, method="OTHER")
        self.assertEqual(status, 501)
        self.assertNotIn(secret, raw.decode() + logs)

    def test_http_action_binds_the_ai_feature_and_checks_legacy_uploads(self):
        parent = lifecycle.create(self.store, "How do mice respond to light?")["id"]
        other = lifecycle.create(self.store, "What is the comparison group?")["id"]
        marker = "CANARY-unrelated-animal"
        ai_gateway.save_canaries(self.store.root, other, [marker])
        calls = []

        def provider(method, url, payload, timeout):
            calls.append(payload)
            return {"status": "completed", "model": "test-model", "output": [{"type": "message", "content": [
                {"type": "output_text", "text": "{}"}]}]}

        def try_feature(purpose, question):
            try:
                ai_gateway.complete(purpose, [{"class": "user_text", "text": question}],
                                    schema={"type": "object", "properties": {}}, send=provider)
            except ai_gateway.GatewayRefused as exc:
                return {"blocked": exc.rule}
            return {"sent": True}

        with patch.dict(os.environ, EVOLAB_AI_PROVIDER="openai"), patch.object(
                datasources, "suggest", side_effect=lambda question, use_ai: try_feature("Find public datasets", question)):
            for question, expected in (("A public research question", {"sent": True}),
                                       (marker, {"blocked": "project_canary"})):
                status, _, body, _ = self.request("/api/research/suggest", {"question": question},
                                                   extra_headers=f"X-EvoLab-Project: {parent}\r\n")
                self.assertEqual((status, json.loads(body)), (200, expected))
            with patch.object(datasources, "suggest", side_effect=lambda *_: try_feature(
                    "Edit manuscript paragraph", "Private draft for an unrelated action")):
                self.assertEqual(json.loads(self.request("/api/research/suggest", {"question": "Public search"})[2]),
                                 {"blocked": "scope"})
            with patch.object(hosting.WorkspaceRequest, "feedback", side_effect=lambda _: try_feature(
                    "Find public datasets", "Private feedback")):
                self.assertEqual(json.loads(self.request("/api/feedback", {"comment": "Private feedback"})[2]),
                                 {"blocked": "scope"})
        self.assertEqual(len(calls), 1)
        audit = ai_gateway.project_log(self.store.root, parent)
        self.assertEqual(audit[0], {"rule": "project_canary", "classes": ["user_text"]})
        self.assertEqual(audit[1]["purpose"], "Find public datasets")
        self.assertEqual(ai_gateway.project_log(self.store.root, other), [])

    def test_ui_loads_only_its_own_assets_and_has_no_inline_script(self):
        parser = PageAssets()
        parser.feed((server.UI / "index.html").read_text())
        for tag, attrs in parser.tags:
            self.assertFalse([name for name in attrs if name.startswith("on")], tag)
            if tag == "script" or tag == "link" and attrs.get("rel") == "stylesheet":
                target = attrs.get("src" if tag == "script" else "href")
                self.assertIn(target, server.STATIC)
            if tag in {"img", "source", "iframe", "embed", "object", "audio", "video", "link"}:
                for key in {"src", "href", "data", "poster", "srcset"} & attrs.keys():
                    self.assertNotRegex(attrs[key], r"(?:https?:)?//")
        external = r"(?:https?:)?//"
        for asset in server.UI.rglob("*"):
            # Upstream distribution files are byte-verified separately and exercised under CSP in Chrome.
            if "vendor" in asset.relative_to(server.UI).parts or asset.suffix not in {".js", ".css", ".html"}:
                continue
            with self.subTest(asset=asset.name):
                source = asset.read_text()
                for pattern in [
                    rf"<(?:script|link|iframe|img|embed|source)[^>]*?(?:src|href)\s*=\s*['\"]{external}",
                    rf"(?:url\(\s*|@import\s+|\bimport\(\s*|\bfrom\s+|\.src\s*=\s*|\bfetch\(\s*)['\"]?{external}",
                    rf"{external}[^'\"<>\s]*?\.(?:js|css|woff2?)(?:[?#'\"\s]|$)",
                    r"<script(?:\s[^>]*)?>\s*[^<\s]", r"<[a-z][^>]*?\son\w+\s*=",
                ]:
                    self.assertNotRegex(source, re.compile(pattern, re.I))

    def test_no_server_logging_call_receives_request_bodies(self):
        for path in Path(server.__file__).parent.rglob("*.py"):
            tree = ast.parse(path.read_text())
            for call in (node for node in ast.walk(tree) if isinstance(node, ast.Call)):
                func = call.func
                logger = (isinstance(func, ast.Name) and func.id == "print" or
                          isinstance(func, ast.Attribute) and func.attr in
                          {"debug", "info", "warning", "error", "critical", "exception", "log_message", "log_error"})
                if logger:
                    for arg in call.args:
                        names = {n.id for n in ast.walk(arg) if isinstance(n, ast.Name)}
                        attrs = {n.attr for n in ast.walk(arg) if isinstance(n, ast.Attribute)}
                        self.assertFalse({"body", "request_body", "rfile", "read_payload", "payload"} & (names | attrs),
                                         f"{path.name}:{call.lineno}")


if __name__ == "__main__":
    unittest.main()
