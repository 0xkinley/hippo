from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from evolab import __version__, lifecycle, server
from evolab.storage import Store
from scripts.check_http_errors import count_errors
from test_hosting import access_environment, AUDIENCE, HOST, TEAM, signing_keys


class HttpMonitoringTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(temp.name)
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.email = "clinical-canary@example.org"
        self.token = jwt.encode({"email": self.email, "iss": TEAM, "aud": [AUDIENCE], "type": "app",
                                 "exp": int(time.time()) + 600}, key, algorithm="RS256", headers={"kid": "test"})
        self.keys = Mock(return_value=signing_keys(("test", key)))
        with patch.object(server, "ThreadingHTTPServer") as http, patch("builtins.print"):
            server.serve(self.store, 8765, hosting_options={"env": access_environment(), "fetch_keys": self.keys})
        self.handler = http.call_args.args[1]

    def request(self, target, *, method="GET", signed=False, payload=None, host=HOST):
        token = "Cf-Access-Jwt-Assertion: " + self.token + "\r\n" if signed else ""
        body = json.dumps(payload).encode() if payload else b""
        head = (f"{method} {target} HTTP/1.0\r\nHost: {host}\r\nOrigin: https://{host}\r\n{token}"
                f"Content-Length: {len(body)}\r\nContent-Type: application/json\r\n\r\n")
        incoming, outgoing = io.BytesIO(head.encode() + body), io.BytesIO()
        class Connection:
            def makefile(self, *args):
                return incoming
            def sendall(self, data):
                outgoing.write(data)
        with patch("sys.stderr", new_callable=io.StringIO) as log:
            self.handler(Connection(), ("127.0.0.1", 1414), None)
        headers, response = outgoing.getvalue().split(b"\r\n\r\n", 1)
        record = json.loads(log.getvalue())
        self.assertEqual(set(record), {"event", "timestamp", "method", "route", "status", "duration_ms", "workspace_hash"})
        self.assertEqual(record["event"], "http_request")
        self.assertEqual(record["status"], int(headers.split()[1]))
        self.assertGreaterEqual(record["duration_ms"], 0)
        self.assertEqual(datetime.fromisoformat(record["timestamp"]).utcoffset(), timedelta(0))
        self.assertNotIn(self.email, log.getvalue())
        self.assertNotIn(self.token, log.getvalue())
        return record, response

    def test_only_the_health_get_is_anonymous_and_never_opens_a_workspace(self):
        record, body = self.request("/healthz")
        self.assertEqual(json.loads(body), {"status": "ok", "version": __version__})
        self.assertEqual((record["route"], record["status"], record["workspace_hash"]), ("/healthz", 200, None))
        self.assertEqual(self.request("/healthz", host="unknown.example.org")[0]["status"], 403)
        for target, method in (("/healthz/extra", "GET"), ("/healthz", "POST"), ("/api/privacy", "GET")):
            self.assertEqual(self.request(target, method=method)[0]["status"], 401)
        self.keys.assert_not_called()
        self.assertFalse((self.store.root / "users").exists())

    def test_dashboard_has_sign_out_in_header_and_footer_only_when_hosted(self):
        record, dashboard = self.request("/", signed=True)
        self.assertEqual(record["status"], 200)
        link = b'<a href="/cdn-cgi/access/logout">Sign out</a>'
        self.assertIn(link, dashboard.split(b"<header", 1)[1].split(b"</header>", 1)[0])
        self.assertIn(link, dashboard.split(b'<footer class="site-footer">', 1)[1].split(b"</footer>", 1)[0])

        with patch.object(server, "ThreadingHTTPServer") as http, patch("builtins.print"):
            server.serve(self.store, 8765, hosting_options={"env": {}})
        self.handler = http.call_args.args[1]
        record, dashboard = self.request("/", host="localhost:8765")
        self.assertEqual(record["status"], 200)
        self.assertNotIn(b"/cdn-cgi/access/logout", dashboard)

    def test_structured_logs_mask_success_refusal_failure_and_parser_errors(self):
        canary = "CANARY-identifier-and-filename"
        hashed = hashlib.sha256(self.email.encode()).hexdigest()
        result, _ = self.request("/api/privacy", signed=True)
        self.assertEqual((result["route"], result["workspace_hash"]), ("/api/privacy", hashed))
        route = "/api/research-projects/" + "a"*12 + "/clinical/result/" + canary + "?q=" + self.email
        result, _ = self.request(route, signed=True)
        self.assertEqual(result["route"], "/api/research-projects/{id}/clinical/result/{id}")
        self.assertNotIn(canary, str(result))
        with patch.object(lifecycle, "create", side_effect=RuntimeError(canary)):
            result, response = self.request("/api/research-projects", method="POST", signed=True,
                                            payload={"question": canary, "email": self.email})
        self.assertEqual((result["status"], result["workspace_hash"]), (500, hashed))
        self.assertNotIn(canary, str(result) + str(response))
        invalid, _ = self.request("/" + self.email, method=canary)
        self.assertEqual((invalid["method"], invalid["route"], invalid["workspace_hash"]), ("OTHER", "unmatched", None))

    def test_socket_failure_omits_peer_and_exception_text(self):
        with patch("sys.stderr", new_callable=io.StringIO) as log:
            try:
                raise OSError(self.email)
            except OSError:
                server.ThreadingHTTPServer.handle_error(None, object(), ("192.0.2.7", 4))
        record = json.loads(log.getvalue())
        self.assertEqual(set(record), {"event", "timestamp"})
        self.assertEqual(record["event"], "http_connection_error")

    def test_alert_counts_only_5xx_within_the_last_ten_minutes(self):
        now = datetime.now(timezone.utc)
        def line(status, seconds):
            return json.dumps({"event": "http_request", "timestamp": (now - timedelta(seconds=seconds)).isoformat(),
                               "status": status})
        inputs = [line(500, 3), line(599, 590), line(502, 600), line(500, -1), line(499, 5),
                  "service started", "[]", '{"event":"http_request","status":500}']
        self.assertEqual(count_errors(inputs, now), 2)
        cmd = [sys.executable, str(Path(__file__).resolve().parents[1] / "scripts/check_http_errors.py")]
        payload = "\n".join([line(502, 12), line(503, 14)])
        for threshold, exit_code in ((2, 0), (1, 1)):
            result = subprocess.run([*cmd, "--threshold", str(threshold)], input=payload, capture_output=True, text=True)
            self.assertEqual(result.returncode, exit_code)
            self.assertEqual("ALERT" in result.stdout, bool(exit_code))
