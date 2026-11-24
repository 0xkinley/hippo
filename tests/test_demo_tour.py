import tempfile
import unittest
from pathlib import Path

from evolab import demo_tour, experiment_design, lab_workflow, lifecycle
from evolab.storage import Store


class DemoTourTests(unittest.TestCase):
    def test_reopening_reuses_a_project_with_engine_generated_practice_results(self):
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp))
            first = demo_tour.create(store)
            self.assertEqual(demo_tour.create(store), first)
            projects = lifecycle.projects(store)
            self.assertEqual(len(projects), 1)
            project = projects[0]
            self.assertTrue(project["demo"])
            lock = experiment_design.state(store, project["id"])["versions"][-1]
            self.assertEqual([row["data_kind"] for row in project["lab_runs"]], ["synthetic"])
            result = lab_workflow.result_view(store, project, project["lab_runs"][0]["id"])
            self.assertEqual(result["fingerprint"], lock["fingerprint"])
            self.assertEqual(result["outcomes"][0]["status"], "analysed")
            self.assertEqual(len(result["outcomes"][0]["plot_points"]), 2 * demo_tour.N_PER_GROUP)
            self.assertFalse(project["review_id"])
            self.assertNotEqual(project["stages"]["analyse"]["status"], "done")
            with self.assertRaisesRegex(ValueError, "synthetic measurements"):
                lab_workflow.inspect(store, project, {"fingerprint": lock["fingerprint"], "data_kind": "real"})


if __name__ == "__main__":
    unittest.main()
