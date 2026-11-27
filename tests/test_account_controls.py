"""Signed pilot requests exercise consent before intake, account isolation, export, and erasure."""
import hashlib
import io
import json
import os
import tempfile
import time
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from evolab import ai_gateway, hosting, lifecycle, server, storage
from lab_demo import files, prepare
from test_hosting import ALICE, AUDIENCE, BOB, HOST, TEAM, access_environment, signing_keys
import test_lifecycle


class AccountControlsTests(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        self.base = storage.Store(temporary)
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.options = {"env": access_environment(EVOLAB_ENCRYPTED_LAB_STORAGE="1"),
                        "fetch_keys": lambda _: signing_keys(("account-test", key))}
        self.tokens = {email: jwt.encode({"iss": TEAM, "aud": [AUDIENCE], "email": email,
                                         "exp": int(time.time()) + 300, "name": "Not a stored field"},
                                        key, algorithm="RS256", headers={"kid": "account-test"}) for email in (ALICE, BOB)}
        self.start_server()
        self.alice_id = hashlib.sha256(ALICE.encode()).hexdigest()
        self.bob_id = hashlib.sha256(BOB.encode()).hexdigest()
        self.alice = storage.Store(self.base.root / "users" / self.alice_id)
        self.bob = storage.Store(self.base.root / "users" / self.bob_id)

    def start_server(self):
        with patch.object(server, "ThreadingHTTPServer") as http, patch("builtins.print"), patch.object(hosting, "platform", "linux"):
            server.serve(self.base, 8765, hosting_options=self.options)
        self.handler = http.call_args.args[1]

    def request(self, email, route, payload=None, *, status=200, archive=False):
        reply = test_lifecycle.LifecycleTests.request(
            self, route, payload, origin=f"https://{HOST}", host=HOST,
            headers=(("Cf-Access-Jwt-Assertion", self.tokens[email]),
                     ("Cf-Access-Authenticated-User-Email", BOB)), attachment=archive)
        self.assertEqual(reply[0], status, reply[1])
        if archive:
            self.assertIn("Cache-Control: no-store", reply[1])
            self.assertIn('attachment; filename="hippo-account.zip"', reply[1])
            return ZipFile(io.BytesIO(reply[-1]))
        return reply[1]

    def test_signed_consent_precedes_file_read_and_unlocks_only_the_lab_intake(self):
        project, version = prepare(self.alice)
        path = "/api/research-projects/" + project["id"] + "/analyse"
        payload = {"data_kind": "real", "fingerprint": version["fingerprint"], "files": files(data_kind="real")}
        self.assertTrue(self.request(ALICE, path)["can_upload"])
        self.assertTrue(self.request(ALICE, path)["lab_consent_required"])
        with patch("evolab.lab_workflow.inspect", side_effect=AssertionError("Read file before consent")):
            self.request(ALICE, path + "/inspect", payload, status=403)
        self.request(ALICE, "/api/privacy/lab-consent", {"consent": False}, status=400)
        self.request(ALICE, "/api/privacy/lab-consent", {"consent": True, "email": BOB}, status=400)
        with patch.object(storage, "utc_now", return_value="2026-11-25T09:00:00+00:00"):
            first = self.request(ALICE, "/api/privacy/lab-consent", {"consent": True})
        with patch.object(storage, "utc_now", return_value="2026-11-25T10:00:00+00:00"):
            self.assertEqual(self.request(ALICE, "/api/privacy/lab-consent", {"consent": True}), first)
        self.assertFalse(self.request(ALICE, path)["lab_consent_required"])
        preview = self.request(ALICE, path + "/inspect", payload)
        self.assertGreater(preview["row_count"], 0)
        result = self.request(ALICE, path + "/confirm", {**payload, "digest": preview["digest"],
                              "acknowledged": [row["id"] for row in preview["issues"] if row["severity"] == "warning"]})
        self.assertEqual(result["row_count"], preview["row_count"])
        self.request(BOB, path + "/inspect", payload, status=403)
        self.assertIsNone(self.request(BOB, "/api/privacy")["lab_consent_at"])
        self.request(BOB, "/api/privacy/lab-consent", {"consent": True})
        self.request(BOB, path + "/inspect", payload, status=404)
        for route in ("/api/research/upload/study.csv", "/api/datasets/icu/train.csv"):
            self.request(ALICE, route, {}, status=403)
        self.request(ALICE, path.replace("/analyse", "/clinical/preview"), {}, status=410)
        profile = storage.read_json(self.base.root / ".hosting/accounts" / (self.alice_id + ".json"))
        self.assertEqual(set(profile), {"email", "first_seen", "last_seen", "lab_consent_at"})
        self.assertEqual(profile["email"], ALICE)
        self.assertEqual(profile["lab_consent_at"], first["lab_consent_at"])
        self.options["env"]["EVOLAB_ENCRYPTED_LAB_STORAGE"] = "0"
        self.start_server()
        self.assertFalse(self.request(ALICE, path)["can_upload"])
        self.request(ALICE, path + "/inspect", payload, status=403)

    def test_only_signed_identity_bounded_feedback_context_and_server_times_are_retained(self):
        start, later = "2026-01-01T09:00:00+00:00", "2026-01-02T10:00:00+00:00"
        with patch.object(storage, "utc_now", return_value=start):
            self.request(ALICE, "/api/privacy")
        with patch.object(storage, "utc_now", return_value=later):
            self.request(ALICE, "/api/feedback", {"comment": "Keep this comment", "page": "private@example.org",
                                                  "stage": "private-project-identifier"})
        profile = storage.read_json(self.base.root / ".hosting/accounts" / (self.alice_id + ".json"))
        self.assertEqual(profile, {"email": ALICE, "first_seen": start, "last_seen": later, "lab_consent_at": None})
        self.assertEqual(hosting.export_feedback(self.base.root), [
            {"saved_at": later, "page": "", "stage": "", "comment": "Keep this comment"}])
        with patch.object(hosting, "platform", "darwin"), self.assertRaisesRegex(ValueError, "signed Linux pilot"):
            hosting.Hosting(self.base, 8765, **self.options)
        with self.assertRaisesRegex(ValueError, "signed Linux pilot"):
            hosting.Hosting(self.base, 8765, env={"EVOLAB_ENCRYPTED_LAB_STORAGE": "1"})

    def test_exact_writing_tool_details_are_scoped_to_the_current_accounts_manuscript(self):
        project = lifecycle.create(self.alice, "Do animals respond to treatment?")
        folder = lifecycle.project_dir(self.alice, project["id"]) / "manuscripts"
        draft_id = "f" * 16
        storage.write_json(folder / "current.json", {"id": draft_id})
        storage.write_json(folder / (draft_id + ".json"), {"id":draft_id, "revision":2, "sections":[
            {"paragraphs":[{"kind":"ai-edited", "by":"gpt-4.1-mini-2025-04-14 (AI, check before relying)",
                            "ai_provider":"openai", "text":"Private wording."}]}]})
        route = f"/api/research-projects/{project['id']}/write/disclosure?draft={draft_id}&revision="
        tools = self.request(ALICE, route + "2")
        self.assertEqual(tools, {"tools":[{"model":"gpt-4.1-mini-2025-04-14", "provider":"openai",
                                          "model_version":None}]})
        self.request(ALICE, route + "1", status=400)
        self.request(BOB, route + "2", status=404)

    def test_exports_only_confirmed_accounts_files_and_investigator_receipts(self):
        project, _ = prepare(self.alice)
        root = lifecycle.project_dir(self.alice, project["id"])
        self.request(ALICE, "/api/feedback", {"comment": "alice-feedback"})
        self.request(BOB, "/api/feedback", {"comment": "bob-feedback"})
        for relative, value in (("manuscripts/revision.json", "private prose"), ("lab/real/datasets/obs.json", "measurements"),
                                ("clinical-results/summary.json", "aggregate"), ("ai-log.jsonl", "audit"),
                                ("run-kit/abcdef1234567890/files/restricted-allocation-key.csv", "secret allocation"),
                                ("run-kit/abcdef1234567890/files/restricted-dose-worksheet.xlsx", "dose sheet")):
            storage.write_bytes(root / relative, value.encode())
        external_file = next((self.bob.root / "feedback").glob("*.json"))
        (root / "external-file").symlink_to(external_file)
        (root / "external-dir").symlink_to(self.bob.root, target_is_directory=True)
        os.link(external_file, root / "external-hardlink")
        (root / "private.env").write_text("normal user filename")
        (root / ".env.local").write_text("deployment-secret")
        self.request(ALICE, "/api/privacy/export", {"confirm": False}, status=400)
        self.request(ALICE, "/api/privacy/export", {"confirm": True, "account": self.bob_id}, status=400)
        self.assertFalse((root / storage.ALLOCATION_RECEIPTS).exists())
        # A mandatory operational receipt must never make a full workspace unexportable.
        self.options["env"]["EVOLAB_STORAGE_MAX_BYTES"] = str(storage.storage_used(self.alice.root))
        self.start_server()
        with self.request(ALICE, "/api/privacy/export", {"confirm": True}, archive=True) as archive:
            self.assertIn("README.txt", archive.namelist())
            self.assertEqual(json.loads(archive.read("account.json"))["email"], ALICE)
            data = b" ".join(archive.read(name) for name in archive.namelist())
            for expected in (b"private prose", b"measurements", b"aggregate", b"alice-feedback", b"audit", b"secret allocation", b"dose sheet"):
                self.assertIn(expected, data)
            for excluded in (BOB.encode(), b"bob-feedback", b"deployment-secret", b"Not a stored field"):
                self.assertNotIn(excluded, data)
            self.assertFalse(any("external-" in name or name.endswith(".lock") for name in archive.namelist()))
            notebook = json.loads(archive.read("workspace/research/" + project["id"] + "/" + storage.ALLOCATION_RECEIPTS))
            receipts = [entry for entry in notebook if "account export" in entry["result"]]
            self.assertEqual(len(receipts), 1)
        with self.request(BOB, "/api/privacy/export", {"confirm": True}, archive=True) as bob_export:
            self.assertEqual(json.loads(bob_export.read("account.json"))["email"], BOB)
            self.assertFalse(any(project["id"] in name for name in bob_export.namelist()))

    def test_delete_removes_identity_rows_even_after_interruption_and_keeps_the_global_cap(self):
        self.request(ALICE, "/api/privacy/lab-consent", {"consent": True})
        self.request(ALICE, "/api/feedback", {"comment": "remove this feedback"})
        self.request(BOB, "/api/feedback", {"comment": "keep this feedback"})
        day = storage.utc_now()[:10]
        ledger_file = self.base.root / ".ai-usage/global.json"
        ledger = {"days": {day: {self.alice_id: {"calls": 4, "nano_usd": 500_000_000},
                                  self.bob_id: {"calls": 1, "nano_usd": 100_000_000}}},
                  "recent": {self.alice_id: [1], self.bob_id: [2]}}
        storage.write_json(ledger_file, ledger)
        self.request(ALICE, "/api/privacy/delete-all", {"confirm": "DELETE"}, status=400)
        self.assertEqual(storage.read_json(ledger_file), ledger)
        with patch.object(ai_gateway, "delete_account_usage", side_effect=OSError("interrupted")):
            self.request(ALICE, "/api/privacy/delete-all", {"confirm": "DELETE ALL"}, status=500)
        self.start_server()
        self.assertFalse(self.alice.root.exists())
        kept = storage.read_json(ledger_file)
        self.assertNotIn(self.alice_id, json.dumps(kept))
        self.assertEqual(kept["days"][day], {self.bob_id: ledger["days"][day][self.bob_id]})
        self.assertEqual(kept["deleted_account_spend"], {day[:7]: 500_000_000})
        self.assertFalse(any(self.alice_id in str(path) for path in self.base.root.rglob("*")))
        self.assertTrue(next((self.bob.root / "feedback").glob("*.json")).is_file())
        with patch.dict(os.environ, {"EVOLAB_AI_MONTHLY_USD_TOTAL": "0.60"}), ai_gateway.scope(
                self.bob.root, user=self.bob_id, hosting_root=self.base.root) as ctx:
            with self.assertRaises(ai_gateway.GatewayRefused) as denied:
                ai_gateway._reserve(ctx, 1)
            self.assertEqual(denied.exception.rule, "monthly_cap")
        self.assertTrue(self.request(ALICE, "/api/privacy")["lab_consent_required"])
        self.assertEqual(self.request(ALICE, "/api/research-projects"), [])
        self.assertFalse((self.alice.root / "feedback").exists())

    def test_live_activity_blocks_account_snapshot_and_deletion(self):
        project, _ = prepare(self.alice)
        folder = lifecycle.project_dir(self.alice, project["id"])
        with storage.file_lock(folder / "run-kit/worker.lock"):
            self.request(ALICE, "/api/privacy/export", {"confirm": True}, status=409)
            self.request(ALICE, "/api/privacy/delete-all", {"confirm": "DELETE ALL"}, status=409)
        self.assertEqual(self.request(ALICE, "/api/privacy/delete-all", {"confirm": "DELETE ALL"}), {"deleted": True})
        self.assertFalse(self.alice.root.exists())
