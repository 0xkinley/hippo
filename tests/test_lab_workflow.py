import base64
import csv
import io
import json
import math
import tempfile
import unittest
from functools import partial
from unittest.mock import patch
from urllib.parse import urlencode

from PIL import Image

from evolab import design_workflow, experiment_design, lab_analysis, lab_data, lab_workflow, lifecycle, server, virtual_mouse
from evolab.storage import Store, file_lock, read_json, write_json
from lab_demo import BLOT, GROUPS, OUTCOME, PCR, VISITS, files, freeze, prepare


class LabWorkflowTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.store = Store(workspace.name)
        self.project, self.version = prepare(self.store, summary_statistics={OUTCOME: "median_iqr", PCR: "median_iqr"})
        self.folder = lifecycle.project_dir(self.store, self.project["id"])
        self.fingerprint = self.version["fingerprint"]
        self.route = f"/api/research-projects/{self.project['id']}"
        with patch.object(server, "ThreadingHTTPServer") as http, patch("builtins.print"):
            server.serve(self.store, 8765)
        self.handler = http.call_args.args[1]

    def request(self, path, data=None, *, attachment=False):
        method = "GET" if data is None else "POST"
        body = b"" if data is None else json.dumps(data).encode()
        headers = (f"{method} {self.route}{path} HTTP/1.0\r\nHost: localhost:8765\r\n"
                   f"Origin: http://localhost:8765\r\nContent-Type: application/json\r\n"
                   f"Content-Length: {len(body)}\r\n\r\n")
        request = io.BytesIO(headers.encode() + body)
        response = io.BytesIO()

        class Connection:
            def makefile(self, *args):
                return request

            def sendall(self, data):
                response.write(data)

        with patch("sys.stderr", new_callable=io.StringIO):
            self.handler(Connection(), ("127.0.0.1", 12345), None)
        header, raw = response.getvalue().split(b"\r\n\r\n", 1)
        status = int(header.split()[1])
        return (status, header.decode(), raw) if attachment else (status, json.loads(raw))

    def confirmed(self, data_kind, *, observed_at=None, sources=None):
        payload = {"fingerprint": self.fingerprint, "data_kind": data_kind,
                   "files": files(data_kind=data_kind) if sources is None else sources}
        status, preview = self.request("/analyse/inspect", payload)
        self.assertEqual(status, 200, preview)
        if sources is None:
            self.assertEqual(preview["row_count"], 192)
        self.assertNotIn("rows", preview)
        self.assertNotIn("animals", preview)
        self.assertFalse([issue for issue in preview["issues"] if issue["severity"] == "error"])
        payload.update(digest=preview["digest"], observed_at=observed_at,
                       acknowledged=[issue["id"] for issue in preview["issues"] if issue["severity"] == "warning"])
        status, dataset = self.request("/analyse/confirm", payload)
        self.assertEqual(status, 200, dataset)
        self.assertEqual(self.request("/analyse/confirm", payload), (200, dataset))
        saved = read_json(self.folder / "lab" / data_kind / "datasets" / (dataset["id"] + ".json"))
        self.assertEqual(len(saved["rows"]), preview["row_count"])
        self.assertEqual(saved["digest"], preview["digest"])
        self.assertTrue(all(item["mapping"]["columns"] for item in saved["files"]))
        return dataset

    def run_analysis(self, dataset):
        status, result = self.request("/analyse/run", {"fingerprint": self.fingerprint, "dataset_id": dataset["id"]})
        self.assertEqual(status, 200, result)
        self.assertEqual(self.request("/analyse/result/" + result["id"]), (200, result))
        return result

    def relock_after(self, call, *args, **kwargs):
        result = call(*args, **kwargs)
        with file_lock(self.folder / "project.lock", blocking=True):
            project = lifecycle.load(self.store, self.project["id"])
            versions = project["experiment_design"]["versions"]
            version = {key: value for key, value in versions[-1].items() if key != "fingerprint"}
            version.update(version=2, parent=self.fingerprint, reason="New lock during request")
            version["fingerprint"] = experiment_design._hash(version)
            versions.append(version)
            write_json(self.folder / "project.json", project)
        return result

    def test_confirm_rejects_design_relocked_between_review_and_commit(self):
        payload = {"fingerprint": self.fingerprint, "data_kind": "synthetic", "files": files()}
        status, preview = self.request("/analyse/inspect", payload)
        self.assertEqual(status, 200, preview)
        payload.update(digest=preview["digest"], acknowledged=[issue["id"] for issue in preview["issues"]])
        with patch.object(lab_data, "confirm", side_effect=partial(self.relock_after, lab_data.confirm)):
            status, error = self.request("/analyse/confirm", payload)
        self.assertEqual(status, 400, error)
        self.assertIn("design version changed", error["error"])
        project = lifecycle.load(self.store, self.project["id"])
        self.assertEqual(project["experiment_design"]["versions"][-1]["version"], 2)
        self.assertFalse(project.get("lab_datasets"))
        self.assertFalse((self.folder / "lab").exists())

    def test_run_rejects_design_relocked_between_analysis_and_commit(self):
        dataset = self.confirmed("synthetic")
        with patch.object(lab_analysis, "analyse", side_effect=partial(self.relock_after, lab_analysis.analyse)):
            status, error = self.request("/analyse/run", {"fingerprint": self.fingerprint, "dataset_id": dataset["id"]})
        self.assertEqual(status, 400, error)
        self.assertIn("design version changed", error["error"])
        project = lifecycle.load(self.store, self.project["id"])
        self.assertEqual(project["experiment_design"]["versions"][-1]["version"], 2)
        self.assertEqual(project["lab_datasets"], [dataset])
        self.assertFalse(project.get("lab_runs"))
        self.assertFalse((self.folder / "lab" / "synthetic" / "runs").exists())

    def test_virtual_cohort_figure_exports_remain_separate_and_require_current_sources(self):
        papers = [{"pmid": pmid, "digest": pmid + "-v1", "species": "mouse", "status": "checked",
                   "by": "checked by researcher", "producer": "EvoLab researcher edit",
                   "publication_types": ["Journal Article"], "findings": []} for pmid in ("101", "102")]
        design = self.version["design"]
        for paper, difference in zip(papers, (0, 1)):
            for index, arm in enumerate(design["arms"][1:], 1):
                query = design_workflow._arm_query(design, arm, OUTCOME, 28, arm["cumulative_dose_mg_kg"], arm["coexposure"])
                virtual_mouse.save_measurement(self.folder, papers, {**query, "pmid": paper["pmid"], "record_type": "arms",
                    "locator": "Fixture table", "unit": "%", "control_mean": 60, "control_sd": 3, "control_n": 8,
                    "treated_mean": 60 - 3 * index + difference, "treated_sd": 4, "treated_n": 8})
        with patch.object(design_workflow, "current_evidence", return_value=(self.folder, papers)) as evidence:
            status, run = self.request("/simulate/run", {"fingerprint": self.fingerprint, "endpoint": OUTCOME, "day": 28,
                                                         "arm": 1, "n": 4, "seed": 10})
            self.assertEqual(status, 200, run)
            self.assertEqual(run["cohort_count"], 16)
            self.assertEqual(self.request("/analyse")[1]["virtual"], {"id": run["id"], "outcome": OUTCOME})

            route = f"/analyse/figure/virtual/{run['id']}"
            status, headers, raw = self.request(route + "/svg?preview=1", attachment=True)
            self.assertEqual(status, 200, raw[:300])
            self.assertNotIn("Content-Disposition", headers)
            self.assertIn(virtual_mouse.STAMP.encode(), raw)
            status, headers, raw = self.request(route + "/legend", attachment=True)
            self.assertEqual(status, 200, raw[:300])
            self.assertIn("SIMULATED-evolab-figure.txt", headers)
            self.assertIn(virtual_mouse.STAMP.encode(), raw)
            self.assertIn(b"median with interquartile range", raw)
            self.assertTrue(all(f"{group} (n = 4)".encode() in raw for group in GROUPS))
            project = lifecycle.load(self.store, self.project["id"])
            self.assertFalse(project.get("lab_datasets"))
            self.assertFalse(project.get("lab_runs"))

            evidence.return_value = (self.folder, papers[:1])
            self.assertIsNone(self.request("/analyse")[1]["virtual"])
            self.assertEqual(self.request(route + "/svg")[0], 404)

    def test_saved_lists_order_by_time_and_include_source_details_for_existing_runs(self):
        sources = [entry for entry in files() if entry["kind"] == "continuous"]
        newer_time, older_time = "2025-02-02T08:00:00+00:00", "2025-02-01T10:00:00+00:00"
        with patch.object(lab_workflow, "utc_now", return_value=newer_time):
            newer = self.confirmed("synthetic", sources=sources)
            new_run = self.run_analysis(newer)
        renamed = [{**entry, "filename": "older.csv"} for entry in sources]
        with patch.object(lab_workflow, "utc_now", return_value=older_time):
            older = self.confirmed("synthetic", sources=renamed)
            old_run = self.run_analysis(older)
        status, board = self.request("/analyse")
        self.assertEqual(status, 200)
        self.assertEqual([data["id"] for data in board["datasets"]], [newer["id"], older["id"]])
        self.assertEqual([run["id"] for run in board["runs"]], [new_run["id"], old_run["id"]])
        self.assertEqual([(run["files"], run["row_count"], run["created"]) for run in board["runs"]],
                         [(item["files"], item["row_count"], item["created"]) for item in (newer, older)])

    def test_legacy_saved_analysis_reads_missing_assays_from_source_file_provenance(self):
        sources = [entry for entry in files() if entry["kind"] == "continuous"]
        dataset = self.confirmed("synthetic", sources=sources)
        result = self.run_analysis(dataset)
        self.assertEqual([item["assay_uploaded"] for item in result["outcomes"]], [True, False, False])
        path = self.folder / "lab" / "synthetic" / "runs" / (result["id"] + ".json")
        saved = read_json(path)
        for outcome in saved["outcomes"]:
            outcome.pop("assay_uploaded", None)
        write_json(path, saved)
        status, reopened = self.request("/analyse/result/" + result["id"])
        self.assertEqual(status, 200)
        self.assertEqual([item["assay_uploaded"] for item in reopened["outcomes"]], [True, False, False])
        self.assertEqual(read_json(path), saved)

    def test_synthetic_upload_validation_analysis_translation_and_exports(self):
        status, state = self.request("/analyse")
        self.assertEqual(status, 200, state)
        self.assertEqual(state["version"]["fingerprint"], self.fingerprint)
        self.assertEqual(state["version"]["fields"]["groups"], list(GROUPS))
        self.assertEqual(state["datasets"], [])
        for kind, count in (("continuous", 96), ("qpcr", 32), ("western", 32)):
            with self.subTest(template=kind):
                status, header, raw = self.request("/analyse/template/" + kind, attachment=True)
                self.assertEqual(status, 200)
                self.assertIn("text/csv", header)
                rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
                self.assertEqual(len(rows), count)
                self.assertEqual({row["group"] for row in rows}, set(GROUPS))

        payload = {"fingerprint": self.fingerprint, "data_kind": "synthetic", "files": files(invalid=True)}
        status, invalid = self.request("/analyse/inspect", payload)
        self.assertEqual(status, 200, invalid)
        self.assertTrue({"outside_percentage", "duplicate_measurement"} <= {i["code"] for i in invalid["issues"]})
        self.assertEqual(self.request("/analyse/confirm", {**payload, "digest": invalid["digest"]})[0], 400)
        self.assertEqual(self.request("/analyse")[1]["datasets"], [])
        self.assertEqual(self.request("/analyse/inspect", {**payload, "fingerprint": "a" * 64})[0], 400)
        status, mislabelled = self.request("/analyse/inspect", {**payload, "files": files(), "data_kind": "real"})
        self.assertEqual(status, 200, mislabelled)
        self.assertIn("data_kind_mismatch", {issue["code"] for issue in mislabelled["issues"]})

        freeze(self.store, self.project, self.version)
        result = self.run_analysis(self.confirmed("synthetic", observed_at="2025-01-03T00:00:00+00:00"))
        self.assertEqual(result["data_kind"], "synthetic")
        self.assertIn("synthetic", result["data_label"].lower())
        card, qpcr, western = result["outcomes"]
        self.assertEqual([card["outcome"], qpcr["outcome"], western["outcome"]], [OUTCOME, PCR, BLOT])
        self.assertEqual(card["assessment_time"], VISITS[-1])
        self.assertEqual(len(card["group_summaries"]), 12)
        self.assertTrue(all(group["n"] == 8 for group in card["group_summaries"]))
        chosen = next(test for test in card["tests"] if test["role"] == "primary")
        self.assertEqual(chosen["test"], "Two-way ANOVA")
        self.assertEqual(chosen["contrast"], "interaction")
        self.assertLess(chosen["effect"], 0)
        trajectory = next(test for test in card["tests"] if test["role"] == "secondary_outcome" and test["longitudinal"])
        self.assertIn("mixed", trajectory["test"].lower())
        self.assertGreater(trajectory["p_adjusted"], 0)
        self.assertEqual(qpcr["analysis_unit"], "ΔCt")
        fold = qpcr["fold_change_readout"]
        context = next(test["interaction_context"] for test in qpcr["tests"] if test["contrast"] == "interaction")
        self.assertAlmostEqual(fold["estimates"][0]["value"], 2 ** -context["without"])
        self.assertAlmostEqual(fold["estimates"][1]["value"], 2 ** -context["with"])
        stored = read_json(self.folder / "lab" / "synthetic" / "runs" / (result["id"] + ".json"))
        self.assertNotIn("fold_change_readout", stored["outcomes"][1])
        self.assertEqual(western["analysis_unit"], "log ratio")
        self.assertEqual([card["summary_statistic"], qpcr["summary_statistic"], western["summary_statistic"]],
                         ["median_iqr", "median_iqr", "mean_sd"])
        self.assertEqual(len(qpcr["plot_points"]), 32)
        self.assertEqual(len(western["plot_points"]), 32)
        self.assertTrue(all(point["value"] > 0 for assay in (qpcr, western) for point in assay["plot_points"]))
        genes = [item["ortholog"]["human"] for item in result["translation"]["outcomes"] if item["ortholog"]]
        self.assertEqual(genes, ["NPPA", "BAX"])
        self.assertEqual(len(result["comparisons"]), 1)
        self.assertFalse(result["comparisons"][0]["eligible"])
        self.assertEqual(self.request("/analyse/calibrate/" + result["id"], {})[0], 400)
        self.assertEqual(result["calibration"]["checked"], 0)
        self.assertFalse((self.store.root / "virtual-mouse" / "calibration.json").exists())
        self.assertEqual(lifecycle.load(self.store, self.project["id"])["stages"]["analyse"]["status"], "not started")

        for extension, mime, prefix in (("svg", "image/svg+xml", b"<?xml"), ("png", "image/png", b"\x89PNG"),
                                        ("pdf", "application/pdf", b"%PDF"), ("legend", "text/plain", b"")):
            with self.subTest(export=extension):
                params = urlencode([("outcome", OUTCOME), ("outcome", PCR)])
                path = f"/analyse/figure/lab/{result['id']}/{extension}?{params}"
                status, headers, raw = self.request(path, attachment=True)
                self.assertEqual(status, 200, raw[:300])
                self.assertIn(mime, headers)
                self.assertIn("SYNTHETIC-evolab-figure.", headers)
                self.assertTrue(raw.startswith(prefix))
                if extension == "legend":
                    self.assertIn(b"SYNTHETIC", raw)
                    self.assertIn(OUTCOME.encode(), raw)
                    self.assertIn(PCR.encode(), raw)
                    self.assertNotIn(BLOT.encode(), raw)
                    self.assertEqual(raw.count(b"median with interquartile range"), 2)
                    self.assertIn(b"Bars show the group median", raw)
                if extension == "png":
                    with Image.open(io.BytesIO(raw)) as image:
                        self.assertAlmostEqual(image.info["dpi"][0], 300, places=1)

    def test_calibration_requires_prospective_checked_real_data_and_is_idempotent(self):
        # Fabricated test values exercise the checked real route in an isolated store.
        forecast_id = freeze(self.store, self.project, self.version)
        rejected = self.run_analysis(self.confirmed("real", observed_at="2025-01-01T00:00:00+00:00"))
        self.assertFalse(rejected["comparisons"][0]["eligible"])
        self.assertEqual(self.request("/analyse/calibrate/" + rejected["id"], {})[0], 400)
        result = self.run_analysis(self.confirmed("real", observed_at="2025-01-03T00:00:00+00:00"))
        self.assertEqual(result["calibration"]["checked"], 0)
        self.assertEqual(len(result["comparisons"]), 1)
        comparison = result["comparisons"][0]
        self.assertTrue(comparison["eligible"])
        self.assertEqual((comparison["forecast_id"], comparison["group"], comparison["visit"]),
                         (forecast_id, "Doxorubicin", VISITS[-1]))
        self.assertEqual(comparison["position"], "inside")
        route = "/analyse/calibrate/" + result["id"]
        status, summary = self.request(route, {})
        self.assertEqual(status, 200, summary)
        self.assertEqual((summary["checked"], summary["covered"]), (1, 1))
        self.assertEqual(self.request(route, {}), (200, summary))
        self.assertEqual(self.request("/analyse/result/" + result["id"])[1]["calibration"], summary)

        overlapping = files(data_kind="real")
        for source in overlapping:
            rows = base64.b64decode(source["data"]).splitlines(keepends=True)
            source["data"] = base64.b64encode(b"".join(row for row in rows if not row.startswith(b"G02-A008,"))).decode()
        again = self.run_analysis(self.confirmed("real", observed_at="2025-01-04T00:00:00+00:00", sources=overlapping))
        self.assertNotEqual(again["comparisons"][0]["measurement_id"], comparison["measurement_id"])
        self.assertEqual(self.request("/analyse/calibrate/" + again["id"], {}), (200, summary))

    def test_calibration_checks_recorded_animal_sex(self):
        freeze(self.store, self.project, self.version)
        sources = files(data_kind="real")
        for source in sources:
            raw = base64.b64decode(source["data"]).replace(b",male,", b",female,")
            source["data"] = base64.b64encode(raw).decode()
        dataset = self.confirmed("real", observed_at="2025-01-03T00:00:00+00:00", sources=sources)
        result = self.run_analysis(dataset)
        self.assertEqual(len(result["comparisons"]), 1)
        self.assertFalse(result["comparisons"][0]["eligible"])
        self.assertIn("recorded sex", result["comparisons"][0]["calibration_note"])
        self.assertEqual(self.request("/analyse/calibrate/" + result["id"], {})[0], 400)

    def test_assay_prediction_uses_group_mean_ratios_without_changing_inference_scale(self):
        freeze(self.store, self.project, self.version, endpoint=PCR)
        result = self.run_analysis(self.confirmed("synthetic"))
        self.assertEqual(len(result["comparisons"]), 1)
        comparison = result["comparisons"][0]
        qpcr = next(outcome for outcome in result["outcomes"] if outcome["outcome"] == PCR)
        means = {entry["group"]: entry["mean"] for entry in qpcr["group_summaries"] if entry["time_point"] == VISITS[-1]}
        self.assertEqual(comparison["scale"], "log2_fold")
        self.assertAlmostEqual(comparison["effect"], math.log2(means["Doxorubicin"] / means["Saline"]))
        self.assertEqual(qpcr["analysis_unit"], "ΔCt")
