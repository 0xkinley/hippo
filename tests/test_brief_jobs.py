"""Offline HTTP and agent-loop coverage for the brief writer and its handoff."""

from contextvars import copy_context
import json
import tempfile
import unittest
from unittest.mock import patch

from evolab import ai_gateway, brief_jobs, journey, journey_paper, lifecycle, server, study_brief
from evolab.agents import brief_writer, evo
from evolab.storage import Store
from test_frame_agents import message
from test_journey import complete_search
import test_lifecycle


def brief_replay(method, url, payload, timeout):
    if brief_writer.INPUT in {tool["name"] for tool in payload.get("tools", ())}:
        return {"status": "completed", "model": "brief-fixture", "output": [
            {"type": "function_call", "name": brief_writer.INPUT, "call_id": "read_brief_context",
             "arguments": json.dumps({"step_note": "Read the selected gap and saved evidence."})}],
                "usage": {"input_tokens": 100, "output_tokens": 30}}
    fields = dict.fromkeys(brief_writer.QUESTION_FIELDS, "")
    fields.update(species="mouse", population="Adult mice", exposure="Light exposure", comparison="Ordinary handling",
                  outcomes="Recall score", time_frame="At follow-up")
    primary = {"name": "Recall score", "definition": "Correct choices on the recall task",
               "measurement": "Score the recall task using a blinded assessment", "timing": "At follow-up"}
    draft = {"title": "Light exposure and recall", "question": fields, "primary_outcome": primary,
             "hypothesis": "Light exposure is expected to improve recall compared with ordinary handling.",
             "secondary_outcomes": ["Attention score"], "route": "animal_experiment",
             "what_it_can_show": "Random allocation allows the effect of exposure to be estimated in this setting.",
             "prior_refs": [], "known_pitfalls": [], "data_or_resources_needed": ["Recall task equipment"],
             "approvals": ["Animal ethics review"], "why_this_brief": "This design tests whether light alters recall."}
    other = {**draft, "title": "Recall in existing records", "route": "user_data",
             "what_it_can_show": "Existing records can show an association between exposure and recall.",
             "data_or_resources_needed": ["Records with recall results"], "approvals": ["Permission to reuse the records"]}
    return message({"receipts": ["r1"], "variants": [draft, other]})


def seed_brief_gap(store):
    project = lifecycle.create(store, "Does light exposure change recall in mice?")
    fields = dict.fromkeys(lifecycle.FIELDS, "")
    fields.update(species="mouse", population="Adult mice", exposure="Light exposure",
                  comparison="Ordinary handling", outcomes="Recall score", time_frame="Day 27")
    project = lifecycle.confirm(store, project["id"], {"fields": fields, "query": "light AND recall"})
    return complete_search(store, project)


class BriefJobTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.store = Store(workspace.name)
        project = seed_brief_gap(self.store)
        self.identifier = project["id"]
        for target in ("evolab.egress.open", "evolab.ai_gateway._transport"):
            mock = self.enterContext(patch(target, side_effect=AssertionError("Unexpected network call")))
            self.addCleanup(mock.assert_not_called)
        self.pending = []
        self.contexts = []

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
        status, result = self.request("", {"action": "idea", "revision": 0, "title": "Light and recall",
                                           "fields": project["question_structured"]})
        self.assertEqual(status, 200, result)
        status, result = self.request("", {"action": "choose", "revision": result["revision"], "ref": result["pins"][0]["ref"]})
        self.assertEqual(status, 200, result)

        def send(*args):
            self.contexts.append(ai_gateway.current_scope())
            payload = args[2]
            self.assertFalse(payload.get("tools"))
            self.assertIn(brief_writer.INPUT, json.dumps(payload["input"]))
            self.assertIn("Light and recall", json.dumps(payload["input"]))
            return brief_replay(*args)
        self.send = self.enterContext(patch.object(brief_jobs, "BRIEF_SEND", side_effect=send))

    def request(self, action="/brief", payload=None):
        return test_lifecycle.LifecycleTests.request(self, f"/{self.identifier}/frame{action}", payload, "http://localhost:8765")

    def mutate(self, action, **fields):
        revision = self.request()[1]["revision"]
        return self.request(payload={"action": action, "revision": revision, **fields})

    def generate(self, **options):
        revision = self.request()[1]["revision"]
        return self.request("/brief/generate", {"revision": revision, **options})

    def send_three(self, method, url, payload, timeout, *, problem=None):
        reply = brief_replay(method, url, payload, timeout)
        content = reply["output"][0]["content"][0]
        output = json.loads(content["text"])
        first, second = output["variants"]
        for brief in (first, second):
            brief.pop("question")
            brief["hypothesis"] = "higher"
            brief["primary_outcome"]["timing"] = "Day 27"
        third = {**first, "title": "Light exposure and attention", "secondary_outcomes": [],
                 "primary_outcome": {**first["primary_outcome"], "name": "Attention score",
                                     "definition": "Correct responses to a cue",
                                     "measurement": "Use a blinded attention task"}}
        output["variants"] = {"first": first, "second": second, "third": third}
        if problem == "missing":
            del output["variants"]["third"]
        elif problem == "duplicate":
            third["primary_outcome"]["name"] = "Recall metric"
        elif problem == "number":
            third["primary_outcome"]["timing"] = "Day 28"
        elif problem == "route":
            second["title"] = "Recall scores using public datasets"
        content["text"] = json.dumps(output)
        return reply

    def test_exact_target_keeps_saved_scope_and_assessment_timing(self):
        self.send.side_effect = lambda *args: self.send_three(*args)
        for target in (True, None, 2, 3.0):
            self.assertEqual(self.generate(target_count=target)[0], 400)
        status, result = self.generate(target_count=3)
        self.assertEqual(status, 202, result)
        self.assertEqual(self.generate()[0], 400)
        self.assertEqual(self.generate(target_count=3)[1]["job"]["id"], result["job"]["id"])
        self.assertEqual(len(self.pending), 1)
        self.pending.pop()()

        state = self.request()[1]
        self.assertEqual(state["job"]["status"], "done", state)
        self.assertEqual(len(state["variants"]), 3)
        self.assertEqual(self.send.call_count, 1)
        wire = self.send.call_args.args[2]["text"]["format"]["schema"]["properties"]["variants"]
        self.assertEqual(wire["required"], ["first", "second", "third"])
        for option in state["variants"]:
            brief = option["brief"]
            self.assertEqual(brief["question"]["exposure"], "Light exposure")
            self.assertEqual(brief["question"]["comparison"], "Ordinary handling")
            self.assertEqual(brief["question"]["outcomes"], brief["primary_outcome"]["name"])
            self.assertEqual(brief["primary_outcome"]["timing"], "Day 27")
            self.assertEqual(brief["hypothesis"], brief_writer.HYPOTHESES["higher"])

    def test_exact_target_rejects_missing_duplicate_or_unsupported_alternatives(self):
        for problem in ("missing", "duplicate", "number"):
            with self.subTest(problem=problem):
                self.send.side_effect = lambda *args: self.send_three(*args, problem=problem)
                self.assertEqual(self.generate(target_count=3)[0], 202)
                self.pending.pop()()
                result = self.request()[1]
                self.assertEqual(result["job"]["status"], "failed")
                self.assertEqual(result["variants"], [])
                self.assertIsNotNone(result["fallback"])

    def test_exact_target_rejects_public_datasets_mislabeled_as_researcher_data(self):
        self.send.side_effect = lambda *args: self.send_three(*args, problem="route")
        self.assertEqual(self.generate(target_count=3)[0], 202)
        self.pending.pop()()
        result = self.request()[1]
        self.assertEqual(result["job"]["status"], "failed")
        self.assertEqual(result["variants"], [])

    def test_generate_poll_lock_and_paper_handoff(self):
        self.assertEqual(self.request()[1]["job"]["remaining"], 3)
        self.send.assert_not_called()
        status, result = self.generate()
        self.assertEqual(status, 202, result)
        self.assertEqual((result["job"]["status"], result["job"]["remaining"]), ("running", 2))
        self.assertEqual(self.generate()[1]["job"]["id"], result["job"]["id"])
        self.assertEqual(len(self.pending), 1)
        self.pending.pop()()
        _, finished = self.request()
        self.assertEqual(finished["job"]["status"], "done", finished)
        self.assertEqual(len(finished["variants"]), 2)
        for variant in finished["variants"]:
            self.assertEqual(variant["brief"]["smallest_meaningful_difference"], {"value": None, "unit": "", "unknown": False})
        self.assertTrue(all(ctx.user_action and ctx.project_id == self.identifier for ctx in self.contexts))
        status, started = self.mutate("start", variant_id=finished["variants"][0]["id"])
        self.assertEqual(status, 200, started)
        self.assertEqual(self.mutate("lock", confirm=True)[0], 400)
        draft = started["draft"]["brief"]
        draft["smallest_meaningful_difference"]["unknown"] = True
        self.assertEqual(self.mutate("edit", brief=draft)[0], 200)
        status, result = self.mutate("lock", confirm=True)
        self.assertEqual(status, 200, result)
        project = lifecycle.load(self.store, self.identifier)
        artifact = journey.artifacts(self.store, project)["frame"]
        self.assertEqual(artifact["fingerprint"], result["active"]["fingerprint"])
        self.assertTrue(journey.handoff(self.store, project, "frame")["ready"])
        preview = journey_paper.preview(self.store, project, "frame")["sections"][0]["paragraphs"]
        self.assertTrue(any(draft["hypothesis"] in section["text"] for section in preview))
        self.assertTrue(any(section["by"].startswith("fixture") for section in preview), preview)
        runs = evo.feed(self.store, project)["runs"]
        self.assertTrue(any(run.get("frame_trigger") == "frame_brief" and run["status"] == "done" for run in runs))
        status, result = self.mutate("reopen")
        self.assertEqual(status, 200, result)
        self.assertFalse(journey.handoff(self.store, lifecycle.load(self.store, self.identifier), "frame")["ready"])
        self.assertEqual(result["versions"][0]["fingerprint"], artifact["fingerprint"])

    def test_late_reply_cannot_replace_user_draft_and_daily_cap_applies(self):
        self.assertEqual(self.generate()[0], 202)
        status, result = self.mutate("start", variant_id="form")
        self.assertEqual(status, 200, result)
        identifier = result["draft"]["id"]
        self.pending.pop()()
        _, result = self.request()
        self.assertEqual(result["job"]["status"], "failed")
        self.assertEqual(result["draft"]["id"], identifier)
        self.assertEqual(result["variants"], [])
        for _ in range(2):
            self.assertEqual(self.generate()[0], 202)
            self.pending.pop()()
        self.assertEqual(self.generate()[0], 400)
        self.assertEqual(self.request()[1]["job"]["remaining"], 0)
        self.assertEqual(study_brief.state(self.store, lifecycle.load(self.store, self.identifier))["draft"]["id"], identifier)

    def test_provider_failure_leaves_editable_form(self):
        self.send.side_effect = OSError("Fixture transport unavailable")
        self.assertEqual(self.generate()[0], 202)
        self.pending.pop()()
        _, result = self.request()
        self.assertEqual(result["job"]["status"], "failed")
        self.assertEqual(result["variants"], [])
        self.assertEqual(result["fallback"]["by"], "hippo editable form")
        self.assertEqual(self.mutate("start", variant_id="form")[0], 200)

    def test_runtime_rejects_bad_json_and_unverified_source_aliases(self):
        def invalid_reply(kind):
            def send(method, url, payload, timeout):
                reply = brief_replay(method, url, payload, timeout)
                turn = reply["output"][0]
                if turn["type"] == "message":
                    content = turn["content"][0]
                    if kind == "json":
                        content["text"] = "{invalid"
                    else:
                        result = json.loads(content["text"])
                        result["variants"][0]["prior_refs"] = ["T"]
                        content["text"] = json.dumps(result)
                return reply
            return send

        for kind in ("json", "source"):
            with self.subTest(kind=kind):
                self.send.side_effect = invalid_reply(kind)
                self.assertEqual(self.generate()[0], 202)
                self.pending.pop()()
                result = self.request()[1]
                self.assertEqual(result["job"]["status"], "failed")
                self.assertEqual(result["variants"], [])
                self.assertIsNotNone(result["fallback"])
