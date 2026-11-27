"""Regression coverage for the legacy upload profiler and feature-level fallbacks."""

import json
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

from evolab import ai_gateway, ai_planner, lifecycle, manuscript
from evolab.storage import Store


class FeaturePrivacyTests(unittest.TestCase):
    def test_prediction_planner_omits_cell_values_even_with_old_profiles(self):
        markers = ["CANARY-first-value", "CANARY-hidden-level", "CANARY-outcome", "61.23457"]
        context = {"question": "Does treatment affect the outcome?", "target": "outcome",
                   "ideas": [{"id": "base", "name": "Baseline"}], "memory": [],
                   "columns": [{"name": "score", "kind": "numeric", "missing": .03, "example": markers[3],
                                "preview": markers[:2], "min": markers[3], "max": markers[3]}],
                   "leakage": [{"column": "score", "auroc": .99, "feature": "score = " + markers[1]}],
                   "counts": {markers[2]: 3}}
        send = Mock(return_value={"message": {"content": json.dumps({
            "summary": "Compare groups", "timing_risks": [], "idea_order": [{"id": "base", "why": "Baseline"}],
            "caveats": []})}})
        plan = ai_planner.plan(context, send=send)
        self.assertTrue(plan["used"], plan)
        wire = json.dumps(send.call_args.args[2])
        self.assertIn(context["question"], wire)
        self.assertIn("missing", wire)
        self.assertIn("numeric", wire)
        for marker in markers:
            self.assertNotIn(marker, wire)
            self.assertNotIn(marker, json.dumps(plan))
        self.assertNotIn("prompt", plan)
        self.assertNotIn("response", plan)

    def test_each_cap_preserves_manual_ask_and_explains_fallback(self):
        for name, message in (("EVOLAB_AI_DAILY_USD_PER_USER", ai_gateway.DAILY_MESSAGE),
                              ("EVOLAB_AI_MONTHLY_USD_TOTAL", ai_gateway.MONTHLY_MESSAGE),
                              ("EVOLAB_AI_CALLS_PER_MINUTE_PER_USER", ai_gateway.RATE_DISABLED_MESSAGE)):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {name: "0"}):
                store = Store(root)
                project = lifecycle.create(store, "Does the public intervention change activity?")
                with ai_gateway.scope(store.root, project["id"], "researcher"), patch.object(lifecycle, "ASK_SEND") as wire:
                    draft = lifecycle.propose(store, project["id"])
                    self.assertIn(message, draft["reason"])
                    self.assertEqual(draft["by"], "hippo editable form")
                    wire.assert_not_called()
                    self.assertEqual(set(draft["fields"]), set(lifecycle.FIELDS))
                    self.assertEqual(set(ai_gateway.project_log(root, project["id"])[0]), {"rule", "classes"})

    def test_manuscript_formatting_keeps_exact_verified_statistics_in_the_workspace(self):
        from decimal import Decimal
        value = "The p-value was 0.012345678901."
        def echo(method, url, body, timeout):
            self.assertNotIn("012345678901", json.dumps(body))
            self.assertIn("EVOLABSTAT1END", body["prompt"])
            return {"response": json.dumps({"text": "The p-value was EVOLABSTAT1END."})}
        candidate, _ = manuscript._polish_paragraph(value, echo, verified_results={Decimal("0.012345678901")})
        self.assertEqual(candidate, value)
        # The same sequence in an unverified researcher draft still triggers the identifier rule.
        send = Mock()
        with self.assertRaises(ai_gateway.GatewayRefused):
            manuscript._polish_paragraph(value, send)
        send.assert_not_called()
