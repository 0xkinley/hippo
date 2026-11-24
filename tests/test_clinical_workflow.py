import base64
import csv
import io
import json
import tempfile
import unittest
from datetime import date, timedelta
from unittest.mock import patch
from zipfile import ZipFile

from evolab import clinical_data, clinical_workflow, lifecycle, server
from evolab.storage import Store, read_json, write_json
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
        for target in ("evolab.openai_review._send", "evolab.ai_planner._request", "urllib.request.urlopen"):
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

    def csv_payload(self, version, rows, *, data_kind):
        headers, template = self.artifact("/clinical/template/csv")
        self.assertIn("text/csv", headers)
        columns = next(csv.reader(io.StringIO(template.decode())))
        columns.extend(key for key in rows[0] if key not in columns)
        buffer = io.StringIO(newline="")
        writer = csv.DictWriter(buffer, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
        return {"fingerprint": version["fingerprint"], "data_kind": data_kind, "filename": "test-chart-records.csv",
                "data": base64.b64encode(buffer.getvalue().encode()).decode()}

    def preview(self, payload):
        preview = self.result(self.route + "/clinical/preview", payload)
        self.assertTrue(preview["can_save"], preview["issues"])
        self.assertNotIn("rows", preview)
        return preview

    def save(self, payload, preview):
        saved = self.result(self.route + "/clinical/confirm", {**payload, "preview_token": preview["preview_token"],
                                                               "acknowledge_warnings": True})
        self.assertNotIn("rows", saved)
        return saved

    def run_payload(self, dataset):
        return {"fingerprint": dataset["fingerprint"], "dataset_id": dataset["id"]}

    def test_saved_lists_show_newest_name_row_count_and_time_without_using_private_source_name(self):
        version = self.lock()
        first = {"group": "exposed", "outcome_event": 1, "index_date": "2022-04-16"}
        second = {"group": "comparison", "outcome_event": 0, "index_date": "2022-04-16"}
        all_runs = []
        for index, (rows, display) in enumerate([([first, second], "Baseline chart pull.csv"), ([first], "")], 1):
            stamp = f"2026-01-0{index}T01:02:03+00:00"
            payload = {**self.csv_payload(version, rows, data_kind="real"), "filename": "private-file-name.csv",
                       "display_filename": display}
            preview = self.preview(payload)
            self.result(self.route + "/clinical/confirm", {**payload, "display_filename": "changed.csv",
                        "preview_token": preview["preview_token"]}, expected=400)
            with (patch.object(clinical_data, "utc_now", return_value=stamp),
                  patch.object(clinical_workflow, "utc_now", return_value=stamp)):
                saved = self.save(payload, preview)
                all_runs.append(self.result(self.route + "/clinical/run", self.run_payload(saved))["id"])
            persisted = (self.folder / "clinical-data" / f"{saved['id']}.json").read_text()
            self.assertNotIn("private-file-name", persisted)

        lists = self.result(self.route + "/clinical")
        expected = [(None, 1, "2026-01-02T01:02:03+00:00"),
                    ("Baseline chart pull.csv", 2, "2026-01-01T01:02:03+00:00")]
        for key in ("datasets", "runs"):
            self.assertEqual([(item["filename"], item["row_count"], item["created"]) for item in lists[key]], expected)
        self.assertEqual([run["id"] for run in lists["runs"]], all_runs[::-1])
        self.assertNotIn("private-file-name", json.dumps(lists))

    def test_two_hundred_synthetic_csv_records_reach_labelled_figures_and_a_practice_draft(self):
        version = self.lock()
        index = date(2022, 4, 16)
        rows = [{"record_code": f"synthetic-csv-{group}-{number}", "group": group, "outcome_event": int(number < events),
                 "age": 92 if number == 0 else 18 + number % 70, "index_date": index.isoformat(),
                 "followup_date": (index + timedelta(days=number + 7)).isoformat()}
                for group, events in (("exposed", 35), ("comparison", 20)) for number in range(100)]
        upload = self.csv_payload(version, rows, data_kind="synthetic")
        preview = self.preview(upload)
        self.assertEqual(preview["row_count"], 200)
        self.assertEqual(preview["age_90_plus"], 2)
        self.assertIn("SYNTHETIC", preview["stamp"])
        self.assertEqual(self.result(self.route + "/clinical")["datasets"], [])
        dataset = self.save(upload, preview)
        self.assertEqual(dataset["source"], "file")
        self.assertEqual(dataset, self.save(upload, preview))

        analysis = self.result(self.route + "/clinical/run", self.run_payload(dataset))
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

    def test_observed_records_stay_out_of_http_responses_and_reject_tampering_or_stale_lock(self):
        version = self.lock()
        records = [{"record_code": f"UNIQUE-RECORD-HTTP-{group}-{number}", "group": group, "outcome_event": int(number < events),
                    "age": 97 if number == 0 else 40 + number, "index_date": "2022-11-23", "followup_date": "2022-11-30",
                    "Patient name": "Private Fixture Name", "Free notes": "<img src=x onerror=fixtureMarker()>"}
                   for group, events in (("exposed", 3), ("comparison", 1)) for number in range(5)]
        upload = self.csv_payload(version, records, data_kind="real")
        preview = self.preview(upload)
        self.assertEqual(preview["dropped_columns"], 2)
        saved = self.save(upload, preview)
        data_path = self.folder / "clinical-data" / f"{saved['id']}.json"
        original = read_json(data_path)
        self.assertEqual(original["rows"][0]["age"], 90)
        self.assertEqual(original["rows"][0]["followup_days"], 7)

        write_json(data_path, {**original, "rows": [{**original["rows"][0], "age": 12}, *original["rows"][1:]]})
        error = self.result(self.route + "/clinical/run", self.run_payload(saved), expected=400)
        self.assertIn("fingerprint", error["error"])
        write_json(data_path, original)
        analysis = self.result(self.route + "/clinical/run", self.run_payload(saved))
        browser = [preview, saved, self.result(self.route + "/clinical"), analysis,
                   self.result(self.route), self.result(self.route + "/evo")]
        edit = self.result(self.route + "/write/generate", {"run_id": analysis["id"]})
        browser.append(edit)
        revision = edit["draft"]["revision"]
        self.result(self.route + "/write/polish", {"revision": revision, "section": "discussion", "mode": "outline"}, expected=400)
        contents = json.dumps(browser) + data_path.read_text()
        for private in ("UNIQUE-RECORD-HTTP", "Private Fixture Name", "fixtureMarker", "2022-11-23", "2022-11-30"):
            self.assertNotIn(private, contents)

        run_path = self.folder / "clinical-analysis" / f"{analysis['id']}.json"
        aggregate = read_json(run_path)
        write_json(run_path, {**aggregate, "flow": {**aggregate["flow"], "included": 999}})
        error = self.result(self.route + "/clinical/result/" + analysis["id"], expected=400)
        self.assertIn("integrity check", error["error"])
        self.result(self.route + f"/write/export/md?revision={revision}&acknowledge_originality=1", expected=400)
        write_json(run_path, aggregate)

        amended = self.lock({**PROTOCOL, "outcome_window": "Within three days of the index admission."},
                            reason="Check a shorter predefined window.")
        self.assertNotEqual(amended["fingerprint"], version["fingerprint"])
        for route, data in (("/clinical/confirm", {**upload, "preview_token": preview["preview_token"]}),
                            ("/clinical/run", self.run_payload(saved)), ("/clinical/result/" + analysis["id"], None),
                            (f"/write/export/md?revision={revision}&acknowledge_originality=1", None)):
            self.result(self.route + route, data, expected=400)
        self.assertEqual(self.result(self.route + "/write")["runs"], [])
