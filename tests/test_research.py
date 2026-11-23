import json
import tempfile
import time
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

import numpy as np

from evolab.comparison import BUDGET, search
from evolab.evoscientist import local_connection, parse_estimator, parse_hypotheses
from evolab.evolution import assess, next_config
from evolab.execution import (
    PRIVATE_EVALUATION_ORDER, ContainerTimeout, ExperimentError, Runner, container_command, identical, snapshot,
)
from evolab.protocol import BASELINE, DATASET, DEV_TASKS, HOLDOUT_TASKS, SEEDS, Config
from evolab.research import create_project
from evolab.storage import Store
from evolab.worker import split_indices


class ResearchTests(unittest.TestCase):
    def test_prediction_replay_survives_serialization(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            snapshot(project)
            runner = Runner(project / "snapshot", "local", time.time() + 10)
            result = runner.measure(Config(classifier="knn"))
            recorded = json.loads(json.dumps(result))
            self.assertTrue(identical(recorded, runner.measure(Config(classifier="knn"))))
            recorded["trials"][0]["predictions"][0] += 1
            self.assertFalse(identical(recorded, result))

    def test_scientific_and_workflow_cohorts_are_disjoint(self):
        labels = np.loadtxt(DATASET, delimiter=",", usecols=64, dtype=int)

        def rows(tasks):
            group = set()
            for task in tasks:
                for seed in SEEDS:
                    split = split_indices(labels, task, seed)
                    train, validation, test = map(set, split.values())
                    self.assertFalse(train & validation or train & test or validation & test)
                    self.assertEqual(split["test"], split_indices(labels, task, SEEDS[0])["test"])
                    group.update(train | validation | test)
            return group

        research, development, holdout = rows(("digits",)), rows(DEV_TASKS), rows(HOLDOUT_TASKS)
        self.assertFalse(research & development or research & holdout or development & holdout)

    def test_import_validates_controlled_interventions(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            payload = {"proposals": [{"config": {"classifier": "knn"}, "rationale": "Test local voting."}]}
            project = create_project(store, payload)
            self.assertEqual(project["proposals"][0]["intervention"], "classifier")
            payload["proposals"][0]["config"]["feature"] = "edges"
            with self.assertRaisesRegex(ValueError, "single changes"):
                create_project(store, payload)

    def test_live_response_cannot_expand_the_candidate_space(self):
        choices = {"classifier:knn": asdict(Config(classifier="knn"))}
        response = {"hypotheses": [{"intervention": "classifier:knn", "hypothesis": "Test local voting."}]}
        self.assertEqual(parse_hypotheses(json.dumps(response), 1, choices)[0]["config"], choices["classifier:knn"])
        with self.assertRaisesRegex(ValueError, "exactly 2"):
            parse_hypotheses(json.dumps(response), 2, choices)
        response["hypotheses"] *= 2
        with self.assertRaisesRegex(ValueError, "different allowed intervention"):
            parse_hypotheses(json.dumps(response), 2, choices)
        response["hypotheses"] = [{"intervention": "classifier:invented", "hypothesis": "Test an unlisted model."}]
        with self.assertRaisesRegex(ValueError, "different allowed intervention"):
            parse_hypotheses(json.dumps(response), 1, choices)
        with self.assertRaisesRegex(ValueError, "loopback"):
            local_connection("qwen3:4b", "http://example.org:11434")

    def test_generated_code_is_rejected_by_the_local_worker(self):
        code = parse_estimator(json.dumps({"pairwise": 0, "solve": 0, "vote": 0}))["code"]
        alternate = parse_estimator(json.dumps({"pairwise": 1, "solve": 1, "vote": 1}))["code"]
        self.assertNotEqual(code, alternate)
        compile(alternate, "generated estimator", "exec")
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            snapshot(project)
            local = Runner(project / "snapshot", "local", time.time() + 10)
            with self.assertRaisesRegex(ExperimentError, "restricted Docker container"):
                local.measure(Config(classifier="knn"), code=code)
            with self.assertRaisesRegex(ExperimentError, "restricted Docker container"):
                local.validate_estimator(code)

    def test_isolated_seed_passes_training_labels_only(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            snapshot(project)
            image = "sha256:" + "1" * 64
            with patch("evolab.execution.local_docker", return_value=["docker"]):
                isolated = Runner(project / "snapshot", "docker", time.time() + 10, image=image,
                                  evaluation_order=PRIVATE_EVALUATION_ORDER)
            code = "def fit(x, y, classifier, neighbors, ridge): pass"

            def run_container(_docker, image_id, payload, _timeout):
                self.assertEqual(image_id, image)
                self.assertEqual(set(payload), {"config", "training", "labels", "evaluation", "code"})
                self.assertEqual(len(payload["labels"]), len(payload["training"]))
                return {"predictions": [index % 10 for index in range(len(payload["evaluation"]))],
                        "fit_cpu_seconds": 0.01, "total_cpu_seconds": 0.02}

            with patch("evolab.execution.execute_container", side_effect=run_container) as execute:
                evidence = isolated.measure(Config(classifier="knn"), code=code)
                self.assertEqual(execute.call_count, 3)
                self.assertIn("code_sha256", evidence["request"])
                self.assertEqual(evidence["request"]["evaluation_order"], PRIVATE_EVALUATION_ORDER)
                self.assertTrue(all(
                    not set(trial["training_rows"]) & set(trial["evaluation_rows"]) for trial in evidence["trials"]
                ))
                for trial in evidence["trials"]:
                    order = np.random.default_rng(9301 + trial["seed"]).permutation(len(trial["evaluation_rows"]))
                    self.assertEqual(trial["predictions"], [index % 10 for index in np.argsort(order)])
                failures = isolated.validate_estimator(code)
                self.assertEqual(len(failures), 4)
                self.assertTrue(all("synthetic predictions differ" in failure for failure in failures))
            output = {"predictions": [3], "fit_cpu_seconds": 0.01, "total_cpu_seconds": 0.02}
            with patch("evolab.execution.execute_container", side_effect=[ContainerTimeout("timeout"), output]) as execute:
                self.assertEqual(isolated.run_seed_container({}, 1)["container_attempts"], 2)
                self.assertEqual(execute.call_count, 2)
        command = container_command(["docker"], "test", image)
        self.assertIn("--network=none", command)
        self.assertIn("--read-only", command)
        self.assertIn("--memory=256m", command)
        self.assertIn("--cpus=0.33", command)
        self.assertNotIn("--mount", command)

    def test_search_and_workflow_gate_do_not_repeat_a_holdout(self):
        baseline = {"config": asdict(BASELINE), "accuracy": 0.8}
        candidate, parent, field = next_config("adaptive", [baseline])
        self.assertEqual((candidate.classifier, parent, field), ("knn", BASELINE, "classifier"))

        def comparison(_runner, tasks, original, options, held_out=False):
            return [
                {"task": task, "policy": policy, "accuracy": 0.75 if policy == original else 0.85,
                 "reproduced": True}
                for policy in (original, *options) for task in tasks
            ]

        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            with patch("evolab.evolution.compare", side_effect=comparison) as compare:
                result = assess(store, "first", None, "fixed-suite", "ordered-v1", "ordered")
                self.assertEqual(result["status"], "promoted")
                self.assertEqual(store.registry()["active"], result["version"])
                store.activate("ordered-v1")
                unused = assess(store, "second", None, "fixed-suite", "ordered-v1", "ordered")
                self.assertEqual(unused["status"], "already-assessed")
                self.assertEqual(compare.call_count, 2)
                self.assertEqual(store.registry()["active"], "ordered-v1")

    def test_comparison_search_gives_both_policies_equal_validation_budgets(self):
        class ValidationRunner:
            def __init__(self):
                self.calls = []

            def measure(self, config, task, split="validation", code=None):
                self.calls.append((config, task, split, code))
                return {"accuracy": len(self.calls) / 20}

        with tempfile.TemporaryDirectory() as directory:
            for policy in ("ordered", "adaptive"):
                runner = ValidationRunner()
                result = search(Path(directory), "new-writer-digits", policy, policy, runner, "generated code")
                self.assertEqual(result["completed"], BUDGET["candidates"])
                self.assertEqual(len({call[0] for call in runner.calls}), BUDGET["candidates"] + 1)
                self.assertEqual(runner.calls[0], (BASELINE, "new-writer-digits", "validation", None))
                self.assertTrue(all(call[1:] == ("new-writer-digits", "validation", "generated code")
                                    for call in runner.calls[1:]))


if __name__ == "__main__":
    unittest.main()
