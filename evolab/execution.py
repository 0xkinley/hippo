"""Run experiments and score their predictions outside the worker."""

import csv
import gzip
import hashlib
import json
import math
import os
import re
import selectors
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from urllib.parse import urlsplit
from uuid import uuid4

import numpy as np

from .protocol import CLASSIFIERS, DATASET, SEEDS, TASKS, Config
from .storage import sha256, write_bytes
from .worker import evaluation_images, features, split_indices, train

SOURCE_FILES = (
    "__init__.py", "protocol.py", "worker.py", "evolution.py", "harness2_adapter.py",
    "evoscientist.py", "container_worker.py", "execution.py",
)
RUNTIME_ENV = {
    "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1",
    "VECLIB_MAXIMUM_THREADS": "1", "MKL_NUM_THREADS": "1",
}
WORKER_IMAGE = "evolab-worker:local"
CONTAINER_LIMITS = {
    "network": "none", "root_filesystem": "read-only", "host_mounts": 0,
    "user": "65534:65534", "cpu_cores": 0.33, "memory_mib": 256,
    "pids": 24, "max_seconds": 25, "max_output_bytes": 131072,
}
PRIVATE_EVALUATION_ORDER = "permuted-v1"


class ExperimentError(RuntimeError):
    pass


class ContainerTimeout(ExperimentError):
    pass


def local_docker():
    endpoint = os.environ.get("DOCKER_HOST")
    try:
        if not endpoint:
            endpoint = subprocess.check_output(
                ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
                text=True, stderr=subprocess.PIPE, timeout=5,
            ).strip()
        url = urlsplit(endpoint)
        if url.scheme != "unix" or url.netloc or not Path(url.path).is_absolute() or url.query or url.fragment:
            raise ExperimentError("Generated experiments require a local Docker Unix socket.")
        return ["docker", "--host", endpoint]
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise ExperimentError("Could not resolve the local Docker endpoint.") from error


def worker_image_id():
    try:
        image = subprocess.check_output(
            local_docker() + ["image", "inspect", "--format", "{{.Id}}", WORKER_IMAGE],
            text=True, stderr=subprocess.PIPE, timeout=5,
        ).strip()
    except (OSError, subprocess.SubprocessError) as error:
        raise ExperimentError("Start Docker and build the image with Dockerfile.worker before running generated code.") from error
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", image):
        raise ExperimentError("Docker did not return an immutable worker image ID.")
    return image


def container_command(docker, name, image):
    limits = CONTAINER_LIMITS
    memory = f"{limits['memory_mib']}m"
    return docker + [
        "run", "--rm", "--pull=never", "-i", "--name", name,
        "--network=none", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
        "--ipc=none", "--log-driver=none", f"--memory={memory}", f"--memory-swap={memory}",
        f"--pids-limit={limits['pids']}", f"--cpus={limits['cpu_cores']}", f"--user={limits['user']}",
        "--ulimit", "nofile=128:128", "--entrypoint", "python", image,
        "-I", "-B", "-u", "-m", "evolab.container_worker",
    ]


def collect_output(process, deadline):
    output = {"stdout": bytearray(), "stderr": bytearray()}
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ, "stdout")
        selector.register(process.stderr, selectors.EVENT_READ, "stderr")
        while selector.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ContainerTimeout("The container exceeded its execution time limit.")
            for key, _ in selector.select(remaining):
                chunk = os.read(key.fd, 8192)
                if not chunk:
                    selector.unregister(key.fileobj)
                    continue
                output[key.data].extend(chunk)
                if sum(map(len, output.values())) > CONTAINER_LIMITS["max_output_bytes"]:
                    raise ExperimentError("The container exceeded its output limit.")
    process.wait(timeout=max(0, deadline - time.monotonic()))
    return output["stdout"], output["stderr"]


def execute_container(docker, image, payload, timeout):
    name = f"evolab-{uuid4().hex[:12]}"
    deadline = time.monotonic() + timeout
    try:
        with TemporaryFile() as request, TemporaryDirectory(prefix="evolab-docker-") as config:
            request.write(json.dumps(payload, allow_nan=False, separators=(",", ":")).encode())
            request.seek(0)
            environment = {"PATH": os.environ.get("PATH", os.defpath), "DOCKER_CONFIG": config}
            with subprocess.Popen(
                container_command(docker, name, image), stdin=request, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, env=environment,
            ) as process:
                try:
                    output, errors = collect_output(process, deadline)
                except BaseException:
                    process.kill()
                    try:
                        subprocess.run(docker + ["rm", "-f", name], capture_output=True, timeout=3, env=environment)
                    except (OSError, subprocess.TimeoutExpired):
                        pass
                    raise
            if process.returncode:
                raise ExperimentError(errors.decode(errors="replace").strip()[-1200:] or "The container exited with an error.")
            return json.loads(output)
    except subprocess.TimeoutExpired as error:
        raise ContainerTimeout("The container exceeded its execution time limit.") from error
    except (OSError, ValueError) as error:
        raise ExperimentError(f"Container execution failed: {error}") from error


