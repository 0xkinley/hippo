import tempfile
import unittest
from unittest.mock import patch

from evolab import design_workflow, experiment_design, lifecycle, virtual_mouse
from evolab.storage import Store, write_json


class SimulationPreviewTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.store = Store(workspace.name)
        self.project = lifecycle.create(self.store, "Does exposure A change ejection fraction?")
        self.folder = lifecycle.project_dir(self.store, self.project["id"])
        self.project_path = self.folder / "project.json"
        endpoint = "Ejection fraction"
        design = {"primary_outcome": endpoint, "secondary_outcomes": [], "species": "mouse",
                  "strain": "A", "sex": "female", "time_points": ["Day 28"], "layout": "two_group", "alpha": .05,
                  "arms": [{"name": "Vehicle", "intervention": "", "coexposure": "", "cumulative_dose_mg_kg": None},
                           {"name": "Exposure A plus B", "intervention": "A", "coexposure": "B",
                            "cumulative_dose_mg_kg": 10}]}
        version = {"version": 1, "parent": None, "design": design}
        version["fingerprint"] = experiment_design._hash(version)
        self.project["experiment_design"] = {**experiment_design._initial(), "versions": [version]}
        write_json(self.project_path, self.project)
        self.payload = {"fingerprint": version["fingerprint"], "endpoint": endpoint, "day": 27,
                        "dose": 8, "include_coexposure": False}
        self.papers = [{"pmid": pmid, "digest": pmid + "-v1", "species": "mouse", "status": "checked", "by": "checked by researcher",
                        "producer": "EvoLab researcher edit", "publication_types": ["Journal Article"], "findings": []}
                       for pmid in ("101", "102")]
        for paper, value in zip(self.papers, (50, 48)):
            virtual_mouse.save_measurement(self.folder, self.papers, {
                "pmid": paper["pmid"], "species": "mouse", "endpoint": endpoint, "record_type": "arms",
                "exposure": "A", "coexposure": "", "comparator": "Vehicle", "strain": "A", "sex": "female",
                "locator": "Table 1", "day": 27, "dose_mg_kg": 8, "unit": "%",
                "control_mean": 60, "treated_mean": value, "control_sd": 3, "treated_sd": 4,
                "control_n": 10, "treated_n": 10,
            })
        evidence = patch.object(design_workflow, "current_evidence", return_value=(self.folder, self.papers))
        evidence.start()
        self.addCleanup(evidence.stop)

    def test_preview_uses_the_same_prediction_as_a_saved_run_without_writing(self):
        before = self.project_path.read_bytes()
        preview = design_workflow.preview_simulation(self.store, self.project, self.payload)
        self.assertEqual(preview["data_kind"], virtual_mouse.STAMP)
        self.assertEqual(preview["arm_name"], "Exposure A plus B")
        self.assertEqual(preview["arm"], 1)
        self.assertEqual(preview["endpoint"], "Ejection fraction")
        self.assertEqual(preview["day"], 27)
        self.assertEqual(preview["prediction"]["status"], "predicted")
        self.assertEqual(preview["prediction"]["effect"], -11)
        self.assertEqual(preview["prediction"]["query"]["coexposure"], "")
        self.assertEqual(preview["prediction"]["query"]["dose_mg_kg"], 8)
        self.assertEqual({row["pmid"] for row in preview["observations"]}, {"101", "102"})
        self.assertEqual(self.project_path.read_bytes(), before)
        self.assertFalse((self.folder / "simulations").exists())
        self.assertFalse((self.store.root / "virtual-mouse").exists())
        saved = design_workflow.simulate(self.store, self.project, {**self.payload, "n": 6, "seed": 0})
        self.assertEqual(saved["predictions"][preview["arm_name"]], preview["prediction"])

    def test_started_simulation_cannot_write_after_search_changes(self):
        version = self.project["experiment_design"]["versions"][0]
        version.pop("fingerprint")
        version["design"]["time_points"] = ["Day 27"]
        version["design"]["arms"][1].update(cumulative_dose_mg_kg=8, coexposure="")
        version["fingerprint"] = experiment_design._hash(version)
        self.project["review_id"] = "a" * 64
        write_json(self.project_path, self.project)
        payload = {**self.payload, "fingerprint": version["fingerprint"], "n": 6, "seed": 0}

        def advance_review(store, project):
            updated = lifecycle.load(store, project["id"])
            updated.update(review_id="b" * 64, search_version=2)
            write_json(self.project_path, updated)
            return self.folder, self.papers

        with patch.object(design_workflow, "current_evidence", side_effect=advance_review):
            with self.assertRaisesRegex(ValueError, "evidence search changed"):
                design_workflow.simulate(self.store, self.project, payload)
        project = lifecycle.load(self.store, self.project["id"])
        self.assertNotIn("last_simulation", project)
        self.assertEqual(project["stages"]["simulate"]["status"], "not started")
        self.assertFalse((self.folder / "simulations").exists())
        self.assertFalse((self.store.root / "virtual-mouse").exists())

    def test_previous_run_flagged_even_with_identical_evidence(self):
        self.project["review_id"] = "a" * 64
        write_json(self.project_path, self.project)
        run = design_workflow.simulate(self.store, self.project, {**self.payload, "n": 6, "seed": 0})
        self.assertEqual(run["review_id"], self.project["review_id"])
        project = lifecycle.load(self.store, self.project["id"])
        path = self.folder / "simulations" / (run["id"] + ".json")
        self.assertFalse(design_workflow.simulation_state(self.store, project)["last_run"]["sources_changed"])

        earlier_run = {key: value for key, value in run.items() if key != "review_id"}
        new_project = {**project, "review_id": "b" * 64, "search_version": 2}
        for saved in (run, earlier_run):
            write_json(path, saved)
            original = path.read_bytes()
            old_run = design_workflow.simulation_state(self.store, new_project)["last_run"]
            self.assertEqual(old_run["id"], run["id"])
            self.assertTrue(old_run["sources_changed"])
            self.assertEqual(path.read_bytes(), original)

    def test_unsupported_settings_return_a_reason_and_no_forecast(self):
        result = design_workflow.preview_simulation(self.store, self.project, {**self.payload, "day": 30})
        prediction = result["prediction"]
        self.assertEqual(prediction["status"], "outside the evidence")
        self.assertIn("observed range is 27", prediction["reason"])
        self.assertIsNone(prediction["effect"])
        self.assertIsNone(prediction["prediction_interval"])
        choice, = result["options"]
        self.assertEqual((choice["day"], choice["dose"], choice["kind"], choice["studies"]), (27, 8, "forecast", 2))
        self.assertIsNotNone(choice["prediction_interval"])

    def test_single_publication_is_an_observation_at_its_exact_setting(self):
        with patch.object(design_workflow, "current_evidence", return_value=(self.folder, self.papers[:1])):
            result = design_workflow.preview_simulation(self.store, self.project, {**self.payload, "day": 30})
            at_visit = design_workflow.preview_simulation(self.store, self.project, self.payload)
        self.assertEqual(result["observations"], [])
        choice, = result["options"]
        self.assertEqual((choice["day"], choice["dose"], choice["kind"], choice["studies"]), (27, 8, "measured", 1))
        self.assertIsNone(choice["effect"])
        self.assertIsNone(choice["prediction_interval"])
        observation, = at_visit["observations"]
        self.assertEqual((observation["pmid"], observation["effect"]), ("101", -10))
        self.assertIsNone(at_visit["prediction"]["effect"])

    def test_preview_and_run_reject_the_same_invalid_scenarios(self):
        for changes, message in [
            ({"fingerprint": "stale"}, "current locked design"),
            ({"endpoint": "unplanned endpoint"}, "preregistered outcome"),
            ({"day": True}, "observation day"),
            ({"day": float("inf")}, "observation day"),
            ({"arm": 0}, "Intervention arm"),
            ({"dose": 10**500}, "cumulative dose"),
            ({"dose": float("nan")}, "cumulative dose"),
            ({"include_coexposure": 1}, "co-exposure"),
        ]:
            for run in (design_workflow.preview_simulation, design_workflow.simulate):
                with self.subTest(changes=changes, path=run.__name__), self.assertRaisesRegex(ValueError, message):
                    run(self.store, self.project, {**self.payload, "n": 6, "seed": 0, **changes})
