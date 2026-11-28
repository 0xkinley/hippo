"""A signed hosted search must protect values from the account's other workspace projects."""
import io
import json
import os
import time
import unittest
from unittest.mock import patch
from urllib.parse import unquote_plus, urlsplit

import test_account_controls as signed
from test_hosting import ALICE, BOB
from evolab import ai_gateway, egress, lifecycle
from evolab.agents import evo
from scripts.eval_extraction import _call, _final


class SignedEvidenceBoundary(unittest.TestCase):
    start_server = signed.AccountControlsTests.start_server
    request = signed.AccountControlsTests.request

    def setUp(self):
        signed.AccountControlsTests.setUp(self)
        self.enterContext(patch.dict(os.environ, {"EVOLAB_AI_PROVIDER":"openai", "EVOLAB_OWNER_EMAILS":ALICE}, clear=True))
        self.enterContext(patch.object(ai_gateway, "_transport", side_effect=AssertionError("Live model disabled.")))

    def test_signed_specialist_refusals_omit_private_values_from_external_requests_audits_and_saved_runs(self):
        project = lifecycle.create(self.alice, "Which papers studied mean blood pressure?")
        lifecycle.confirm(self.alice, project["id"], {"fields":{**dict.fromkeys(lifecycle.FIELDS, ""), "outcomes":"blood pressure"},
                                                     "query":"blood pressure"})
        sibling = lifecycle.create(self.alice, "Study of unrelated laboratory measurements.")
        lab_marker, patient_marker, cell = "LAB-CANARY-zebra", "CHART-CANARY-squid", "67.34152"
        ai_gateway.save_canaries(self.alice.root, sibling["id"], [lab_marker, patient_marker], search_values=[cell])
        # Two synthetic identifiers and a query-only numeric cell appear in hostile replayed tool
        # selections. They never originate from a real patient or a request to a real provider.
        def variant(pubmed, europe):
            return _call("search_variant", "Checking a search variant.", method="confirmed concepts",
                         pubmed_query=pubmed, europe_pmc_query=europe, filters=[],
                         exposure_meanings=["blood pressure"])["output"][0]
        batch = {"status":"completed", "model":"gpt-4.1-mini", "output":[
            variant(lab_marker, "blood pressure"), variant("heart rate", patient_marker),
            variant("treatment comparison", cell), variant("blood pressure", "blood pressure")],
            "usage":{"input_tokens":50, "output_tokens":50}}
        replies = iter([_call("call_subagent", "Checking the literature.", name="search_strategist", goal="Review scientific evidence."),
                        batch, _final({"ready_for_synthesis": True}), _final({}),
                        _final({"ready_for_synthesis": True}), _final({}),
                        _final({"ready_for_synthesis": True}), _final({})])
        model_calls, public_calls = [], []

        def send(method, url, payload, timeout):
            model_calls.append(payload)
            return next(replies)

        def get(request, *, timeout):
            public_calls.append(unquote_plus(request.full_url))
            self.assertEqual(request.get_method(), "GET")
            self.assertIsNone(request.data)
            if urlsplit(request.full_url).hostname == "www.ebi.ac.uk":
                return io.BytesIO(b'{"hitCount":0,"resultList":{"result":[]}}')
            return io.BytesIO(b'{"esearchresult":{"count":"0","idlist":[]}}')

        self.enterContext(patch.object(evo, "AGENT_SEND", send))
        opener = self.enterContext(patch.object(egress, "build_opener"))
        opener.return_value.open.side_effect = get
        path = "/api/research-projects/" + project["id"] + "/agents"
        self.request(BOB, path + "/start", {"page":"know","trigger":"manual"}, status=404)
        self.assertFalse(model_calls)
        self.request(ALICE, path + "/start", {"page":"know","trigger":"manual","request":"Search the public literature."}, status=202)
        for _ in range(300):
            feed = self.request(ALICE, path)
            if feed["runs"] and all(r["status"] != "running" for r in feed["runs"]):
                break
            time.sleep(.01)
        root, = feed["runs"]
        child, = root["children"]
        self.assertEqual(child["spec"], "search_strategist")
        self.assertEqual(len(model_calls), 8)
        self.assertTrue(any(r["tool"] == "search_variant" for r in child["receipts"]))
        self.assertEqual({urlsplit(url).hostname for url in public_calls}, {"eutils.ncbi.nlm.nih.gov", "www.ebi.ac.uk"})
        audit = self.request(ALICE, path.removesuffix("/agents") + "/ai-log")
        folder = lifecycle.project_dir(self.alice, project["id"]) / "agents"
        traces = [json.dumps(model_calls), json.dumps(public_calls), json.dumps(feed), json.dumps(audit)]
        traces.extend(p.read_text() for p in folder.glob("*.json"))
        for value in (lab_marker, patient_marker, cell):
            for trace in traces:
                self.assertNotIn(value, trace)
        self.assertFalse(any("treatment comparison" in url for url in public_calls))
