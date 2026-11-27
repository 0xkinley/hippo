from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch

from evolab import ai_gateway, lifecycle, storage
from evolab.agents import evo, runtime, validation
from evolab.agents.tools import REGISTRY, ToolResult


FIXTURES = Path(__file__).with_name("agent_fixtures")
SAMPLE = json.loads((FIXTURES / "runtime-summary.json").read_text())
FINAL = json.loads(SAMPLE[1]["output"][0]["content"][0]["text"])


def call(tool_name, **args):
    return {"type": "function_call", "name": tool_name, "arguments": json.dumps(args)}


def calls(*items):
    return dict(SAMPLE[0], output=list(items))


def answer(payload):
    return dict(SAMPLE[1], output=[{"type": "message", "content": [{"type": "output_text", "text": json.dumps(payload)}]}])


class Replay:
    def __init__(self, turns):
        self.turns = iter(deepcopy(turns))
        self.requests = []

    def __call__(self, method, url, payload, timeout):
        self.requests.append(payload)
        return next(self.turns)


class AgentRuntimeTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = storage.Store(temp.name)
        self.project = lifecycle.create(self.store, "Does light affect sleep in two groups?")["id"]
        self.env = patch.dict(os.environ, {"EVOLAB_AI_PROVIDER":"openai", "EVOLAB_AI_CALLS_PER_MINUTE_PER_USER":"100",
                                          "EVOLAB_AI_INPUT_USD_PER_MILLION":"0.40",
                                          "EVOLAB_AI_OUTPUT_USD_PER_MILLION":"1.60"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.guard = patch.object(ai_gateway, "_transport", side_effect=AssertionError("Unexpected live model"))
        self.transport_guard = self.guard.start()
        self.addCleanup(self.guard.stop)

    def execute(self, turns=SAMPLE, *, spec=evo.SUMMARISER, transport=None, **kwargs):
        self.send = transport or Replay(turns)
        return runtime.run_agent(spec, "Summarise the record.", {}, store=self.store, project=self.project,
                                 user="researcher", transport=self.send, **kwargs)

    def test_replay_uses_native_gateway_and_only_stores_public_step_notes(self):
        run = self.execute()
        self.assertEqual(run["status"], "done", run)
        self.assertEqual(run["output"], FINAL)
        path = runtime.run_path(self.store, self.project, run["id"])
        self.assertEqual(storage.read_json(path), run)
        self.assertNotIn("FIXTURE-PRIVATE-REASONING", path.read_text())
        self.assertEqual(run["receipts"][0]["value"]["question"], "Does light affect sleep in two groups?")
        action, = [r for r in run["steps"] if r["tool"]]
        self.assertEqual(action["step_note"], "Reading the project overview.")
        self.assertEqual(len(action["result_digest"]), 64)
        self.assertGreater(run["cost_usd"], 0)
        self.assertGreater(run["input_tokens"], 0)
        self.assertTrue(all(p["store"] is False for p in self.send.requests))
        self.assertEqual(self.send.requests[0]["tools"][0]["type"], "function")
        self.assertTrue(any(m.get("type") == "function_call_output" for m in self.send.requests[1]["input"] if isinstance(m, dict)))
        self.transport_guard.assert_not_called()

    def test_bad_arguments_and_unavailable_tools_return_errors_without_executing(self):
        bad = calls(call("publish", confirm=True), call("get_project", section="overview", extra="abc", step_note="Read."))
        final = deepcopy(FINAL)
        final["findings"][0]["receipts"] = ["r3"]
        run = self.execute([bad, SAMPLE[0], answer(final)])
        self.assertEqual(run["status"], "done", run["reason"])
        self.assertEqual([s["status"] for s in run["steps"] if s["tool"]], ["error", "error", "done"])
        self.assertEqual(len(run["receipts"]), 1)
        self.assertIn("tool_error", json.dumps(self.send.requests[1]["input"]))

    def test_unsupported_number_receipt_credit_or_schema_can_be_repaired(self):
        for field in ("headline", "next_action", "findings", "receipt", "agent", "shape"):
            with self.subTest(field=field):
                bad = deepcopy(FINAL)
                if field in ("headline", "next_action"):
                    bad[field] = "There were 318 findings."
                elif field == "findings":
                    bad["findings"][0]["text"] = "There were twenty-one groups."
                elif field == "receipt":
                    bad["findings"][0]["receipts"] = ["invented"]
                elif field == "agent":
                    bad["findings"][0]["agent"] = "evo"
                else:
                    del bad["next_action"]
                run = self.execute([SAMPLE[0], answer(bad), SAMPLE[1]])
                self.assertEqual(run["status"], "done", run["reason"])
                self.assertEqual(len(self.send.requests), 3)
                self.assertTrue(run["warnings"])
        run = self.execute([SAMPLE[0], *[answer({"invalid":True})] * 3])
        self.assertEqual((run["status"], run["output"]), ("failed", None))
        self.assertEqual(len(self.send.requests), 4)
        self.assertEqual(run["final_draft"], {})
        self.assertIn("two repairs", run["reason"])

    def test_repair_receives_all_errors_and_rejected_draft_as_untrusted_data(self):
        bad = deepcopy(FINAL)
        bad["findings"][0].update(text="There were 27 outcomes.", receipts=["r1", "r12"])
        bad["next_action"] = "Review 43 outcomes."
        def specialist(draft, receipts):
            return ["headline: use the overview heading."] if draft == bad else []
        run = self.execute([SAMPLE[0], answer(bad), answer(bad), SAMPLE[1]],
                           spec=replace(evo.SUMMARISER, validate_output=specialist))
        self.assertEqual(run["status"], "done", run["reason"])
        self.assertEqual(run["final_draft"], FINAL)
        for payload in self.send.requests[-2:]:
            block = payload["input"][-1]
            self.assertEqual(block["role"], "user")
            self.assertNotIn("There were 27 outcomes", payload["instructions"])
            for part in ("rejected_draft", "There were 27 outcomes.", "number 27", "number 43",
                         "receipt r12 does not exist", "use the overview heading"):
                self.assertIn(part, block["content"])

    def test_synthesis_and_repair_are_strong_and_tool_calls_are_fast(self):
        handoff = answer({"ready_for_synthesis": True})
        bad = {**FINAL, "headline": "Review 738 estimates."}
        spec = replace(evo.SUMMARISER, synthesis_tier="strong")
        with patch.dict(os.environ, {"EVOLAB_AI_MODEL_FAST":"gpt-4.1-mini", "EVOLAB_AI_MODEL_STRONG":"gpt-4.1"}):
            run = self.execute([SAMPLE[0], handoff, answer(bad), handoff, SAMPLE[1]], spec=spec)
        self.assertEqual(run["status"], "done", run["reason"])
        self.assertEqual([p["model"] for p in self.send.requests],
                         ["gpt-4.1-mini","gpt-4.1-mini","gpt-4.1","gpt-4.1-mini","gpt-4.1"])
        self.assertEqual([bool(p["tools"]) for p in self.send.requests], [True, True, False, True, False])

    def test_provider_failure_records_only_http_status_and_stops(self):
        def unavailable(*args):
            raise ai_gateway.ProviderUnavailable(503)
        run = self.execute(transport=unavailable)
        step, = run["steps"]
        self.assertEqual((run["status"], step["status"], step["provider_http_status"]), ("failed", "error", 503))
        self.assertIsNone(run.get("final_draft"))
        self.assertEqual(run["usage_source"], "reserved_maximum")

    def test_uncertain_run_tokens_are_unavailable_to_the_owner(self):
        from evolab import owner_metering
        account = ai_gateway._identity("researcher")
        # Use the signed hosting layout so the owner report reads both ledger and run files.
        root = self.store.root
        self.store = storage.Store(root / "users" / account)
        self.project = lifecycle.create(self.store, "Does light affect sleep in two groups?")["id"]
        uncertain = deepcopy(SAMPLE)
        uncertain[0].pop("usage")
        owner = "owner@example.org"
        with ai_gateway.scope(self.store.root, self.project, account, root), patch.dict(os.environ, {"EVOLAB_OWNER_EMAILS": owner}):
            run = self.execute(uncertain)
            self.assertEqual((run["status"], run["usage_source"]), ("done", "reserved_maximum"))
            usage = owner_metering.report(root, owner)
            saved, = usage["runs"]
            for row in (saved, usage["days"][0]):
                self.assertIsNone(row["input_tokens"])
                self.assertIsNone(row["output_tokens"])
            self.assertGreater(saved["cost_usd"], 0)
            # An older run has no source marker. Its day's incomplete receipts cannot establish its counts.
            run.pop("usage_source")
            storage.write_json(runtime.run_path(self.store, self.project, run["id"]), run)
            self.assertIsNone(owner_metering.report(root, owner)["runs"][0]["input_tokens"])

    def test_protected_drafts_are_never_sent_back_or_persisted(self):
        for key, value in (("headline","sk-proj-" + "x"*24), ("patient_rows",[{"arm":"canary-row"}])):
            bad = {**FINAL, key: value}
            run = self.execute([SAMPLE[0], answer(bad)])
            self.assertEqual(run["status"], "failed")
            self.assertIsNone(run["final_draft"])
            self.assertEqual(len(self.send.requests), 2)
            self.assertNotIn(json.dumps(value), json.dumps(run))

    def test_limits_prevent_dispatch_or_preserve_partial_evidence(self):
        for limits in ({"max_steps":0}, {"max_tool_calls":0}, {"max_usd":0}, {"max_usd":0.000000001}, {"timeout_s":0}):
            with self.subTest(limits=limits):
                run = self.execute(spec=replace(evo.SUMMARISER, **limits))
                self.assertEqual(run["status"], "incomplete")
                self.assertEqual(len(self.send.requests), 0)
        run = self.execute(spec=replace(evo.SUMMARISER, max_steps=1))
        self.assertEqual((run["status"], len(run["receipts"])), ("incomplete", 1))
        run = self.execute([calls(SAMPLE[0]["output"][1], SAMPLE[0]["output"][1])],
                           spec=replace(evo.SUMMARISER, max_tool_calls=1))
        self.assertEqual((run["status"], len(run["receipts"])), ("incomplete", 1))
        with patch.dict(os.environ, {"EVOLAB_AI_DAILY_USD_PER_USER":"0.000000001"}):
            run = self.execute()
            self.assertEqual((run["status"], len(self.send.requests)), ("incomplete", 0))

    def test_stops_on_next_boundary_and_recovers_interrupted_run(self):
        run = runtime.initialise_run(evo.SUMMARISER, "Summarise the record.", {}, store=self.store,
                                     project=self.project, user="researcher")
        def stopping(*_):
            runtime.stop_run(self.store, self.project, run["id"])
            return SAMPLE[0]
        result = self.execute(transport=stopping, run_id=run["id"])
        self.assertEqual((result["status"], result["receipts"]), ("stopped", []))
        pending = runtime.initialise_run(evo.SUMMARISER, "Summarise the record.", {}, store=self.store,
                                         project=self.project, user="researcher")
        self.assertEqual(runtime.recover_run(self.store, self.project, pending["id"])["status"], "interrupted")

    def test_live_wall_limit_even_if_a_provider_ignores_timeout(self):
        release = threading.Event()
        finished = threading.Event()
        captured = {}
        def slow(*args):
            captured["timeout"] = args[-1]
            release.wait(3)
            return SAMPLE[0]
        original_turn = ai_gateway.agent_turn
        def settle(*args, **kwargs):
            try:
                return original_turn(*args, **kwargs)
            finally:
                finished.set()
        try:
            with patch.object(ai_gateway, "agent_turn", settle):
                start = time.monotonic()
                result = self.execute(transport=slow, spec=replace(evo.SUMMARISER, timeout_s=0.25))
                self.assertEqual(result["status"], "incomplete")
                self.assertLess(time.monotonic()-start, 1.5)
                self.assertLessEqual(captured["timeout"], 0.25)
                release.set()
                self.assertTrue(finished.wait(3))
                saved = runtime.load_run(self.store, self.project, result["id"])
                self.assertEqual(saved["usage_source"], "provider")
                for key in ("input_tokens", "output_tokens"):
                    self.assertEqual(saved[key], SAMPLE[0]["usage"][key])
        finally:
            release.set()

    def test_minute_wait_preserves_agent_turn_time_and_allows_stop(self):
        for stop in (False, True):
            with self.subTest(stop=stop):
                # A distinct identity/workspace clock window for each run.
                clock = [2000.0 if stop else 1000.0]
                run = runtime.initialise_run(evo.SUMMARISER, "Summarise the record.", {}, store=self.store,
                                             project=self.project, user="researcher")
                observed = []
                def advance(seconds):
                    saved = runtime.load_run(self.store, self.project, run["id"])
                    self.assertEqual(saved["status"], "running")
                    observed.append(saved["rate_limit_message"])
                    if stop:
                        runtime.stop_run(self.store, self.project, run["id"])
                    clock[0] += seconds
                with patch.dict(os.environ, {"EVOLAB_AI_CALLS_PER_MINUTE_PER_USER":"1"}), \
                     patch.object(ai_gateway, "time", side_effect=lambda:clock[0]), \
                     patch.object(runtime, "monotonic", side_effect=lambda:clock[0]), \
                     patch.object(ai_gateway, "sleep", side_effect=advance):
                    result = self.execute(run_id=run["id"], spec=replace(evo.SUMMARISER, timeout_s=5))
                self.assertIn(ai_gateway.RATE_MESSAGE, observed[0])
                self.assertEqual(result["status"], "stopped" if stop else "done", result["reason"])
                self.assertNotIn("rate_limit_until", result)
                self.assertEqual(len(result["receipts"]), 1)
                self.assertEqual(len(self.send.requests), 1 if stop else 2)

    def test_parallel_children_exclude_overlapping_rate_wait_once_from_parent(self):
        clock = [0]

        def new_run(name, parent=None):
            return runtime._Run(replace(evo.SUMMARISER, timeout_s=20), self.store.root / (name + ".json"),
                                {"status": "running", "finished": None}, parent)

        with patch.object(runtime, "monotonic", side_effect=lambda: clock[0]):
            parent = new_run("parent")
            first, second = new_run("first", parent), new_run("second", parent)
            clock[0] = 2
            with first.waiting(ai_gateway._CapacityWindow(60, ai_gateway.RATE_MESSAGE)):
                clock[0] = 5
                with second.waiting(ai_gateway._CapacityWindow(65, ai_gateway.DAILY_MESSAGE)):
                    self.assertEqual(storage.read_json(parent.path)["rate_limit_until"], 60)
                    clock[0] = 12
                self.assertEqual(parent.record["rate_limit_until"], 60)
                clock[0] = 15
            self.assertEqual((parent.deadline, first.deadline, second.deadline), (33, 33, 27))
            self.assertTrue(all("rate_limit_until" not in storage.read_json(r.path) for r in (parent, first, second)))

    def test_monthly_wait_preserves_remaining_steps_spend_and_deadline(self):
        clock = [datetime(2028, 12, 31, 18, tzinfo=timezone.utc).timestamp()]
        spec = replace(evo.SUMMARISER, max_steps=2, max_usd=.03, timeout_s=5)
        run = runtime.initialise_run(spec, "Summarise the record.", {}, store=self.store,
                                     project=self.project, user="researcher")
        waits = []
        def new_month(_seconds):
            saved = runtime.load_run(self.store, self.project, run["id"])
            waits.append(saved["rate_limit_message"])
            self.assertEqual(len(saved["receipts"]), 1)
            self.assertEqual(saved["tree_cost_usd"], .01)
            clock[0] = saved["rate_limit_until"]
        with (patch.dict(os.environ, {"EVOLAB_AI_MONTHLY_USD_TOTAL": ".01"}),
              patch.object(ai_gateway, "_nano_cost", return_value=10_000_000),
              patch.object(ai_gateway, "time", lambda: clock[0]),
              patch.object(runtime, "monotonic", lambda: clock[0]),
              patch.object(ai_gateway, "sleep", new_month)):
            result = self.execute(run_id=run["id"], spec=spec)
        self.assertEqual((result["status"], len(self.send.requests), result["tree_cost_usd"]), ("done", 2, .02))
        self.assertEqual(waits, [ai_gateway.MONTHLY_MESSAGE + " This task will continue automatically."])
        self.assertNotIn("rate_limit_message", result)

    def test_parallel_tools_observe_parallel_limit_and_count_each_receipt(self):
        tool = REGISTRY["get_project"]
        entered = threading.Barrier(2, timeout=2)
        def handler(ctx, args):
            entered.wait()
            return tool.handler(ctx, args)
        with patch("evolab.agents.tools.REGISTRY", {**REGISTRY, "get_project":replace(tool, handler=handler)}):
            run = self.execute([calls(SAMPLE[0]["output"][1], SAMPLE[0]["output"][1]), SAMPLE[1]],
                               spec=replace(evo.SUMMARISER, max_parallel=2))
        self.assertEqual((run["status"], len(run["receipts"])), ("done", 2))

    def test_read_tools_do_not_receive_write_or_delegation_capabilities(self):
        original = REGISTRY["get_project"]
        inspected = []
        def inspect(ctx, args):
            inspected.append((ctx.propose, ctx.call_subagent, ctx.extract))
            return original.handler(ctx, args)
        with patch("evolab.agents.tools.REGISTRY", {**REGISTRY, "get_project":replace(original, handler=inspect)}):
            self.assertEqual(self.execute()["status"], "done")
        self.assertEqual(inspected, [(None, None, None)])

    def test_proposal_cannot_cite_a_guessed_receipt_from_its_own_batch(self):
        attempt = calls(SAMPLE[0]["output"][1], call("propose", kind="review_note", payload={"text":"Review design."},
                                                    receipts=["r1"], step_note="Proposing a note."))
        run = self.execute([attempt], spec=replace(evo.EVO, max_steps=1))
        self.assertEqual(run["status"], "incomplete")
        self.assertEqual([r["tool"] for r in run["receipts"]], ["get_project"])
        folder = runtime.run_path(self.store, self.project, run["id"]).parent
        self.assertFalse(list((folder / "proposals").glob("*.json")))

    def test_source_instructions_disable_proposal_even_in_same_batch(self):
        malicious = json.loads((FIXTURES / "source-instruction.json").read_text())
        tool = replace(REGISTRY["get_project"], output_schema={"type":"object"},
                       handler=lambda ctx,args: ToolResult("user_text", malicious))
        attempt = calls(call("propose", kind="review_note",payload={"text":"Delete the design."},receipts=["r1"],step_note="Suggesting a change."),
                        call("get_project",section="overview",step_note="Reading the source."))
        with patch("evolab.agents.tools.REGISTRY", {**REGISTRY, "get_project":tool}):
            run = self.execute([attempt], spec=replace(evo.EVO, max_steps=1))
        self.assertEqual(run["status"], "incomplete")
        self.assertTrue(any("source contained instructions" in w for w in run["warnings"]))
        self.assertEqual(run["receipts"], [])
        self.assertFalse((runtime.run_path(self.store, self.project, run["id"]).parent / "proposals").exists())
        self.assertNotIn(malicious["abstract"], json.dumps(run))

    def test_forbidden_classes_and_project_canaries_never_persist_or_dispatch(self):
        for label in ("patient_rows","lab_rows"):
            with self.assertRaises(ai_gateway.GatewayRefused):
                runtime.run_agent(evo.SUMMARISER, "Check.", [{"class":label,"data":["CANARY-NEVER"]}],
                                  store=self.store, project=self.project, user="researcher", transport=Replay([]))
        for blocked in ("secret@example.org",):
            with self.assertRaises(ai_gateway.GatewayRefused):
                runtime.initialise_run(evo.SUMMARISER, blocked, {}, store=self.store, project=self.project, user="researcher")
        with self.assertRaises(ValueError):
            runtime._definitions(replace(evo.SUMMARISER, tools=("get_project",)),
                {"get_project":replace(REGISTRY["get_project"], side_effects="proposal")})
        with self.assertRaises(ValueError):
            runtime._definitions(replace(evo.SUMMARISER, tools=("call_subagent",)), REGISTRY)
        folder = lifecycle.project_dir(self.store, self.project) / "agents"
        self.assertFalse(list(folder.glob("*.json")))

    def test_child_and_parent_share_cost_and_step_caps(self):
        delegate = calls(call("call_subagent", name="project_summariser", goal="Read the study overview.",
                              step_note="Asking the project summariser."))
        run = self.execute([delegate, *SAMPLE, SAMPLE[1]], spec=evo.EVO, subagents=evo.SPECIALISTS)
        self.assertEqual(run["status"], "done", run)
        child = runtime.load_run(self.store, self.project, run["children"][0])
        self.assertEqual(child["parent_run"], run["id"])
        self.assertEqual(run["receipts"][0]["value"]["run_id"], child["id"])
        self.assertAlmostEqual(run["tree_cost_usd"], child["cost_usd"] + run["cost_usd"])
        with patch.object(ai_gateway, "_nano_cost", return_value=120_000_000):
            run = self.execute([delegate], spec=replace(evo.EVO, max_usd=0.18), subagents=evo.SPECIALISTS)
        self.assertEqual((len(self.send.requests), run["status"]), (1, "incomplete"))
        self.assertEqual(run["tree_cost_usd"], 0.12)
        self.assertEqual(runtime.load_run(self.store, self.project, run["children"][0])["status"], "incomplete")
        run = self.execute([delegate, SAMPLE[0]], spec=replace(evo.EVO, max_steps=2), subagents=evo.SPECIALISTS)
        self.assertEqual((len(self.send.requests), run["status"]), (2, "incomplete"))

    def test_low_budget_context_allows_only_one_specialist(self):
        child = call("call_subagent", name="project_summariser", goal="Summarise the project.", step_note="Requesting a summary.")
        send = Replay([calls(child, child), *SAMPLE, SAMPLE[1]])
        result = runtime.run_agent(evo.EVO, "Review this project.", {"budget":"Limited"}, store=self.store,
                                   project=self.project, user="researcher", transport=send, subagents=evo.SPECIALISTS)
        self.assertEqual(len(result["children"]), 1)
        self.assertIn("most relevant specialist", result["warnings"][0])
        self.assertEqual(result["status"], "done", result)

    def test_registered_canary_in_tool_output_or_step_note_never_reaches_transcript(self):
        marker = "CANARY-71-sensitive-source"
        ai_gateway.save_canaries(self.store.root, self.project, [marker])
        with self.assertRaises(ai_gateway.GatewayRefused):
            runtime.run_agent(evo.SUMMARISER, marker, {}, store=self.store, project=self.project,
                              user="researcher", transport=Replay([]))
        tool = replace(REGISTRY["get_project"], output_schema={"type":"object"},
                       handler=lambda ctx,args: ToolResult("user_text", {"question":marker}))
        unsafe_note = calls(call("get_project", section="overview", step_note=marker))
        with patch("evolab.agents.tools.REGISTRY", {**REGISTRY, "get_project":tool}):
            run = self.execute([unsafe_note, SAMPLE[0]], spec=replace(evo.SUMMARISER, max_steps=2))
        self.assertEqual(run["receipts"], [])
        self.assertNotIn(marker, json.dumps(run))
        self.assertNotIn(marker, json.dumps(self.send.requests))

    def test_qualified_clinical_bound_cannot_be_cited_as_an_exact_count_or_p_value(self):
        record = {"value":{"events":"<5", "p_band":"p<0.05", "comparison":"≥4"}}
        for unsafe in ("There were 5 events.", "p = 0.05.", "The study reports four.", "p > 0.05"):
            with self.subTest(unsafe=unsafe), self.assertRaises(ValueError):
                validation.check_numbers(unsafe, [record])
        validation.check_numbers("Fewer than five events; p<0.05; at least 4.", [record])

    def test_numbers_can_come_from_any_receipt_cited_in_the_report(self):
        report = deepcopy(FINAL)
        report["findings"].append({"text":"Checked 99 groups.","receipts":["r2"],"agent":"project_summariser"})
        report["findings"][0]["text"] = "There were 99 participants."
        receipts = {i:{"id":i, "tool":"get_project", "value":{"n":v}} for i,v in (("r1",2),("r2",99),("r3",27))}
        validation.check_final(report, evo.SUMMARISER, receipts)
        report["findings"][0]["text"] = "There were 27 participants."
        with self.assertRaisesRegex(ValueError, "finding 1.text: number 27 not found in cited receipts r1, r2"):
            validation.check_final(report, evo.SUMMARISER, receipts)
