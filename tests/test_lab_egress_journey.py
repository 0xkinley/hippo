"""Exercise the lab workflow against recorded external services and uniquely marked upload rows."""
import base64
import csv
import io
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from decimal import Decimal
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch
from zipfile import ZipFile

from evolab import (ai_gateway, design_workflow, egress, experiment_design, know_job, lab_workflow,
                    lifecycle, manuscript, paper_export, run_kit)
from evolab.storage import Store
from evolab.agents import design_gate, evo, runtime
from journey_lock_replay import LockReplay
from scripts import eval_design_review


QUESTION = "How does light exposure affect size and speed in mice?"
FIELDS = {**dict.fromkeys(lifecycle.FIELDS, ""), "exposure": "light", "outcomes": "size, speed", "species": "mouse"}


def abstract(pmid):
    endpoint, week = ("size", 1) if pmid == "101" else ("speed", 2)
    return f"Mouse {endpoint} increased after light exposure relative to control at week {week}."


class LabEgressJourneyTests(unittest.TestCase):
    def wait_for_job(self, read):
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            job = read()
            if job["status"] not in {"running", "queued"}:
                return job
            threading.Event().wait(.02)
        self.fail("Synthetic lab job did not finish")

    def provider_output(self, body):
        properties = body["text"]["format"]["schema"]["properties"]
        prompt = body["input"]
        if "exposure" in properties:
            return FIELDS
        if "species_quote" in properties:
            pmid = "101" if "Mouse size" in prompt else "102"
            return {"status": "included", "design": "animal study", "population": "animal",
                    "reason": "Original mouse measurements.", "species_quote": abstract(pmid)}
        if "findings" in properties:
            endpoint, week = ("size", 1) if "Mouse size" in prompt else ("speed", 2)
            return {"species": "mouse", "strain": "", "age": "", "sex": "", "model": "", "confidence": "low",
                    "n": None, "key_numbers": [2], "findings": [{"species": "mouse", "cell_system": "",
                    "intervention": "light", "comparator": "control", "endpoint": endpoint,
                    "time_point": f"week {week}", "direction": "increase", "quote": 2}]}
        if "proposals" in properties:
            choice = properties["proposals"]["items"]["properties"]
            pmids = choice["pmids"]["items"]["enum"]
            return {"proposals": [{"strategy": kind, "pmids": pmids} for kind in ("parallel", "replication")]}
        if "outline" in properties:
            return {"outline": ["Describe the research question.", "Discuss the limits of the evidence."]}
        self.fail(f"Unexpected AI operation, schema fields {list(properties)}")

    def external_service(self, req, *, timeout):
        url = urlsplit(req.full_url)
        self.wire.append((url.geturl(), req.data or b""))
        if url.hostname == "api.openai.com":
            body = json.loads(req.data)
            self.assertIs(body["store"], False)
            if body.get("tools"):
                return io.BytesIO(json.dumps(self.review.response(body)).encode())
            output = self.provider_output(body)
            response = {"status": "completed", "model": ai_gateway.DEFAULT_MODEL,
                        "usage": {"input_tokens": 25, "output_tokens": 10},
                        "output": [{"type": "message", "content": [{"type": "output_text", "text": json.dumps(output)}]}]}
        elif url.hostname == "clinicaltrials.gov":
            response = {"studies": []}
        elif url.hostname == "eutils.ncbi.nlm.nih.gov":
            params = parse_qs(url.query)
            if url.path.endswith("/efetch.fcgi"):
                articles = "".join(f"<PubmedArticle><MedlineCitation><PMID>{pmid}</PMID><Article>"
                                   f"<ArticleTitle>Synthetic mouse publication {pmid}</ArticleTitle>"
                                   f"<Abstract><AbstractText>{abstract(pmid)}</AbstractText></Abstract>"
                                   "</Article></MedlineCitation></PubmedArticle>" for pmid in ("101", "102"))
                return io.BytesIO(("<PubmedArticleSet>" + articles + "</PubmedArticleSet>").encode())
            ids = ["101", "102"] if params["db"] == ["pubmed"] else []
            response = {"esearchresult": {"count": str(len(ids)), "idlist": ids}}
        else:
            self.fail(f"Unexpected service {url.hostname}")
        return io.BytesIO(json.dumps(response).encode())

    def upload(self, version):
        design = version["design"]
        stream = io.StringIO()
        writer = csv.writer(stream)
        writer.writerow(["animal_id", "record_code", "cage", "group", "time_point", design["primary_outcome"], "data_kind"])
        markers = []
        index = 0
        for arm in design["arms"]:
            for _ in range(8):
                index += 1
                animal, record, cage = (f"CANARY-{field}-{index:03}" for field in ("animal", "record", "cage"))
                value = str(Decimal("61.23457") + Decimal(index - 1) * Decimal("0.01319"))
                markers.extend((animal, record, cage, value))
                writer.writerow([animal, record, cage, arm["name"], design["time_points"][0], value, "synthetic"])
        return markers, {"fingerprint": version["fingerprint"], "data_kind": "synthetic", "files": [{
            "filename": "synthetic-lab.csv", "kind": "continuous", "data": base64.b64encode(stream.getvalue().encode()).decode()}]}

    def test_ask_through_manuscript_export_keeps_lab_rows_out_of_every_provider_request(self):
        self.wire = []
        self.review = LockReplay("lab")
        store = Store(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"EVOLAB_AI_PROVIDER": "openai", "OPENAI_API_KEY": "fake-test-key",
                                                 "EVOLAB_AI_CALLS_PER_MINUTE_PER_USER": "100",
                                                 "MPLCONFIGDIR": os.environ.get("MPLCONFIGDIR", str(store.root / "mpl-cache"))}, clear=True))
        socket_spy = self.enterContext(patch.object(socket, "socket", side_effect=AssertionError("Unexpected socket")))
        self.enterContext(patch.object(socket, "getaddrinfo", side_effect=AssertionError("Unexpected DNS")))
        urlopen = self.enterContext(patch("urllib.request.urlopen", side_effect=AssertionError("Unexpected urlopen")))
        provider = self.enterContext(patch.object(ai_gateway, "_transport", wraps=ai_gateway._transport))
        outbound = self.enterContext(patch.object(egress, "open", wraps=egress.open))
        opener = self.enterContext(patch.object(egress, "build_opener"))
        opener.return_value.open.side_effect = self.external_service

        project = lifecycle.create(store, QUESTION)
        pid = project["id"]
        self.enterContext(ai_gateway.scope(store.root, pid, "lab-researcher"))
        draft = lifecycle.propose(store, pid)
        self.assertFalse(draft["reason"], draft)
        project = lifecycle.confirm(store, pid, {"fields": draft["fields"], "query": draft["query"]})
        know_job.start(store, pid)
        job = self.wait_for_job(lambda: know_job.status(store, pid))
        self.assertEqual(job["status"], "done", job)
        folder, rows = design_workflow.current_evidence(store, project)
        matrix = design_workflow.design_context(folder, rows)
        plan_id = next(c["review"]["plan_id"] for r in matrix["rows"] for c in r["cells"] if c["review"].get("plan_id"))
        proposed = experiment_design.propose(store, pid, {"revision": 0, "plan_id": plan_id}, matrix, rows)
        self.assertFalse(proposed["notice"], proposed)
        raw = {**proposed["draft"], "blinding": eval_design_review.corpus()[1]["no-blinding"]["quote"]}
        saved = experiment_design.save(store, pid, {"revision": proposed["revision"], "design": raw},
                                       matrix, rows, power_result={"n_per_group": 8, "source": "Synthetic fixture"})
        project = lifecycle.load(store, pid)
        started = evo.start(store, project, "lab-researcher", {"trigger":"before_lock", "page":"design"})
        reviewed = self.wait_for_job(lambda: runtime.load_run(store, pid, started["id"]))
        self.assertEqual(reviewed["status"], "done", reviewed["reason"])
        gate = design_gate.status(store, project)
        self.assertEqual([item["code"] for item in gate["issues"]], ["blinding"])
        for issue in gate["issues"]:
            gate = design_gate.acknowledge(store, pid, {"run_id":issue["run_id"], "code":issue["code"], "decision":"dismissed",
                                        "reason":"This synthetic journey retains an unblinded comparator to test the review gate."})
        self.assertEqual(gate["state"], "ready")
        designed = experiment_design.lock(store, pid, {"revision": saved["revision"], "design": saved["draft"]}, matrix, rows)
        version = designed["versions"][-1]
        project = lifecycle.load(store, pid)
        kit = run_kit.start(store, project, {"seed": 42, "start_date": "2026-12-04"})["run"]
        ready = self.wait_for_job(lambda: run_kit.state(store, project)["run"])
        self.assertEqual(ready["status"], "needs approval", [(s["id"], s.get("error")) for s in ready["steps"]])
        self.assertEqual(run_kit.approve(store, project, {"run_id": kit["id"], "step_id": "ethics"})["run"]["status"], "done")

        markers, upload = self.upload(version)
        checked = lab_workflow.inspect(store, project, upload)
        self.assertEqual([i for i in checked["issues"] if i["severity"] == "error"], [])
        dataset = lab_workflow.confirm(store, project, {**upload, "digest": checked["digest"],
            "acknowledged": [i["id"] for i in checked["issues"] if i["severity"] == "warning"]})
        project = lifecycle.load(store, pid)
        analysis = lab_workflow.run(store, project, {"fingerprint": version["fingerprint"], "dataset_id": dataset["id"]})
        project = lifecycle.load(store, pid)
        draft = manuscript.generate(store, project, {"run_id": analysis["id"]})["draft"]
        sent_before_write = provider.call_count
        manuscript.polish(store, project, {"revision": draft["revision"], "section": "introduction", "mode": "outline"})
        edit = self.wait_for_job(lambda: manuscript.state(store, project)["job"])
        self.assertEqual(edit["status"], "done", edit)
        self.assertGreater(provider.call_count, sent_before_write)
        draft = manuscript.state(store, project)["draft"]
        package, _ = paper_export.export(store, project, "zip", draft["revision"], acknowledge_originality=True)
        with ZipFile(io.BytesIO(package)) as archive:
            self.assertTrue({"paper.md", "paper.docx"} <= set(archive.namelist()))

        # The confirmed upload installed its identifier hashes. Try a marked
        # search after upload: it must stop before the HTTP handler receives it.
        requests_before = len(self.wire)
        for term in (markers[0], "61.23457", "6.123457e1"):
            with self.subTest(term=term), self.assertRaises(egress.EgressBlocked), self.assertLogs("evolab.egress"):
                egress.open("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?term=" + term)
        self.assertEqual(len(self.wire), requests_before)
        ai_bodies = [body for url, body in self.wire if urlsplit(url).hostname == "api.openai.com"]
        self.assertEqual(len(ai_bodies), provider.call_count)
        self.assertTrue(any(QUESTION.encode() in body for body in ai_bodies))
        self.assertTrue(any(b"Mouse size increased" in body for body in ai_bodies))
        self.assertGreaterEqual(len(ai_bodies), 7)
        self.assertEqual(outbound.call_count, len(self.wire) + 3)
        all_wire = b"\n".join(url.encode() + b"\n" + body for url, body in self.wire)
        for marker in markers:
            self.assertNotIn(marker.encode(), all_wire)
        socket_spy.assert_not_called()
        urlopen.assert_not_called()
