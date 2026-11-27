import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from evolab import ai_gateway, request_jobs
from evolab.storage import Store, write_json


class RequestJobTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = Store(temporary.name + "/first")
        self.other = Store(temporary.name + "/second")

    def finished(self, identifier):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            result = request_jobs.status(self.store, identifier)
            if result["status"] != "running":
                return result
            time.sleep(.01)
        self.fail("The queued task did not finish.")

    def test_background_job_returns_before_the_work_and_resolves_in_its_workspace_only(self):
        release = threading.Event()

        def work():
            if not release.wait(4):
                raise ValueError("test timed out")
            return {"summary": "fixture"}

        task = request_jobs.start(self.store, "Preparing draft", work)
        try:
            self.assertEqual(task["status"], "running")
            self.assertEqual(request_jobs.status(self.store, task["id"])["status"], "running")
            with self.assertRaises(FileNotFoundError):
                request_jobs.status(self.other, task["id"])
        finally:
            release.set()
        finished = self.finished(task["id"])
        self.assertEqual(finished["status"], "done")
        self.assertEqual(finished["result"], {"summary": "fixture"})

    def test_validation_errors_and_interrupted_jobs_return_retryable_status(self):
        def work():
            raise ValueError("Change the input and retry.")

        task = request_jobs.start(self.store, "Checking inputs", work)
        failed = self.finished(task["id"])
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["error"], "Change the input and retry.")
        identifier = "f" * 24
        write_json(request_jobs._path(self.store, identifier), {"id": identifier, "status": "running",
                   "rate_limit_until": 1000, "rate_limit_message": ai_gateway.MONTHLY_MESSAGE})
        recovered = request_jobs.status(self.store, identifier)
        self.assertEqual(recovered["status"], "failed")
        self.assertIn("retry", recovered["error"])
        self.assertNotIn("rate_limit_message", recovered)

    def test_polling_a_queued_request_preserves_its_label_and_completion(self):
        entered, release = threading.Event(), threading.Event()
        attempts = []

        @ai_gateway._queue_before_dispatch
        def work():
            attempts.append(True)
            if len(attempts) == 1:
                raise ai_gateway._CapacityWindow(1060, ai_gateway.RATE_MESSAGE)
            return {"saved": True}

        clock = [1000.0]
        def advance(seconds):
            entered.set()
            if not release.wait(4):
                raise ValueError("Timed out waiting for status inspection.")
            clock[0] = 1060

        with patch.object(ai_gateway, "time", side_effect=lambda: clock[0]), patch.object(ai_gateway, "sleep", advance):
            task = request_jobs.start(self.store, "Checking papers", work)
            try:
                self.assertTrue(entered.wait(4))
                view = request_jobs.status(self.store, task["id"])
                self.assertEqual((view["status"], view["label"]), ("running", "Checking papers"))
                self.assertEqual(view["rate_limit_message"], ai_gateway.RATE_MESSAGE + " This task will continue automatically.")
            finally:
                release.set()
            done = self.finished(task["id"])
        self.assertEqual(done["result"], {"saved": True})
        self.assertNotIn("rate_limit_until", done)
