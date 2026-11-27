"""Exercise the production age snapshot and fresh-directory restore with a local destination."""
from configparser import ConfigParser
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import workspace_backup


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def checksums(root):
    return {str(file.relative_to(root)): hashlib.sha256(file.read_bytes()).hexdigest()
            for file in root.rglob("*") if file.is_file() and file.relative_to(root).as_posix() not in (".backup.lock", ".backup-publisher.lock")}


class BackupServiceTests(unittest.TestCase):
    def test_backup_uses_a_private_temporary_home(self):
        unit = ConfigParser()
        unit.read(SCRIPTS.parent / "deploy" / "systemd" / "evolab-backup.service")
        self.assertEqual(unit["Unit"]["Description"], "Encrypt and upload a hippo workspace snapshot")
        self.assertEqual(unit["Service"]["Environment"], "HOME=/tmp")
        self.assertTrue(unit["Service"].getboolean("PrivateTmp"))


class WorkspaceBackupTests(unittest.TestCase):
    def setUp(self):
        if not (shutil.which("age") and shutil.which("age-keygen")):
            message = "Encrypted backup tests require age and age-keygen on PATH (macOS: brew install age)."
            if os.environ.get("EVOLAB_REQUIRE_AGE") == "1" or os.environ.get("CI", "").lower() in {"1", "true"}:
                self.fail(message + " CI or EVOLAB_REQUIRE_AGE=1 makes this mandatory.")
            self.skipTest(message)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.temp = Path(directory.name)
        self.live, self.backups = self.temp / "live", self.temp / "encrypted"
        self.live.mkdir()
        self.backups.mkdir()
        self.canary = b"CANARY-6.3-lab-record-confidential"
        nested = self.live / "users" / ("a" * 64) / "research" / "project"
        nested.mkdir(parents=True)
        (nested / "rows.csv").write_bytes(self.canary)
        (nested / "empty.lock").touch()
        (nested / "result.json").write_bytes(b'{"version":1}')
        (nested / "draft.docx").write_bytes(os.urandom(128 * 1024))
        (self.live / "empty folder").mkdir()
        identity = self.temp / "restore.key"
        subprocess.run(["age-keygen", "-o", str(identity)], check=True, capture_output=True)
        public = subprocess.check_output(["age-keygen", "-y", str(identity)], text=True).strip()
        self.env = {"PATH": os.environ["PATH"], "EVOLAB_ROOT": str(self.live), "AGE_IDENTITY_FILE": str(identity),
                    "EVOLAB_BACKUP_LOCAL_DIR": str(self.backups), "EVOLAB_BACKUP_RECIPIENT": public}

    def invoke(self, name, *args, check=True):
        return subprocess.run([str(SCRIPTS / name), *map(str, args)], env=self.env, capture_output=True,
                              timeout=30, check=check)

    def test_encrypted_snapshot_round_trip_and_fourteen_day_rotation(self):
        today = datetime.now(timezone.utc).date()
        for i in range(1, 22):
            (self.backups / f"evolab-{today - timedelta(days=i)}.tar.gz.age").write_bytes(b"old test object")
        pending = self.backups / f".evolab-pending-{today - timedelta(days=1)}-ab1"
        pending.mkdir()
        (pending / "partial.age").write_bytes(b"interrupted ciphertext")
        unrelated = self.backups / "unrelated.age"
        unrelated.write_bytes(b"keep")
        (self.live / ".aws-notes").write_text("workspace notes")
        expected = checksums(self.live)
        for base in (self.live, self.live / "users"):
            private = base / ".aws" / "cli" / "cache"
            private.mkdir(parents=True)
            (private / "session.json").write_text("synthetic credential fixture")
        self.invoke("backup.sh")
        daily = list(self.backups.glob("evolab-*.tar.gz.age"))
        self.assertEqual({p.name for p in daily}, {f"evolab-{today - timedelta(days=i)}.tar.gz.age" for i in range(14)})
        self.assertEqual(unrelated.read_bytes(), b"keep")
        self.assertFalse(pending.exists())
        latest = self.backups / f"evolab-{today}.tar.gz.age"
        ciphertext = latest.read_bytes()
        self.assertTrue(ciphertext.startswith(b"age-encryption.org/v1\n"))
        self.assertNotIn(self.canary, ciphertext)
        self.assertNotIn(b"rows.csv", ciphertext)
        target = self.temp / "restored"
        self.invoke("restore.sh", latest, target)
        self.assertEqual(list(target.rglob(".aws")), [])
        self.assertTrue((target / "empty folder").is_dir())
        self.assertEqual(expected, checksums(target))
        self.assertEqual(target.stat().st_mode & 0o777, 0o700)
        self.assertNotEqual(self.invoke("restore.sh", latest, target, check=False).returncode, 0)
        self.assertEqual(expected, checksums(target))

        latest.write_bytes(ciphertext[:-1] + bytes([ciphertext[-1] ^ 1]))
        second = self.temp / "rejected"
        self.assertNotEqual(self.invoke("restore.sh", latest, second, check=False).returncode, 0)
        self.assertFalse(second.exists())

    def test_backup_waits_for_writer_and_failed_backup_preserves_last_complete_copy(self):
        result = next(self.live.rglob("result.json"))
        with (self.live / ".backup.lock").open("a") as writer:
            fcntl.flock(writer, fcntl.LOCK_SH)
            result.write_bytes(b'{"version":2}')
            with subprocess.Popen([str(SCRIPTS / "backup.sh")], env=self.env,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) as pending:
                try:
                    with self.assertRaises(subprocess.TimeoutExpired):
                        pending.wait(timeout=.3)
                    (result.parent / "revision").write_bytes(b"2")
                finally:
                    fcntl.flock(writer, fcntl.LOCK_UN)
                _, error = pending.communicate(timeout=30)
                self.assertEqual(pending.returncode, 0, error)
        latest, = self.backups.glob("*.age")
        expected = checksums(self.live)
        digest = latest.read_bytes()
        outside = self.temp / "private-key"
        outside.write_text("outside workspace")
        (self.live / "unexpected-link").symlink_to(outside)
        self.assertNotEqual(self.invoke("backup.sh", check=False).returncode, 0)
        self.assertEqual(latest.read_bytes(), digest)
        target = self.temp / "restored"
        self.invoke("restore.sh", latest, target)
        self.assertEqual(checksums(target), expected)

    def test_s3_contract_limits_rotation_to_daily_objects_and_rejects_versioning(self):
        remote = {}
        bucket = "evolab-fixture"
        today = datetime.now(timezone.utc).date()
        prefix = workspace_backup.PREFIX
        old = prefix + f"evolab-{today - timedelta(days=14)}.tar.gz.age"
        other = prefix + "unrelated.json"
        remote.update({old: b"old", other: b"keep"})
        versioning = {}
        def s3(*args, json_output=False):
            command = args[:2]
            if command == ("s3api", "get-bucket-versioning"):
                return versioning
            if command == ("s3api", "list-objects-v2"):
                return list(remote)
            if command == ("s3api", "delete-object"):
                del remote[args[-1]]
            elif command == ("s3", "cp"):
                origin, target = args[2:4]
                if origin.startswith("s3://"):
                    Path(target).write_bytes(remote[origin.removeprefix(f"s3://{bucket}/")])
                else:
                    self.assertTrue(target.startswith(f"s3://{bucket}/{prefix}"))
                    remote[target.removeprefix(f"s3://{bucket}/")] = Path(origin).read_bytes()
            else:
                self.fail(f"Unexpected storage command {command}")
        env = {**self.env, "EVOLAB_BACKUP_BUCKET": bucket}
        del env["EVOLAB_BACKUP_LOCAL_DIR"]
        with patch.dict(os.environ, env, clear=True), patch.object(workspace_backup, "aws", side_effect=s3):
            workspace_backup.backup()
            self.assertNotIn(old, remote)
            self.assertEqual(remote[other], b"keep")
            latest = prefix + f"evolab-{today}.tar.gz.age"
            target = self.temp / "remote-restore"
            workspace_backup.restore(f"s3://{bucket}/{latest}", target)
            self.assertEqual(checksums(target), checksums(self.live))
            versioning.update(Status="Suspended")
            with self.assertRaisesRegex(workspace_backup.BackupError, "never-versioned"):
                workspace_backup.backup()
