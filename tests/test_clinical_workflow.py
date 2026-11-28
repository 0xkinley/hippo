import io
import copy
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from evolab import clinical_workflow, lifecycle, server
from evolab.storage import Store, read_json, write_json
from clinical_fixtures import APPROVED, reference
from test_clinical_design import PROTOCOL
import test_lifecycle


class ClinicalWorkflowHTTPTests(unittest.TestCase):
    request = test_lifecycle.LifecycleTests.request

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = Store(temporary.name)
        with patch.object(server, "ThreadingHTTPServer") as http, patch("builtins.print"):
            server.serve(self.store, 8765, hosting_options={"env": {}})
        self.handler = http.call_args.args[1]
        for target in ("evolab.ai_gateway._transport", "urllib.request.urlopen"):
            guard = patch(target, side_effect=AssertionError("The chart-review workflow opened an outbound connection"))
            transport = guard.start()
            self.addCleanup(guard.stop)
            self.addCleanup(transport.assert_not_called)
        project = self.result("", {"study_type": "clinical_retrospective",
                                   "question": "Is an admission marker associated with transfer?"}, expected=201)
        self.route = "/" + project["id"]
        self.folder = lifecycle.project_dir(self.store, project["id"])
        fields = {**dict.fromkeys(lifecycle.FIELDS, ""), "population": "adults", "exposure": "elevated admission marker",
                  "comparison": "admission marker in range", "outcomes": "critical care transfer", "time_frame": "seven days"}
        self.result(self.route + "/ask/confirm", {"fields": fields, "query": "admission marker"})

    def result(self, route, data=None, *, expected=200):
        status, payload = self.request(route, data)
        self.assertEqual(status, expected, payload)
        return payload

    def artifact(self, route):
        status, headers, payload = self.request(self.route + route, attachment=True)
        self.assertEqual(status, 200, payload)
        return headers, payload

    def lock(self, protocol=PROTOCOL, **options):
        state = self.result(self.route + "/design")
        current = {key: state[key] for key in ("revision", "review_id", "question_fingerprint")}
        return self.result(self.route + "/design/lock", {**current, "protocol": protocol, **options})["versions"][-1]

    def test_templates_remain_available_and_row_routes_are_retired(self):
        self.lock()
        for extension in ("csv", "xlsx", "codebook", "forms"):
            with self.subTest(extension=extension):
                headers, data = self.artifact("/clinical/template/" + extension)
                self.assertTrue(data)
        for action in ("preview", "confirm", "run"):
            reply = self.result(self.route + "/clinical/" + action, {"records": ["CANARY-private"]}, expected=410)
            self.assertIn("processed in your browser", reply["error"])
        self.assertFalse((self.folder / "clinical-data").exists())

    def test_two_hundred_synthetic_records_reach_labelled_figures_and_a_practice_draft(self):
        version = self.lock()
        state = self.result(self.route + "/clinical")
        self.assertFalse(state["observed_allowed"])
        package, _ = reference(version, state["salt"])
        body = {"package": package, "attested": False}
        analysis = self.result(self.route + "/clinical/results", body)
        self.assertEqual(analysis, self.result(self.route + "/clinical/results", body))
        self.assertEqual(len(self.result(self.route + "/clinical")["runs"]), 1)
        self.assertEqual(analysis["flow"]["included"], 200)
        self.assertEqual([analysis["incidence"][group]["events"] for group in ("exposed", "comparison")], [35, 20])
        self.assertEqual(self.result(self.route + "/clinical/result/" + analysis["id"]), analysis)
        self.assertIn("incidence", {item["id"] for item in analysis["figures"]})
        figure = "/clinical/figure/" + analysis["id"] + "/incidence/"
        for extension, signature in (("svg", b"<?xml"), ("png", b"\x89PNG"), ("pdf", b"%PDF")):
            with self.subTest(extension=extension):
                headers, contents = self.artifact(figure + extension)
                self.assertIn("SYNTHETIC-", headers)
                self.assertTrue(contents.startswith(signature))
        headers, legend = self.artifact(figure + "legend")
        self.assertIn("SYNTHETIC-", headers)
        self.assertIn(b"SYNTHETIC", legend)

        write = self.result(self.route + "/write/generate", {"run_id": analysis["id"]})["draft"]
        self.assertEqual(write["run_id"], analysis["id"])
        self.assertEqual(write["data_kind"], "synthetic")
        self.assertFalse(write["publication_ready"])
        self.assertEqual(write["figures"], [])
        self.result(self.route + f"/write/figures/flow?revision={write['revision']}", expected=404)
        _, archive = self.artifact(f"/write/export/zip?revision={write['revision']}&acknowledge_originality=1")
        with ZipFile(io.BytesIO(archive)) as bundle:
            self.assertIn("strobe-checklist.md", bundle.namelist())
            self.assertFalse(any(name.startswith("figures/") for name in bundle.namelist()))
            text = bundle.read("paper.md")
            self.assertIn(b"SYNTHETIC", text)
            self.assertNotIn(b"35 events among 100", text)

    def test_results_reject_wrong_gate_extra_fields_unsafe_counts_tampering_and_stale_lock(self):
        version = self.lock(APPROVED)
        state = self.result(self.route + "/clinical")
        self.assertTrue(state["observed_allowed"])
        package, _ = reference(version, state["salt"], kind="real")
        endpoint = self.route + "/clinical/results"
        self.result(endpoint, {"package": package, "attested": False}, expected=400)
        bad = copy.deepcopy(package)
        bad["aggregates"]["counts"]["included"] = 3
        for candidate in (bad, {**package, "record_code": "CANARY-private"}, {**package, "rows": [{"age": 42}]},
                          {**package, "min_cell": 2}):
            reply = self.result(endpoint, {"package": candidate, "attested": True}, expected=400)
            self.assertNotIn("CANARY", str(reply))
        analysis = self.result(endpoint, {"package": package, "attested": True})
        receipt = analysis["attestation"]
        self.assertEqual(receipt["text"], clinical_workflow.ATTESTATION)
        self.assertRegex(receipt["user_hash"], r"^[a-f0-9]{64}$")
        self.assertEqual(receipt["protocol_fingerprint"], version["fingerprint"])
        self.assertTrue(receipt["time"])
        revision = self.result(self.route + "/write/generate", {"run_id": analysis["id"]})["draft"]["revision"]
        export = f"/write/export/md?revision={revision}&acknowledge_originality=1"
        self.assertIn(clinical_workflow.ATTESTATION.encode(), self.artifact(export)[1])
        path = self.folder / "clinical-results" / (analysis["id"] + ".json")
        original = read_json(path)
        write_json(path, {**original, "attestation": None})
        self.result(self.route + "/clinical/result/" + analysis["id"], expected=400)
        self.result(self.route + export, expected=400)
        write_json(path, original)
        change = {**APPROVED, "outcome_window": "Within three days of the index admission."}
        state = self.result(self.route + "/design")
        context = {key: state[key] for key in ("revision", "review_id", "question_fingerprint")}
        error = self.result(self.route + "/design/lock", {**context, "protocol": change}, expected=400)
        self.assertIn("HARKing", error["error"])
        self.assertEqual(self.result(self.route + "/design")["versions"], state["versions"])
        self.lock(change, reason="Check a shorter predefined window.")
        historical = self.result(self.route + "/clinical/result/" + analysis["id"])
        self.assertEqual(historical["source"]["design_fingerprint"], version["fingerprint"])
        self.result(endpoint, {"package": package, "attested": True}, expected=400)
        self.result(self.route + export, expected=400)
        self.assertEqual(self.result(self.route + "/write")["runs"], [])
