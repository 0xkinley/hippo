from contextvars import copy_context
import json
import tempfile
import unittest
from unittest.mock import patch

from evolab import ai_gateway, frame, frame_jobs, lifecycle, pubmed_review, server, trial_results
from evolab.agents import evo, frame_suggest
from evolab.storage import Store, read_json, write_json
from test_frame_agents import message
from test_journey import complete_search


def suggestion_replay(options, *, receipt="r1"):
    def send(method, url, payload, timeout):
        if not any(row.get("type") == "function_call_output" for row in payload["input"]):
            output = [{"type": "function_call", "name": frame_suggest.TOOL, "call_id": "frame_receipt",
                       "arguments": json.dumps({"step_note": "Read the saved evidence comparisons."})}]
        else:
            output = [{"type": "message", "content": [{"type": "output_text", "text": json.dumps(
                {"receipts": [receipt], "options": options})}]}]
        return {"status": "completed", "model": "frame-fixture", "output": output,
                "usage": {"input_tokens": 100, "output_tokens": 30}}
    return send


def frame_replay(method, url, payload, timeout):
    properties = payload["text"]["format"]["schema"]["properties"]
    if "options" in properties or any(tool["name"] == frame_suggest.TOOL for tool in payload.get("tools", ())):
        return suggestion_replay(["A"])(method, url, payload, timeout)
    if "ready_for_synthesis" in properties:
        return message({"ready_for_synthesis": True})
    if "appraisal" in properties:
        criteria = ["interesting", "relevant"] + (["equity"] if "public_health" in json.dumps(payload["input"]) else [])
        return message({"appraisal": [{"criterion": item, "rating": "unknown", "reason":
            "Would the outcome change a decision for the planned population?", "quote": "", "receipts": ["r1"]}
            for item in criteria], "why_untested": [], "receipts": ["r1"]})
    issues = [{"kind": key, "severity": "moderate", "reason": reason, "quote": "", "receipts": ["r1"]}
              for key, reason in (("sampling", "Could selection change which groups the result applies to?"),
                                  ("measurement", "Could the assessment miss relevant changes?"),
                                  ("feasibility", "Can the study site supply the required records or materials?"))]
    return message({"issues": issues, "receipts": ["r1"]})


def check_report(store, project, context, action, **kwargs):
    """Scheduler replay. Real specialist and evidence validation are tested separately."""
    title = context["opportunity"]["title"]
    return {"status": "done", "by": "Hippo rules", "reason": "", "verdict": "partly answered",
            "verdict_reason": "The available study addressed a related question.", "verdict_receipts": ["map"],
            "ratings": {"novel": {"rating": "ok", "reason": "This is a related comparison.",
                                 "receipts": ["map"], "by": "Hippo rules"}},
            "why_untested": [], "issues": [], "routes": [],
            "receipts": [{"id": "map", "tool": "fixture", "title": title}]}