def snapshot(project_dir):
    destination = project_dir / "snapshot"
    files = {f"evolab/{name}": Path(__file__).parent / name for name in SOURCE_FILES}
    files["evolab/data/digits.csv.gz"] = DATASET
    files["evolab/data/README.md"] = DATASET.with_name("README.md")
    manifest = {}
    for name, source in files.items():
        target = destination / name
        write_bytes(target, source.read_bytes())
        manifest[name] = sha256(target)
    return manifest


class Runner:
    def __init__(self, source, executor, deadline, image=None, evaluation_order=None, dataset=None):
        self.source = source
        self.snapshot_package = "hippo" if (source / "hippo").is_dir() else "evolab"
        self.executor = executor
        self.deadline = deadline
        if dataset is not None and image is None:
            raise ExperimentError("Comparison datasets require the isolated Docker worker.")
        path = dataset if dataset is not None else source / self.snapshot_package / "data/digits.csv.gz"
        with gzip.open(path, "rt") as dataset:
            self.labels = [int(row[-1]) for row in csv.reader(dataset)]
        self.image = image
        self.evaluation_order = evaluation_order
        if image is not None:
            if executor != "docker" or not re.fullmatch(r"sha256:[a-f0-9]{64}", image):
                raise ExperimentError("Isolated execution requires a pinned Docker image.")
            self.docker = local_docker()
            self.images = np.loadtxt(path, delimiter=",", usecols=range(64)).reshape(-1, 8, 8) / 16.0
            self.label_array = np.asarray(self.labels, dtype=np.int16)

    def validate_estimator(self, code):
        if self.image is None:
            raise ExperimentError("Generated code can only be checked inside a restricted Docker container.")
        rng = np.random.default_rng(291)
        training = rng.normal(size=(15, 7))
        labels = np.repeat([2, 5, 9], 5)
        evaluation = rng.normal(size=(9, 7))
        configs = [Config(classifier=classifier) for classifier in CLASSIFIERS] + [Config(classifier="knn", neighbors=1)]

        def check(config):
            expected = train(training, labels, config)(evaluation).tolist()
            payload = {
                "config": asdict(config), "training": training.tolist(), "labels": labels.tolist(),
                "evaluation": evaluation.tolist(), "code": code,
            }
            try:
                actual = self.run_seed_container(payload, len(evaluation))["predictions"]
            except ExperimentError as error:
                return f"{config.label}: {str(error).splitlines()[-1]}"
            if actual != expected:
                return f"{config.label}: synthetic predictions differ from the specified algorithm."
            return None

        with ThreadPoolExecutor(max_workers=3) as workers:
            return [failure for failure in workers.map(check, configs) if failure is not None]

    def isolated_seed(self, config, task, split, seed, code):
        indices = split_indices(self.label_array, task, seed)
        training, evaluation = indices["train"], indices[split]
        observed = evaluation_images(self.images, evaluation, TASKS[task][2])
        order = None
        if self.evaluation_order == PRIVATE_EVALUATION_ORDER:
            order = np.random.default_rng(9301 + seed).permutation(len(evaluation))
            observed = observed[order]
        payload = {
            "config": asdict(config),
            "training": features(self.images[training], config.feature).tolist(),
            "labels": self.label_array[training].tolist(),
            "evaluation": features(observed, config.feature).tolist(),
        }
        if code is not None:
            payload["code"] = code
        result = self.run_seed_container(payload, len(evaluation))
        if order is not None:
            predictions = result["predictions"]
            result["predictions"] = [predictions[index] for index in np.argsort(order)]
        return {"seed": seed, "training_rows": training, "evaluation_rows": evaluation, **result}

    def run_seed_container(self, payload, evaluation_count):
        result = None
        for attempt in (1, 2):
            remaining = self.deadline - time.time()
            if remaining <= 0:
                raise ExperimentError("The project wall-clock budget expired.")
            try:
                result = execute_container(
                    self.docker, self.image, payload, min(CONTAINER_LIMITS["max_seconds"], remaining),
                )
                break
            except ContainerTimeout:
                if attempt == 2:
                    raise
        if not isinstance(result, dict):
            raise ExperimentError("The container returned invalid prediction evidence.")
        predictions = result.get("predictions")
        if not isinstance(predictions, list) or len(predictions) != evaluation_count or any(
            type(value) is not int or not 0 <= value <= 9 for value in predictions
        ):
            raise ExperimentError("The container returned an invalid digit prediction.")
        timings = {}
        for field in ("fit_cpu_seconds", "total_cpu_seconds"):
            value = result.get(field)
            if type(value) not in (int, float) or not 0 <= value <= CONTAINER_LIMITS["max_seconds"] or not math.isfinite(value):
                raise ExperimentError("The container returned invalid execution timing.")
            timings[field] = value
        return {"predictions": predictions, "container_attempts": attempt, **timings}

    def measure(self, config, task="digits", split="validation", seeds=SEEDS, code=None):
        start = time.monotonic()
        remaining = self.deadline - time.time()
        if remaining <= 0:
            raise ExperimentError("The project wall-clock budget expired.")
        request = {"config": asdict(config), "task": task, "split": split, "seeds": list(seeds)}
        if self.image is not None:
            request["image"] = self.image
            if self.evaluation_order:
                request["evaluation_order"] = self.evaluation_order
            if code is not None:
                request["code_sha256"] = hashlib.sha256(code.encode()).hexdigest()
            with ThreadPoolExecutor(max_workers=3) as workers:
                trials = list(workers.map(lambda seed: self.isolated_seed(config, task, split, seed, code), seeds))
        else:
            if code is not None:
                raise ExperimentError("Generated code can only run inside a restricted Docker container.")
            trials = self.measure_fixed(request, remaining)
        for trial in trials:
            rows, predictions = trial["evaluation_rows"], trial["predictions"]
            if not rows or len(rows) != len(predictions) or set(rows) & set(trial["training_rows"]):
                raise ExperimentError("Worker returned inconsistent split evidence.")
            trial["accuracy"] = sum(self.labels[row] == prediction for row, prediction in zip(rows, predictions)) / len(rows)
        return {
            "request": request, "trials": trials, "accuracy": sum(item["accuracy"] for item in trials) / len(trials),
            "wall_seconds": time.monotonic() - start,
            "fit_cpu_seconds": sum(item["fit_cpu_seconds"] for item in trials),
            "total_cpu_seconds": sum(item["total_cpu_seconds"] for item in trials),
        }

    def measure_fixed(self, request, remaining):
        command = [sys.executable, "-B", "-s", "-m", self.snapshot_package + ".worker"]
        environment = RUNTIME_ENV
        container = None
        if self.executor == "docker":
            container = f"evolab-{uuid4().hex[:12]}"
            command = [
                "docker", "run", "--rm", "--pull=never", "-i", "--name", container,
                "--network=none", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
                "--memory=512m", "--pids-limit=32", "--cpus=1", "--user=65534:65534",
                "--mount", f"type=bind,source={self.source},target=/work,readonly",
                "--workdir=/work", "--entrypoint=python", WORKER_IMAGE, "-B", "-s", "-m", self.snapshot_package + ".worker",
            ]
            environment = None
        try:
            response = subprocess.run(
                command, cwd=self.source, env=environment, input=json.dumps(request),
                capture_output=True, text=True, timeout=min(25, remaining), check=True,
            )
        except subprocess.TimeoutExpired as error:
            if container:
                try:
                    subprocess.run(["docker", "rm", "-f", container], capture_output=True, timeout=3)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            raise ExperimentError("The experiment exceeded its execution time limit.") from error
        except subprocess.CalledProcessError as error:
            raise ExperimentError(error.stderr.strip()[-1000:] or "Experiment exited with an error.") from error
        except OSError as error:
            raise ExperimentError(str(error)) from error
        return json.loads(response.stdout)


def identical(first, second):
    fields = ("seed", "training_rows", "evaluation_rows", "predictions")
    return first["request"] == second["request"] and [
        tuple(trial[field] for field in fields) for trial in first["trials"]
    ] == [
        tuple(trial[field] for field in fields) for trial in second["trials"]
    ]


def paired_interval(baseline, candidate, labels):
    if baseline["request"]["seeds"] != candidate["request"]["seeds"]:
        raise ExperimentError("Verification seeds do not match.")
    rows = baseline["trials"][0]["evaluation_rows"]
    if any(trial["evaluation_rows"] != rows for run in (baseline, candidate) for trial in run["trials"]):
        raise ExperimentError("Verification must use identical test examples across all trials.")
    targets = np.asarray([labels[row] for row in rows])
    baseline_correct = np.asarray([trial["predictions"] == targets for trial in baseline["trials"]])
    candidate_correct = np.asarray([trial["predictions"] == targets for trial in candidate["trials"]])
    differences = candidate_correct.mean(axis=0) - baseline_correct.mean(axis=0)
    sample = np.random.default_rng(352).integers(len(rows), size=(4000, len(rows)))
    lower, upper = np.quantile(differences[sample].mean(axis=1), [0.025, 0.975])
    return [float(lower), float(upper)]
