import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from evolab import gap_wording, openai_review
from evolab.storage import read_json, write_json


class GapWordingTests(unittest.TestCase):
    def setUp(self):
        self.gap = {"species": "cells", "cell_system": "test line", "intervention": "agent x + agent y",
                    "comparator": "vehicle", "endpoint": "cell marker", "time_point": "week 4",
                    "basis_pmids": ["56789012"], "derived": True}
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def send(self, method, url, body, timeout):
        self.assertIs(body["store"], False)
        self.assertEqual(url, openai_review.ai_gateway.OPENAI_URL)
        self.assertEqual(method, "POST")
        for value in ("agent x", "week 4", "vehicle", "test line", "56789012", "cell marker"):
            self.assertNotIn(value, json.dumps(body))
        choices = body["text"]["format"]["schema"]["properties"]["sentence"]["enum"]
        return self.answer({"sentence": choices[-1]})

    def answer(self, payload):
        return {"status": "completed", "model": "test-model", "output": [{"type": "message",
                "content": [{"type": "output_text", "text": json.dumps(payload)}]}]}

    def test_only_slots_are_filled_from_the_computed_cell(self):
        text = gap_wording.phrase(self.gap, self.send)
        self.assertEqual(text["by"], openai_review.by("test-model"))
        for field in ("endpoint", "comparator", "intervention", "species", "time_point", "cell_system"):
            self.assertIn(self.gap[field], text["text"])
        self.assertIn("reviewed abstracts", text["text"])
        self.assertNotIn("56789012", text["text"])
        self.assertNotIn("{", text["text"])

    def test_invalid_or_offline_uses_scoped_local_wording(self):
        for transport in (Mock(side_effect=OSError("offline")),
                          Mock(return_value=self.answer({"sentence": "No study anywhere tested this in 100 subjects."})),
                          Mock(return_value=self.answer({"sentence": gap_wording.TEMPLATES[0], "pmid": "99"}))):
            result = gap_wording.phrase(dict(self.gap, comparator="", time_point=""), transport)
            self.assertEqual(result["by"], gap_wording.RULE_BY)
            self.assertIn("comparator unreported", result["text"])
            self.assertIn("time point unreported", result["text"])
            self.assertIn("reviewed abstracts", result["text"])
            self.assertNotIn("100", result["text"])
        with self.assertRaises(ValueError):
            gap_wording.phrase({"endpoint": []}, Mock())

    def test_fallback_retries_then_cache_validates_project_row_and_text(self):
        response = gap_wording.cached_phrase(self.folder, self.gap, Mock(side_effect=OSError("offline")))
        self.assertEqual(response["by"], gap_wording.RULE_BY)
        api = Mock(side_effect=self.send)
        fresh = gap_wording.cached_phrase(self.folder, self.gap, api)
        self.assertEqual(fresh["by"], openai_review.by("test-model"))
        self.assertEqual(gap_wording.cached_phrase(self.folder, dict(reversed(list(self.gap.items()))), api), fresh)
        self.assertEqual(api.call_count, 1)
        path, = (self.folder / "gap-wording").glob("*.json")
        saved = read_json(path)
        self.assertEqual(saved["gap"], self.gap)
        write_json(path, {**saved, "text": "A made-up scientific conclusion."})
        self.assertEqual(gap_wording.cached_phrase(self.folder, self.gap, api), fresh)
        changed = gap_wording.cached_phrase(self.folder, {**self.gap, "species": "mouse", "cell_system": ""}, api)
        self.assertIn("mouse", changed["text"])
        self.assertEqual(api.call_count, 3)
        self.assertEqual(len(list(path.parent.glob("*.json"))), 2)