class FrameJobTests(unittest.TestCase):
    def setUp(self):
        self.workspace = tempfile.TemporaryDirectory()
        self.addCleanup(self.workspace.cleanup)
        self.store = Store(self.workspace.name)
        self.project = lifecycle.create(self.store, "Does light exposure change recall in mice?")
        fields = dict.fromkeys(lifecycle.FIELDS, "")
        fields.update(species="mouse", exposure="light exposure", outcomes="recall")
        self.project = lifecycle.confirm(self.store, self.project["id"], {"fields": fields, "query": "light AND recall"})
        self.project = complete_search(self.store, self.project)
        self.identifier = self.project["id"]
        self.pending = []
        for target in ("evolab.egress.open", "evolab.ai_gateway._transport"):
            mock = self.enterContext(patch(target, side_effect=AssertionError("Unexpected network call")))
            self.addCleanup(mock.assert_not_called)

        def enqueue(store, target, *args, **kwargs):
            context = copy_context()
            if kwargs.get("name") == "agent-step":
                context.run(target, *args)
            else:
                self.pending.append(lambda: context.run(target, *args))

        self.enterContext(patch("evolab.hosting.start_worker", side_effect=enqueue))
        with patch.object(server, "ThreadingHTTPServer") as http, patch("builtins.print"):
            server.serve(self.store, 8765)
        self.handler = http.call_args.args[1]

    def request(self, action="", payload=None, origin="http://localhost:8765"):
        from test_lifecycle import LifecycleTests

        return LifecycleTests.request(self, f"/{self.identifier}/frame{action}", payload, origin)

    def add(self, title, revision):
        status, state = self.request(payload={"action": "idea", "revision": revision, "title": title})
        self.assertEqual(status, 200, state)
        return state

    def test_http_background_check_progress_and_researcher_rating(self):
        self.assertFalse(self.request()[1]["job"])
        state = self.add("A different light exposure schedule", 0)
        state = self.add("A different recall assessment", state["revision"])
        request = {"revision": state["revision"]}
        self.assertEqual(self.request("/check", request, "https://example.invalid")[0], 400)
        status, started = self.request("/check", request)
        self.assertEqual(status, 202)
        self.assertEqual((started["job"]["status"], started["job"]["done"], started["job"]["total"]), ("running", 0, 2))
        self.assertEqual(self.request("/check", request)[1]["job"]["id"], started["job"]["id"])
        self.assertEqual(len(self.pending), 1)
        ref = state["pins"][0]["ref"]
        self.assertEqual(self.request("/challenge", {**request, "ref": ref})[0], 400)
        with patch("evolab.agents.frame_check.run", side_effect=check_report) as send:
            self.pending.pop()()
            self.assertEqual(send.call_count, 2)
        _, saved = self.request()
        self.assertEqual((saved["job"]["status"], saved["job"]["done"]), ("done", 2))
        baseline = saved["checks"][ref]
        options = {"ref": ref, "criterion": "novel", "rating": "weak", "reason": "The timing differs from our research aim.",
                   "fingerprint": baseline["fingerprint"]}
        self.assertEqual(self.request("/override", {**options, "reason": " "})[0], 400)
        self.assertEqual(self.request("/override", {**options, "fingerprint": "old"})[0], 400)
        status, state = self.request("/override", options)
        self.assertEqual(status, 200)
        self.assertEqual(state["checks"][ref]["ratings"], baseline["ratings"])
        self.assertEqual(state["checks"][ref]["overrides"]["novel"]["reason"], options["reason"])

    def test_changed_lens_discards_pending_result_and_marks_saved_check_stale(self):
        state = self.add("A different light exposure schedule", 0)
        ref = state["pins"][0]["ref"]
        with patch("evolab.agents.frame_check.run", side_effect=check_report):
            self.assertEqual(self.request("/check", {"revision": state["revision"]})[0], 202)
            self.pending.pop()()
            self.assertFalse(self.request()[1]["checks"][ref]["stale"])
            self.assertEqual(self.request("/check", {"revision": state["revision"]})[0], 202)
            frame.apply(self.store, self.identifier, {"action": "lens", "revision": state["revision"], "lens": "public_health"})
            self.pending.pop()()
        _, response = self.request()
        self.assertTrue(response["checks"][ref]["stale"])
        self.assertEqual(response["job"]["status"], "failed")

    def test_switching_back_restores_the_exact_report_and_judgement_for_that_lens(self):
        first = self.add("Compare follow-up attendance", 0)
        ref = first["pins"][0]["ref"]

        def switch(lens):
            status, state = self.request(payload={"action": "lens", "revision": self.request()[1]["revision"], "lens": lens})
            self.assertEqual(status, 200)
            return state

        def check(state):
            self.assertEqual(self.request("/check", {"revision": state["revision"]})[0], 202)
            self.pending.pop()()
            return self.request()[1]["checks"][ref]

        with patch("evolab.agents.frame_check.run", side_effect=check_report):
            original = check(first)
            switched = switch("public_health")
            self.assertTrue(switched["checks"][ref]["stale"])
            population = check(switched)
            self.assertNotEqual(original["fingerprint"], population["fingerprint"])
        restored = switch("clinical_lab")["checks"][ref]
        self.assertEqual(restored["fingerprint"], original["fingerprint"])
        self.assertFalse(restored["stale"])
        payload = {"ref": ref, "fingerprint": original["fingerprint"], "criterion": "novel", "rating": "weak",
                   "reason": "Review the specific comparison in the published source."}
        status, judged = self.request("/override", payload)
        self.assertEqual(status, 200)
        self.assertEqual(judged["checks"][ref]["overrides"]["novel"]["rating"], "weak")
        self.assertEqual(switch("public_health")["checks"][ref], population)
        self.assertEqual(switch("clinical_lab")["checks"][ref], judged["checks"][ref])

    def test_http_replays_check_and_challenge_in_explicit_project_scope(self):
        first = {"action": "idea", "revision": 0, "title": "A different light exposure schedule",
                 "fields": {"species": "mouse", "exposure": "light exposure", "outcomes": "recall",
                            "comparison": "ordinary handling", "time_frame": "end of follow-up"}}
        status, state = self.request(payload=first)
        self.assertEqual(status, 200, state)
        state = self.add("A different recall assessment", state["revision"])
        ref = state["pins"][0]["ref"]
        calls = []

        def pubmed(*args, **kwargs):
            calls.append(("PubMed", ai_gateway.current_scope()))
            return json.dumps({"esearchresult": {"idlist": [], "count": "0"}})

        def trials(*args, **kwargs):
            calls.append(("registry", ai_gateway.current_scope()))
            return {"studies": [], "totalCount": 0}

        with patch.object(frame_jobs, "FRAME_SEND", frame_replay), patch.object(pubmed_review, "_get", pubmed), \
                patch.object(trial_results, "_search", trials):
            self.request()
            self.assertFalse(calls)
            self.assertEqual(self.request("/check", {"revision": state["revision"]})[0], 202)
            self.pending.pop()()
            checked = self.request()[1]
            self.assertEqual(checked["checks"][ref]["status"], "done", checked["checks"][ref])
            self.assertEqual({name for name, _ in calls}, {"PubMed", "registry"})
            for _, ctx in calls:
                self.assertEqual(ctx.project_id, self.identifier)
                self.assertTrue(ctx.user_action and ctx.literature_search)
            calls.clear()
            self.assertEqual(self.request("/challenge", {"revision": state["revision"], "ref": ref})[0], 202)
            self.pending.pop()()
            challenged = self.request()[1]
            self.assertFalse(calls)
            self.assertEqual(challenged["pins"], checked["pins"])
            self.assertEqual(challenged["checks"], checked["checks"])
            self.assertEqual(len(challenged["challenges"][ref]["issues"]), 3)

    def test_interrupted_job_can_retry_without_losing_saved_check(self):
        state = self.add("A different light exposure schedule", 0)
        args = {"revision": state["revision"]}
        with patch("evolab.agents.frame_check.run", side_effect=check_report):
            self.assertEqual(self.request("/check", args)[0], 202)
            self.pending.pop()()
        saved = self.request()[1]
        path = frame.folder(self.store, self.project) / "job.json"
        job = read_json(path)
        write_json(path, {**job, "id": "a" * 24, "status": "running"})
        interrupted = self.request()[1]
        self.assertEqual(interrupted["job"]["status"], "failed")
        self.assertEqual(interrupted["checks"], saved["checks"])
        retry = self.request("/check", args)[1]
        self.assertEqual(retry["job"]["status"], "running")
        self.assertEqual(retry["checks"], saved["checks"])
        with patch("evolab.agents.frame_check.run", side_effect=check_report):
            self.pending.pop()()

    def test_provider_replay_prepins_only_receipted_options_and_records_feed(self):
        state = self.request()[1]
        self.assertTrue(state["recommendations"])
        with patch.object(frame_jobs, "FRAME_SEND", suggestion_replay(["A"])):
            self.assertEqual(self.request("/suggest", {"revision": state["revision"]})[0], 202)
            self.pending.pop()()
        _, saved = self.request()
        self.assertEqual(saved["job"]["status"], "done")
        self.assertEqual([item["ref"] for item in saved["pins"]], [state["recommendations"][0]["ref"]])
        self.assertTrue(saved["pins"][0]["receipts"][0]["quote"])
        self.assertEqual(saved["pins"][0]["pinned_by"], "Drafted by AI · check before relying")
        from test_lifecycle import LifecycleTests

        _, activity = LifecycleTests.request(self, f"/{self.identifier}/agents")
        run = activity["runs"][0]
        self.assertEqual(run["frame_trigger"], "frame_suggest")
        self.assertEqual(run["receipts"][0]["tool"], frame_suggest.TOOL)
        self.assertEqual(self.request("/suggest", {"revision": saved["revision"]})[0], 400)

    def test_invalid_suggestion_never_pins(self):
        with patch.object(frame_jobs, "FRAME_SEND", suggestion_replay(["A"], receipt="invented")):
            self.assertEqual(self.request("/suggest", {"revision": 0})[0], 202)
            self.pending.pop()()
        _, saved = self.request()
        self.assertEqual(saved["job"]["status"], "failed")
        self.assertEqual(saved["pins"], [])
