"""Clinical results and their derived downloads are private to the verified Access identity."""

import hashlib
import tempfile
import time
import unittest
from unittest.mock import patch

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from evolab import lifecycle, server
from evolab.storage import Store
from clinical_fixtures import APPROVED, reference
from test_hosting import ALICE, AUDIENCE, BOB, HOST, TEAM, access_environment, signing_keys
import test_lifecycle


class ClinicalAccountTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.tokens = {email: jwt.encode(
            {"iss": TEAM, "aud": [AUDIENCE], "email": email, "exp": int(time.time()) + 300, "type": "app"},
            key, algorithm="RS256", headers={"kid": "clinical-test"}) for email in (ALICE, BOB)}
        with patch.object(server, "ThreadingHTTPServer") as http, patch("builtins.print"):
            server.serve(Store(temporary.name), 8765, hosting_options={
                "env": access_environment(), "fetch_keys": lambda _: signing_keys(("clinical-test", key))})
        self.handler = http.call_args.args[1]

    def request(self, email, path="", body=None, *, status=200, attachment=False):
        reply = test_lifecycle.LifecycleTests.request(
            self, path, body, origin=f"https://{HOST}", host=HOST,
            headers=(("Cf-Access-Jwt-Assertion", self.tokens[email]),), attachment=attachment)
        self.assertEqual(reply[0], status, reply[1])
        return reply[-1]

    def test_two_signed_users_cannot_read_or_change_each_others_result(self):
        project = self.request(ALICE, body={"study_type": "clinical_retrospective",
                               "question": "Is the marker associated with transfer?"}, status=201)
        path = "/" + project["id"]
        self.request(ALICE, path + "/ask/confirm", {"fields": {
            **dict.fromkeys(lifecycle.FIELDS, ""), "population": "adults", "exposure": "elevated marker",
            "outcomes": "transfer", "comparison": "normal marker"}, "query": "marker"})
        design = self.request(ALICE, path + "/design")
        self.request(ALICE, path + "/design/lock", {**{k: design[k] for k in ("review_id", "revision", "question_fingerprint")},
                                                    "protocol": APPROVED})
        clinical = path + "/clinical"
        state = self.request(ALICE, clinical)
        package, _ = reference(state["locked"], state["salt"], kind="real")
        body = {"package": package, "attested": True}
        saved = self.request(ALICE, clinical + "/results", body)
        self.assertEqual(saved["attestation"]["user_hash"], hashlib.sha256(ALICE.encode()).hexdigest())
        run = saved["id"]
        draft = self.request(ALICE, path + "/write/generate", {"run_id": run})["draft"]
        export = path + f"/write/export/md?revision={draft['revision']}&acknowledge_originality=1"

        for suffix in ("", "/result/" + run, "/result/" + run + "/statistics", "/figure/" + run + "/flow/svg"):
            endpoint = clinical + suffix
            with self.subTest(endpoint=endpoint):
                self.assertTrue(self.request(ALICE, endpoint, attachment=True))
                self.request(BOB, endpoint, status=404)
        self.assertTrue(self.request(ALICE, export, attachment=True))
        self.request(BOB, export, status=404)
        self.request(BOB, clinical + "/results", body, status=404)
        self.request(BOB, path + "/write/generate", {"run_id": run}, status=404)
        self.assertEqual(self.request(BOB), [])
        self.assertEqual(self.request(ALICE, clinical + "/result/" + run), saved)
