"""Live-suite accounting, with no network."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from evolab import ai_gateway, hosting
from evolab.storage import Store
from scripts.eval_meter import LiveMeter
from tests.test_ai_gateway import PROJECT, SCHEMA, response


def payload(**overrides):
    return json.dumps({"model":"gpt-4.1-mini", "service_tier":"default","max_output_tokens":16,
                       "input":"SECRET-CANARY", **overrides}).encode()


def send(raw=None):
    return ai_gateway._transport("openai","https://api.openai.com/v1/responses",raw or payload(),1,"sk-PRIVATE-CANARY")


def sample():
    return {"model":"gpt-4.1-mini-2025-04-14","usage":{"input_tokens":100,"output_tokens":8,
            "input_tokens_details":{"cached_tokens":60}},"output":"PRIVATE-ROW-CANARY"}


class TestEvalMeter(unittest.TestCase):
    def test_existing_gateway_controls_and_invalid_paid_response(self):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ,{"EVOLAB_AI_PROVIDER":"openai","OPENAI_API_KEY":"fixture"}, clear=True))
            bad = {**response({"unrecognized":"field"}), "model":"gpt-4.1-mini", "usage":sample()["usage"]}
            outbound = stack.enter_context(patch.object(ai_gateway,"_transport",return_value=bad))
            stack.enter_context(ai_gateway.scope(tmp,PROJECT,"fixture-researcher"))
            with LiveMeter(.01,tmp) as meter:
                parts = [{"class":"public","text":"Read the sample publication."}]
                with self.assertRaises(ai_gateway.InvalidAIOutput):
                    ai_gateway.complete("Draft section",parts,schema=SCHEMA)
                self.assertEqual(meter.summary()["provider_cost_nano_usd"],34_800)
                with patch.dict(os.environ,{"EVOLAB_AI_DAILY_USD_PER_USER":"0"}), self.assertRaises(ai_gateway.GatewayRefused):
                    ai_gateway.complete("Draft section",parts,schema=SCHEMA)
                with self.assertRaises(ai_gateway.GatewayRefused):
                    ai_gateway.complete("Draft section",[{"class":"patient_rows","text":"private"}],schema=SCHEMA)
                self.assertEqual(outbound.call_count,1)
    def test_exact_cost_in_failing_case_and_nonoverwriting_journal(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(ai_gateway,"_transport",return_value=sample()):
            with LiveMeter(.01,tmp) as meter, meter.suite("novelty"):
                send()
                self.assertEqual(meter.summary()["provider_cost_nano_usd"],34_800)
                self.assertAlmostEqual(meter.remaining_usd,.01-.0000348)
                self.assertEqual(meter.summary()["models"]["gpt-4.1-mini"]["cached_tokens"],60)
            contents = (Path(tmp)/"usage.jsonl").read_text()
            self.assertEqual([json.loads(s)["event"] for s in contents.splitlines()],["start","reserve","settle","end"])
            self.assertNotIn("CANARY",contents)
            with self.assertRaises(FileExistsError), LiveMeter(.02,tmp):
                pass
            self.assertEqual((Path(tmp)/"usage.jsonl").read_text(),contents)

    def test_concurrent_reservations_and_late_attribution(self):
        first_started, release = threading.Event(), threading.Event()
        def slow(*args):
            first_started.set()
            if not release.wait(5):
                raise AssertionError("No release for first request.")
            return sample()
        with tempfile.TemporaryDirectory() as tmp, patch.object(ai_gateway,"_transport",side_effect=slow) as outbound:
            with LiveMeter(.00024,tmp) as meter:
                with meter.suite("summary"):
                    job = hosting.start_worker(Store(tmp),send)
                self.assertTrue(first_started.wait(5))
                try:
                    with meter.suite("claims"), self.assertRaises(ai_gateway.GatewayRefused):
                        send()
                    self.assertEqual(outbound.call_count,1)
                    self.assertEqual(meter.summary()["pending"],1)
                    self.assertLessEqual(meter.summary()["peak_reserved_or_spent_usd"],.00024)
                finally:
                    release.set()
            job.join(2)
            self.assertFalse(job.is_alive())
            self.assertEqual(meter.summary()["suites"]["summary"]["provider_cost_nano_usd"],34800)
            self.assertNotIn("claims",meter.summary()["suites"])

    def test_malformed_absent_or_ambiguous_usage_retains_safe_upper_bound(self):
        raw = payload()
        full = 400*(len(raw)+256)+1600*16
        replies = [ValueError("sk-leak-response"),{}, {**sample(),"model":"unknown"},
                   {**sample(),"usage":{"input_tokens":2,"output_tokens":3}},
                   {**sample(),"usage":{"input_tokens":5,"output_tokens":3,"input_tokens_details":{"cached_tokens":6}}},
                   {**sample(),"usage":{"input_tokens":999999,"output_tokens":0}}]
        with tempfile.TemporaryDirectory() as tmp, patch.object(ai_gateway,"_transport",side_effect=replies):
            with LiveMeter(.1,tmp) as meter:
                with self.assertRaises(ValueError):
                    send(raw)
                for _ in range(5):
                    send(raw)
            stats=meter.summary()
            self.assertEqual(stats["unknown_max_nano_usd"],4*full+7600+4800)
            self.assertEqual(stats["provider_cost_usd"],0)
            self.assertNotIn("sk-leak-response",(Path(tmp)/"usage.jsonl").read_text())
            self.assertEqual(stats["unknown"],6)

    def test_unknown_price_tier_and_hosted_tools_refused_before_dispatch(self):
        with patch.object(ai_gateway,"_transport") as outbound, LiveMeter(2):
            for config in ({"model":"gpt-5"},{"service_tier":"priority"},{"tools":[{"type":"web_search"}]}):
                with self.subTest(config=config), self.assertRaises(ai_gateway.GatewayRefused):
                    send(payload(**config))
            outbound.assert_not_called()

    def test_invalid_total_caps(self):
        for budget in (3.01,0,float("nan"),-1):
            with self.subTest(budget=budget), self.assertRaises(ValueError):
                LiveMeter(budget)
