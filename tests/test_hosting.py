import io
import json
import os
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import jwt
import numpy as np
from cryptography.hazmat.primitives.asymmetric import rsa

from evolab import hosting, lifecycle, server, storage, tabular


HOST = "pilot.example.org"
TEAM = "https://example-lab.cloudflareaccess.com"
AUDIENCE = "b" * 64
ALICE = "alice@example.org"
BOB = "bob@example.org"


def access_environment(**limits):
    return {"EVOLAB_ALLOWED_HOSTS": HOST, "EVOLAB_TRUST_CF_ACCESS": "1",
            "EVOLAB_CF_ACCESS_TEAM_DOMAIN": TEAM, "EVOLAB_CF_ACCESS_AUD": AUDIENCE,
            **limits}


def signing_keys(*pairs):
    return {"keys": [{**json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key())),
                      "kid": kid, "alg": "RS256"} for kid, key in pairs]}


class HostingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.next_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = storage.Store(folder.name)
        self.clock = 1000
        self.keys = Mock(return_value=signing_keys(("official", self.key)))
        self.hosting = hosting.Hosting(self.base, 8765, env=access_environment(
            EVOLAB_UPLOAD_MAX_BYTES="1024", EVOLAB_STORAGE_MAX_BYTES="4096", EVOLAB_REQUESTS_PER_MINUTE="2"),
            fetch_keys=self.keys, now=lambda: self.clock)

    def token(self, email=ALICE, key=None, kid="official", **other):
        claims = {"email": email, "iss": TEAM, "aud": [AUDIENCE], "exp": int(time.time()) + 600, "type": "app", **other}
        return jwt.encode(claims, key or self.key, algorithm="RS256", headers={"kid": kid})

    def request(self, method="GET", path="/api/research-projects", email=ALICE, **extra):
        return self.hosting.request(method, path, {
            "Host": HOST, "Origin": f"https://{HOST}", "Cf-Access-Jwt-Assertion": self.token(email), **extra})

    def deny(self, method="GET", path="/api/research-projects", email=ALICE, status=401, **extra):
        with self.assertRaises(hosting.RequestError) as error, self.request(method, path, email, **extra):
            self.fail("The request reached the workspace.")
        self.assertEqual(error.exception.status, status)

    def test_cloudflare_signature_and_claims_are_required(self):
        self.deny(**{"Cf-Access-Jwt-Assertion": "", "Cf-Access-Authenticated-User-Email": ALICE})
        for claim in (
            {"iss": "https://wrong.cloudflareaccess.com"}, {"aud": ["different-app"]},
            {"exp": int(time.time()) - 60}, {"nbf": int(time.time()) + 60},
            {"email": "file/name"}, {"email": None}, {"type": "service"}, {"key": self.next_key},
        ):
            with self.subTest(claim=claim):
                self.deny(**{"Cf-Access-Jwt-Assertion": self.token(**claim)})
        self.keys.assert_called_once_with(f"{TEAM}/cdn-cgi/access/certs")
        self.assertFalse((self.base.root / "users").exists())

    def test_unknown_key_refresh_is_bounded_and_handles_rotation(self):
        with self.request() as request:
            alice = request.store.root
        rotated = self.token(ALICE, self.next_key, "later")
        self.keys.return_value = signing_keys(("official", self.key), ("later", self.next_key))
        self.deny(**{"Cf-Access-Jwt-Assertion": rotated})
        self.assertEqual(self.keys.call_count, 1)
        self.clock += 31
        with self.request(**{"Cf-Access-Jwt-Assertion": rotated}) as request:
            self.assertEqual(request.store.root, alice)
        self.assertEqual(self.keys.call_count, 2)
        self.clock += 601
        self.keys.side_effect = OSError("Network unavailable")
        self.deny(**{"Cf-Access-Jwt-Assertion": rotated})

    def test_access_users_have_independent_projects_and_quota(self):
        with self.request() as alice:
            project = lifecycle.create(alice.store, "Compare observed plant responses.")
            root = alice.store.root
            path = root / "bytes"
            available = alice.privacy()["storage_limit"] - alice.privacy()["storage_used"]
            storage.write_bytes(path, bytes(available))
            self.assertEqual(alice.privacy()["storage_used"], 4096)
            storage.write_bytes(path, bytes(available))
            with self.assertRaises(storage.QuotaExceeded):
                storage.write_bytes(root / "more", b"x")
            storage.write_bytes(path, b"shorter")
        with self.request(email=ALICE.upper()) as same:
            self.assertEqual(same.store.root, root)
        with self.request(email=BOB) as bob:
            self.assertNotEqual(bob.store.root, root)
            self.assertFalse(lifecycle.projects(bob.store))
            with self.assertRaises(FileNotFoundError):
                lifecycle.load(bob.store, project["id"])
            storage.write_bytes(bob.store.root / "different", bytes(4096))
            self.assertEqual(bob.privacy()["storage_used"], 4096)

    def test_quota_is_enforced_in_background_threads(self):
        with self.request() as request:
            storage.write_bytes(request.store.root / "initial", bytes(4080))
            destination = request.store.root / "background"
            results = []

            def grow():
                try:
                    storage.write_bytes(destination, bytes(20))
                except storage.QuotaExceeded:
                    results.append("rejected")

            thread = hosting.start_worker(request.store, grow)
        thread.join(5)
        self.assertEqual(results, ["rejected"])
        self.assertFalse(destination.exists())

    def test_tabular_worker_input_obeys_quota_and_leaves_no_temporary_file(self):
        with self.request() as request:
            folder = request.store.root / "worker"
            folder.mkdir()
            worker = tabular.Worker(folder, np.ones((5, 2)), np.array([0, 1, 0, 1, 0]), [0, 1],
                                    [0, 0], time.time() + 20)
            with patch.object(tabular.subprocess, "run", side_effect=AssertionError("Unexpected subprocess")):
                with self.assertRaises(storage.QuotaExceeded):
                    worker.scores({}, [0, 1, 2], [3, 4])
            self.assertFalse(list(folder.iterdir()))

    def test_host_origin_upload_and_rate_are_checked_before_dispatch(self):
        self.deny(Host="unapproved.example.org", status=403)
        self.deny("POST", Origin="", status=403)
        self.deny("POST", Origin=f"http://{HOST}", **{"X-Forwarded-Proto": "https"}, status=403)
        self.deny("POST", status=413, **{"Content-Length": "1025"})
        self.deny("POST", status=400, **{"Transfer-Encoding": "chunked"})
        self.deny("POST", "/api/research/upload/study.csv", status=403)
        self.deny("POST", "/api/datasets/icu/train.csv", status=403)
        self.deny("POST", "/api/research-projects/" + "a" * 12 + "/analyse/confirm", status=403)
        for action in ("preview", "confirm", "run", "%70review", "%63onfirm"):
            self.deny("POST", "/api/research-projects/" + "a" * 12 + "/clinical/" + action, status=410)
        for _ in range(2):
            with self.request("POST", "/api/research/fetch"):
                pass
        self.deny("POST", "/api/research/fetch", status=429)
        with self.request("POST", "/api/research/fetch", email=BOB):
            pass
        self.clock += 60
        with self.request("POST", "/api/research/fetch"):
            pass

    def test_metered_actions_cover_writer_and_external_research_routes(self):
        review = "/api/research/review-plans/" + "a" * 64
        project = "/api/research-projects/" + "b" * 12
        for method, path in [
            ("GET", review + "/trials"), ("POST", review + "/pubmed"), ("POST", review + "/screen"),
            ("POST", review + "/trial-results/NCT00000001"), ("POST", project + "/ask/rerun"),
            ("POST", project + "/know/start"), ("POST", project + "/analyse/orthology/refresh"),
            ("POST", project + "/know/trial-results/NCT00000001"), ("POST", project + "/write/polish"),
        ]:
            with self.subTest(path=path):
                self.assertTrue(hosting._metered(path, method))
        self.assertFalse(hosting._metered(project + "/write/save", "POST"))
        self.assertFalse(hosting._metered(project + "/know", "GET"))

    def test_feedback_is_local_to_the_owner_and_erased_with_the_account(self):
        with self.request("POST", "/api/feedback") as alice:
            self.assertEqual(alice.feedback({"comment": "The next action helped.", "page": "#home", "stage": "ask"}),
                             {"saved": True})
        with self.request() as read:
            self.assertEqual(len(list((read.store.root / "feedback").glob("*.json"))), 1)
        with self.request(email=BOB) as bob:
            self.assertFalse((bob.store.root / "feedback").exists())
        self.assertEqual(hosting.export_feedback(self.base.root)[0]["stage"], "ask")
        with self.request("POST", "/api/privacy/delete-all") as request:
            with self.assertRaisesRegex(ValueError, "Type DELETE ALL"):
                request.delete_all({"confirm": "wrong"})
            request.delete_all({"confirm": "DELETE ALL"})
        self.assertFalse(hosting.export_feedback(self.base.root))

    def test_delete_project_checks_active_lock_and_keeps_other_project(self):
        with self.request() as request:
            first = lifecycle.create(request.store, "To remove this project.")
            second = lifecycle.create(request.store, "To keep a separate project.")
            folder = lifecycle.project_dir(request.store, first["id"])
            review = request.store.root / "review-plans" / ("a" * 64 + ".json")
            storage.write_json(review, {"research_project": first["id"]})
        path = "/api/privacy/delete-project"
        with storage.file_lock(folder / "run-kit" / "worker.lock"):
            with self.request("POST", path) as request, self.assertRaises(hosting.RequestError) as error:
                request.delete_project({"id": first["id"], "confirm": "DELETE"})
            self.assertEqual(error.exception.status, 409)
        with self.request("POST", path) as request:
            with self.assertRaisesRegex(ValueError, "Type DELETE"):
                request.delete_project({"id": first["id"]})
            request.delete_project({"id": first["id"], "confirm": "DELETE"})
        self.assertFalse(folder.exists())
        self.assertFalse(review.exists())
        with self.request() as request:
            self.assertEqual(lifecycle.projects(request.store), [second])

    def test_delete_all_conflicts_with_an_in_flight_worker_before_removing_data(self):
        started, finished = threading.Event(), threading.Event()

        def wait_for_release():
            started.set()
            finished.wait(timeout=10)

        with self.request() as request:
            lifecycle.create(request.store, "An active workspace project.")
            worker = hosting.start_worker(request.store, wait_for_release)
        try:
            self.assertTrue(started.wait(timeout=2))
            self.deny("POST", "/api/privacy/delete-all", status=409)
        finally:
            finished.set()
            worker.join(timeout=5)
        with self.request("POST", "/api/privacy/delete-all") as request:
            account = request.store.root
            request.delete_all({"confirm": "DELETE ALL"})
        self.assertFalse(account.exists())

    def test_local_host_rules_preserve_normal_loopback_requests(self):
        config = hosting.Hosting(self.base, 8765, env={})
        with config.request("POST", "/api/research-projects", {"Host": "127.0.0.1:8765"}) as request:
            self.assertEqual(request.store.root, self.base.root)
            self.assertFalse(request.privacy()["hosted"])
            self.assertIsNone(request.privacy()["storage_limit"])
        with self.assertRaisesRegex(ValueError, "same hippo"):
            with config.request("POST", "/", {"Host": "127.0.0.1:8765", "Origin": "https://example.org"}):
                pass
        with self.assertRaisesRegex(ValueError, "Enable Cloudflare Access"):
            hosting.Hosting(self.base, 8765, env={"EVOLAB_ALLOWED_HOSTS": HOST})

    def test_hosted_http_routes_isolate_users_and_enforce_quota_and_deletion(self):
        options = {"env": access_environment(EVOLAB_UPLOAD_MAX_BYTES="1024", EVOLAB_STORAGE_MAX_BYTES="4096"),
                   "fetch_keys": self.keys}
        with patch.object(server, "ThreadingHTTPServer") as http, patch("builtins.print"):
            server.serve(self.base, 8765, hosting_options=options)
        handler = http.call_args.args[1]

        def request(path, payload=None, token=None, origin=f"https://{HOST}", headers=()):
            body = json.dumps(payload).encode() if payload is not None else b""
            method = "POST" if payload is not None else "GET"
            auth = f"Cf-Access-Jwt-Assertion: {token}\r\n" if token else ""
            additional = "".join(f"{name}: {value}\r\n" for name, value in headers)
            head = (f"{method} {path} HTTP/1.0\r\nHost: {HOST}\r\nOrigin: {origin}\r\n"
                    f"{auth}{additional}Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n")
            source, response = io.BytesIO(head.encode() + body), io.BytesIO()

            class Connection:
                def makefile(self, *args):
                    return source

                def sendall(self, data):
                    response.write(data)

            with patch("sys.stderr", new=io.StringIO()):
                handler(Connection(), ("127.0.0.1", 12345), None)
            status, raw = response.getvalue().split(b"\r\n\r\n", 1)
            return int(status.split()[1]), json.loads(raw)

        path = "/api/research-projects"
        first, second = self.token(ALICE), self.token(BOB)
        self.assertEqual(request(path)[0], 401)
        for route, kwargs, status in [
            (path, {"token": first, "headers": (("cf-access-jwt-assertion", first),)}, 400),
            (path, {"token": first, "payload": {"question": "Wrong origin"}, "origin": f"http://{HOST}"}, 403),
            (path, {"token": first, "payload": {"question": "x" * 1_024}}, 413),
        ]:
            self.assertEqual(request(route, **kwargs)[0], status)

        status, project = request(path, {"question": "Visible only to one account."}, token=first)
        self.assertEqual(status, 201)
        self.assertEqual(request(path, token=second), (200, []))
        self.assertEqual(request(path + "/" + project["id"], token=second)[0], 404)
        project_path = path + "/" + project["id"]
        self.assertEqual(request(project_path + "/ai-log", token=first), (200, []))
        self.assertEqual(request(project_path + "/ai-log", token=second)[0], 404)
        with patch.dict(os.environ, {"EVOLAB_OWNER_EMAILS": ALICE}):
            self.assertTrue(request("/api/privacy", token=first)[1]["ai_usage_available"])
            self.assertFalse(request("/api/privacy", token=second)[1]["ai_usage_available"])
            status, usage = request("/api/owner/ai-usage", token=first)
            self.assertEqual(status, 200)
            self.assertEqual([usage[key] for key in ("days", "daily_totals", "months", "runs")], [[], [], [], []])
            self.assertEqual(usage["caps"]["monthly_remaining_usd"], usage["caps"]["monthly_cap_usd"])
            self.assertEqual(request("/api/owner/ai-usage", token=second,
                                     headers=(("Cf-Access-Authenticated-User-Email", ALICE),))[0], 403)
        self.assertEqual(request(project_path + "/write", token=second)[0], 404)
        self.assertEqual(request(project_path + "/write", token=first)[0], 200)
        self.assertEqual(request(project_path + "/write/zenodo", {}, token=first)[0], 400)
        with patch.object(lifecycle, "propose", return_value={"question": "A private working draft."}):
            status, started = request(project_path + "/ask/draft", {}, token=first)
            self.assertEqual(status, 202)
            job_path = "/api/jobs/" + started["background_job"]["id"]
            self.assertEqual(request(job_path, token=second)[0], 404)
            for _ in range(100):
                response = request(job_path, token=first)[1]
                if response["status"] == "done":
                    break
                time.sleep(.01)
            self.assertEqual(response["result"], {"question": "A private working draft."})
        deletion = "/api/privacy/delete-project"
        self.assertEqual(request(deletion, {"id": project["id"], "confirm": "DELETE"}, token=second)[0], 404)
        with self.request() as owned:
            remaining = owned.privacy()["storage_limit"] - owned.privacy()["storage_used"]
            storage.write_bytes(owned.store.root / "near-quota", bytes(remaining))
        self.assertEqual(request(path, {"question": "A request above quota."}, token=first)[0], 507)
        self.assertEqual(request(deletion, {"id": project["id"], "confirm": "DELETE"}, token=first)[0], 200)
        self.assertEqual(request(path + "/" + project["id"], token=first)[0], 404)
        self.assertEqual(request(job_path, token=first)[0], 404)
        self.assertEqual(request(path, {"question": "Other user unaffected."}, token=second)[0], 201)
        self.assertEqual(request("/api/privacy/delete-all", {"confirm": "DELETE ALL"}, token=first)[0], 200)
        self.assertEqual(request(path, token=first), (200, []))
        self.assertEqual(len(request(path, token=second)[1]), 1)


if __name__ == "__main__":
    unittest.main()
