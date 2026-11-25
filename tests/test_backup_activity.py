import tempfile
import threading
import unittest
from unittest.mock import patch

from evolab import clinical_migration, hosting, server, storage


class BackupActivityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = storage.Store(temp.name)
        self.policy = hosting.Hosting(self.store, 8765, env={})
        self.lock = self.store.root / ".backup.lock"

    def request(self):
        return self.policy.request("GET", "/api/privacy", {"Host": "localhost:8765"})

    def assert_snapshot_busy(self):
        with self.assertRaises(BlockingIOError), storage.file_lock(self.lock):
            self.fail("A snapshot started during an active workspace write")

    def test_snapshot_waits_for_nested_worker_after_request_ends(self):
        start_nested = threading.Event()
        release = threading.Event()
        children = []

        def launch_nested():
            if start_nested.wait(5):
                children.append(hosting.start_worker(self.store, release.wait, 5))

        try:
            with self.request():
                self.assert_snapshot_busy()
                parent = hosting.start_worker(self.store, launch_nested)
            self.assert_snapshot_busy()
            start_nested.set()
            parent.join(5)
            self.assertEqual(len(children), 1)
            self.assert_snapshot_busy()
        finally:
            start_nested.set()
            release.set()
            for child in children:
                child.join(5)
        with storage.file_lock(self.lock):
            pass

    def test_workspace_request_waits_while_backup_reads(self):
        attempted = threading.Event()
        entered = threading.Event()

        def request():
            attempted.set()
            with self.request():
                entered.set()

        with storage.file_lock(self.lock):
            visitor = threading.Thread(target=request)
            visitor.start()
            self.assertTrue(attempted.wait(5))
            self.assertFalse(entered.wait(0.1))
        visitor.join(5)
        self.assertTrue(entered.is_set())

    def test_startup_migration_holds_the_shared_snapshot_lock(self):
        with patch.object(clinical_migration, "migrate", side_effect=lambda *args: self.assert_snapshot_busy()) as migrate:
            with patch.object(server, "ThreadingHTTPServer"), patch("builtins.print"):
                server.serve(self.store, 8765, hosting_options={"env": {}})
        migrate.assert_called_once()
