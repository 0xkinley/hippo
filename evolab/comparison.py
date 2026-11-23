"""Compare two frozen workflows on untouched dataset inputs."""

import gzip
import hashlib
import io
import re
import struct
import time
from dataclasses import asdict
from pathlib import Path

import numpy as np

from .evolution import POLICIES, next_config
from .execution import CONTAINER_LIMITS, PRIVATE_EVALUATION_ORDER, ExperimentError, Runner, identical, paired_interval, snapshot, worker_image_id
from .protocol import BASELINE, DATASET, SEEDS, TASKS, Config
from .research import generate_checked_estimator, read_estimator, verify
from .storage import read_json, sha256, utc_now, write_bytes, write_json

COMPARISON_TASKS = {
    "new-writer-digits": "UCI digits from a new writer cohort",
    "fashion-clothing": "Fashion-MNIST clothing",
    "fashion-footwear-bags": "Fashion-MNIST footwear and bags",
}
SOURCE_NAMES = ("optdigits.tra", "t10k-images-idx3-ubyte.gz", "t10k-labels-idx1-ubyte.gz", "fashion-LICENSE")
FASHION_MD5 = ("bef4ecab320f06d8554ea6380940ec79", "bb300cfdad3c16e7a12a480ee83cd310")
ROWS_PER_CLASS = 128
BUDGET = {"candidates": 16, "seconds": 120}
GATE = {"minimum_mean_gain": 0.01, "maximum_task_regression": 0.01, "require_replay": True}


def fashion_rows(image_path, label_path):
    image_file, label_file = image_path.read_bytes(), label_path.read_bytes()
    for data, digest in zip((image_file, label_file), FASHION_MD5):
        if hashlib.md5(data, usedforsecurity=False).hexdigest() != digest:
            raise ValueError("Fashion-MNIST input does not match the publisher's checksum.")
    images, labels = gzip.decompress(image_file), gzip.decompress(label_file)
    magic, count, height, width = struct.unpack(">IIII", images[:16])
    label_magic, label_count = struct.unpack(">II", labels[:8])
    if (magic, label_magic, count, label_count, height, width) != (2051, 2049, 10000, 10000, 28, 28):
        raise ValueError("Unexpected Fashion-MNIST dimensions.")
    pixels = np.frombuffer(images, dtype=np.uint8, offset=16).reshape(count, height, width)
    edges = np.linspace(0, 28, 9)
    positions = np.arange(28)
    overlap = np.minimum(edges[1:, None], positions + 1) - np.maximum(edges[:-1, None], positions)
    pooling = np.maximum(overlap, 0) / 3.5
    scaled = np.rint((pooling @ pixels @ pooling.T) * (16 / 255)).astype(np.int16)
    return np.column_stack((scaled.reshape(count, 64), np.frombuffer(labels, dtype=np.uint8, offset=8)))


def write_tasks(inputs, output):
    originals = [inputs / name for name in SOURCE_NAMES]
    uci = np.loadtxt(originals[0], delimiter=",", dtype=np.int16)
    if uci.shape != (3823, 65) or not np.all((uci[:, :-1] >= 0) & (uci[:, :-1] <= 16)):
        raise ValueError("Expected the 3,823-row original UCI training cohort.")
    previous = {row.tobytes() for row in np.loadtxt(DATASET, delimiter=",", dtype=np.int16)[:, :-1]}
    fresh = np.asarray([row for row in uci if row[:-1].tobytes() not in previous])
    fashion = fashion_rows(*originals[1:3])
    write_bytes(output / "fashion-LICENSE", originals[3].read_bytes())

    datasets = {}
    for index, task in enumerate(COMPARISON_TASKS):
        rows = fresh if task == "new-writer-digits" else fashion
        classes = TASKS[task][1]
        samples = []
        for label in classes:
            eligible = rows[rows[:, -1] == label]
            if len(eligible) < ROWS_PER_CLASS:
                raise ValueError(f"Too few untouched rows for class {label} in {task}.")
            rng = np.random.default_rng(8250 + index * 10 + label)
            samples.extend(eligible[rng.permutation(len(eligible))[:ROWS_PER_CLASS]])
        csv = io.StringIO()
        np.savetxt(csv, np.asarray(samples), fmt="%d", delimiter=",")
        relative = f"datasets/{task}.csv.gz"
        write_bytes(output / relative, gzip.compress(csv.getvalue().encode(), mtime=0))
        datasets[task] = {"path": relative, "rows": len(samples), "labels": list(classes)}
    return datasets, {path.name: sha256(path) for path in originals}, len(uci) - len(fresh)


def search(output, task, version, policy, runner, code):
    directory = Path("search") / task / version
    rows = []
    for index in range(BUDGET["candidates"] + 1):
        name = "baseline" if index == 0 else f"exp-{index:02}"
        config, parent, intervention = (BASELINE, None, "baseline") if index == 0 else next_config(policy, rows)
        path = directory / f"{name}.json"
        row = {
            "id": name, "config": asdict(config), "artifact": str(path), "intervention": intervention,
            "parent": asdict(parent) if parent is not None else None,
        }
        try:
            evidence = runner.measure(config, task, code=code if index else None)
        except ExperimentError as error:
            if index == 0:
                raise
            row.update(status="failed", error=str(error))
            write_json(output / path, row)
        else:
            row.update(status="completed", accuracy=evidence["accuracy"])
            write_json(output / path, {"proposal": row, **evidence})
        rows.append(row)

    winner = max((row for row in rows if row["status"] == "completed"), key=lambda row: row["accuracy"])
    return {"trials": rows, "winner": winner, "completed": sum(row["status"] == "completed" for row in rows[1:])}


def task_result(results, original, optimized, labels):
    old, new = (results[version] for version in (original, optimized))
    left, right = old["evidence"]["test_runs"], new["evidence"]["test_runs"]
    if not identical(left["baseline"], right["baseline"]):
        raise ExperimentError("The shared test baseline failed exact replay across workflows.")
    return {
        "original_accuracy": left["candidate"]["accuracy"],
        "optimized_accuracy": right["candidate"]["accuracy"],
        "difference": right["candidate"]["accuracy"] - left["candidate"]["accuracy"],
        "interval": paired_interval(left["candidate"], right["candidate"], labels),
        "examples": len(left["candidate"]["trials"][0]["evaluation_rows"]),
        "replayed": all(row["evidence"]["validation_reproduced"] and row["evidence"]["test_reproduced"]
                        for row in (old, new)),
    }


def benchmark(store, inputs, output, original, optimized, connection):
    if original == optimized:
        raise ValueError("Choose different original and optimized workflow versions.")
    if any(not re.fullmatch(r"[a-z][a-z0-9-]*", version) for version in (original, optimized)):
        raise ValueError("Invalid workflow version name.")
    registry = store.registry()
    try:
        policies = {version: registry["versions"][version]["policy"] for version in (original, optimized)}
    except KeyError as error:
        raise ValueError("Select workflow versions from the saved registry.") from error
    if any(policy not in POLICIES for policy in policies.values()):
        raise ValueError("The saved workflow policy is unavailable.")
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    image = worker_image_id()
    files = snapshot(output)
    for name in ("comparison.py", "research.py"):
        relative = f"evolab/{name}"
        destination = output / "snapshot" / relative
        write_bytes(destination, Path(__file__).with_name(name).read_bytes())
        files[relative] = sha256(destination)

    datasets, input_hashes, overlap = write_tasks(inputs, output)
    protocol = {
        "frozen_at": utc_now(), "versions": policies, "original": original, "optimized": optimized,
        "tasks": datasets, "inputs_sha256": input_hashes, "prior_uci_duplicates_removed": overlap,
        "budget_per_arm_per_task": BUDGET, "seeds": list(SEEDS), "metric": "mean accuracy",
        "selection": "Highest validation accuracy, ties favor the earliest trial.",
        "verification": "Exact validation and test replay. Paired bootstrap by test image over all seeds.",
        "gate": GATE,
    }
    write_json(output / "protocol.json", protocol)
    start = time.monotonic()
    runner = Runner(output / "snapshot", "docker", time.time() + BUDGET["seconds"],
                    image=image, evaluation_order=PRIVATE_EVALUATION_ORDER)
    generation = generate_checked_estimator(
        output, connection, "Compare frozen search policies on unseen image classification tasks.",
        runner.deadline, runner, lambda message: print(message, flush=True),
    )
    setup = time.monotonic() - start
    code = read_estimator(output, generation)
    print(f"Shared generated estimator {generation['sha256'][:12]} passed synthetic checks.", flush=True)

    selections = {}
    for index, (task, data) in enumerate(datasets.items()):
        selections[task] = {}
        order = (original, optimized) if index % 2 == 0 else (optimized, original)
        for version in order:
            start = time.monotonic()
            runner = Runner(output / "snapshot", "docker", time.time() + BUDGET["seconds"] - setup,
                            image=image, evaluation_order=PRIVATE_EVALUATION_ORDER, dataset=output / data["path"])
            attempts = search(output, task, version, policies[version], runner, code)
            attempts["active_seconds"] = time.monotonic() - start
            selections[task][version] = attempts
            print(f"{COMPARISON_TASKS[task]} · {version} · {attempts['completed']}/16 candidates · "
                  f"locked {Config(**attempts['winner']['config']).label}", flush=True)
    write_json(output / "validation-selection.json", selections)

    results, comparisons = {}, {}
    for task, selections_for_task in selections.items():
        results[task] = {}
        for version, arm in selections_for_task.items():
            start = time.monotonic()
            remaining = BUDGET["seconds"] - setup - arm["active_seconds"]
            runner = Runner(output / "snapshot", "docker", time.time() + remaining,
                            image=image, evaluation_order=PRIVATE_EVALUATION_ORDER,
                            dataset=output / datasets[task]["path"])
            winner = arm["winner"]
            evidence = verify(output, runner, arm["trials"][0], winner,
                              code=code if winner["id"] != "baseline" else None, task=task)
            result = {
                "evidence": evidence, "winner": winner, "completed": arm["completed"],
                "seconds_including_setup": setup + arm["active_seconds"] + time.monotonic() - start,
            }
            results[task][version] = result
            write_json(output / "verification" / task / f"{version}.json", result)
            if "test_runs" not in evidence:
                raise ExperimentError(f"Verification did not finish for {task}, {version}: {evidence['status']}.")
        comparisons[task] = task_result(results[task], original, optimized, runner.labels)

    mean = sum(row["difference"] for row in comparisons.values()) / len(comparisons)
    passed = (
        mean >= GATE["minimum_mean_gain"]
        and min(row["difference"] for row in comparisons.values()) >= -GATE["maximum_task_regression"]
        and all(row["replayed"] for row in comparisons.values())
    )
    summary = {
        "protocol": protocol, "worker_image": image, "evaluation_order": PRIVATE_EVALUATION_ORDER,
        "limits": CONTAINER_LIMITS, "shared_setup_seconds": setup, "code_generation": generation,
        "tasks": comparisons, "mean_difference": mean, "passed_workflow_gate": passed,
    }
    write_json(output / "comparison.json", summary)
    write_json(output / "state.json", {"status": "completed", "finished": utc_now(), "comparison": "comparison.json"})
    write_report(output, summary, results)
    artifacts = {
        str(path.relative_to(output)): sha256(path)
        for path in sorted(output.rglob("*"))
        if path.is_file() and "snapshot" not in path.relative_to(output).parts and path.name != "state.json"
    }
    write_json(output / "manifest.json", {"provenance": {"files": files, "worker_image": image}, "artifacts": artifacts})
    return summary


def write_report(output, summary, results):
    protocol = summary["protocol"]
    original, optimized = protocol["original"], protocol["optimized"]
    mean = summary["mean_difference"] * 100
    decision = "met" if summary["passed_workflow_gate"] else "did not meet"
    lines = [
        "# Workflow comparison on unseen image-classification tasks", "",
        f"The optimized workflow **{decision} the existing workflow gate**. "
        f"Mean held-out accuracy difference **{mean:+.2f} percentage points** across three tasks.",
        "",
        f"Original workflow `{original}`. Harness²-optimized workflow `{optimized}`. Both used the same "
        "[generated estimator](generated/estimator.py), pinned Docker image, candidate budget of 16, "
        "120-second active time limit per task, and seeds 17, 43 and 79. Shared code generation and synthetic checks "
        f"took {summary['shared_setup_seconds']:.1f} seconds and were charged to each arm. "
        "All six validation winners were frozen before opening the test results.",
        "",
        "| Task | Test images | Original | Optimized | Difference | Paired 95% interval |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for task, row in summary["tasks"].items():
        low, high = (value * 100 for value in row["interval"])
        lines.append(
            f"| {COMPARISON_TASKS[task]} | {row['examples']} | {row['original_accuracy']:.2%} | "
            f"{row['optimized_accuracy']:.2%} | {row['difference'] * 100:+.2f} pp | {low:+.2f} to {high:+.2f} pp |"
        )
    lines += [
        "", "## Candidate selection and replay", "",
        "| Task | Workflow | Validation winner | Candidates completed | Seconds | Exact replay |",
        "| --- | --- | --- | ---: | ---: | --- |",
    ]
    for task, arms in results.items():
        for version, arm in arms.items():
            winner = arm["winner"]
            label = Config(**winner["config"]).label
            replay = arm["evidence"]["test_reproduced"] and arm["evidence"]["validation_reproduced"]
            lines.append(
                f"| {COMPARISON_TASKS[task]} | {version} | [{winner['id']} · {label}]({winner['artifact']}) | "
                f"{arm['completed']}/16 | {arm['seconds_including_setup']:.1f} | {'Yes' if replay else 'No'} |"
            )
    lines += [
        "", "The gate requires at least 1 percentage point mean gain, no task regression above 1 point, and exact replay. "
        "Per-task intervals resample test images and average predictions across seeds before comparing methods. "
        "The mean gives the three tasks equal weight.",
    ]
    if cost := summary.get("cost_profile"):
        lines.extend(cost_lines(summary, cost))
    lines += [
        "", "## Data", "",
        "- UCI train-cohort images came from a separate writer group from the original EvoLab data. "
        f"{protocol['prior_uci_duplicates_removed']} exact pixel matches were excluded before sampling. "
        "[UCI Optical Recognition of Handwritten Digits](https://doi.org/10.24432/C50P49).",
        "- Fashion-MNIST images were area-pooled to 8 × 8 and split into disjoint clothing and footwear/bag "
        "label groups. The experiment re-partitioned the published test-file rows into train, validation and test. "
        "[Fashion-MNIST data and license](https://github.com/zalandoresearch/fashion-mnist).",
        "- Each task sampled 128 examples per label before partitioning. Test sets used 32 rows per label. "
        "These are three image-classification tasks across two source datasets.",
        "", "[Frozen protocol](protocol.json) · [Validation selection](validation-selection.json) · "
        "[Code generation evidence](code-generation.json) · [Artifact manifest](manifest.json)",
    ]
    write_bytes(output / "report.md", ("\n".join(lines) + "\n").encode())


def cost_lines(summary, cost):
    original, optimized = (summary["protocol"][name] for name in ("original", "optimized"))
    development = cost["optimization"]
    full, base, extra = (development[key] for key in ("full", "original_development", "extra"))
    shared = cost["shared_generation"]
    calls = shared["model_calls"]
    call_label = "call" if calls == 1 else "calls"
    lines = [
        "", "## Cost of Harness² optimization", "",
        f"One Docker-matched replay of Propose–Probe–Compose on the original development tasks took "
        f"**{full['wall_seconds']:.2f} wall seconds** and **{full['worker_cpu_seconds']:.3f} estimator CPU seconds**. "
        f"The original-only development rollout took {base['wall_seconds']:.2f} wall seconds and "
        f"{base['worker_cpu_seconds']:.3f} estimator CPU seconds. "
        f"The additional work was **{extra['wall_seconds']:.2f} wall seconds**, "
        f"**{extra['worker_cpu_seconds']:.3f} estimator CPU seconds**, and "
        f"**{extra['container_attempts']} container starts**.",
        "",
        f"The optimizer used **{development['input_tokens']} input tokens and {development['output_tokens']} output tokens** "
        f"across {development['model_calls']} model calls. The three Harness² proposal and composition stages used "
        f"the deterministic adapter. Host Python used {development['host_python_cpu_seconds']:.3f} CPU seconds during "
        "the full optimization. Estimator CPU time sums container fit and prediction time. Wall time includes "
        "the Docker and adapter overhead.",
        "",
        f"Shared estimator generation was metered in a separate replay using {shared['model']}. "
        f"Ollama reported **{shared['input_tokens']} input tokens and {shared['output_tokens']} output tokens** "
        f"across {calls} model {call_label} and {shared['model_eval_seconds']:.3f} seconds of model evaluation. "
        f"Generation and synthetic checks took {shared['wall_seconds']:.2f} wall seconds in that replay. "
        + ("Its generated code matched the comparison artifact. " if shared["same_code_sha256"] else
           "The replay emitted a different valid estimator with the same prompt. ")
        + "The original comparison recorded shared setup wall time and omitted token counters. Both arms share this model cost.",
        "",
        "| Unseen task | Accuracy gain | Original wall s | Optimized wall s | Extra wall s | Extra estimator CPU s |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    total = {version: {"wall_seconds": 0.0, "worker_cpu_seconds": 0.0} for version in (original, optimized)}
    for task, arms in cost["evaluation"].items():
        old, new = arms[original], arms[optimized]
        wall_delta = new["wall_seconds"] - old["wall_seconds"]
        cpu_delta = new["worker_cpu_seconds"] - old["worker_cpu_seconds"]
        gain = summary["tasks"][task]["difference"] * 100
        lines.append(
            f"| {COMPARISON_TASKS[task]} | {gain:+.2f} pp | {old['wall_seconds']:.2f} | "
            f"{new['wall_seconds']:.2f} | {wall_delta:+.2f} | {cpu_delta:+.3f} |"
        )
        for version, aggregate in total.items():
            for metric in aggregate:
                aggregate[metric] += arms[version][metric]
    old, new = total[original], total[optimized]
    lines += [
        f"| **All three tasks** | **{summary['mean_difference'] * 100:+.2f} pp mean** | "
        f"{old['wall_seconds']:.2f} | {new['wall_seconds']:.2f} | "
        f"{new['wall_seconds'] - old['wall_seconds']:+.2f} | "
        f"{new['worker_cpu_seconds'] - old['worker_cpu_seconds']:+.3f} |",
        "",
        "Unseen-task costs come from the saved search and verification runs, with the identical shared setup "
        "removed from each arm. Both workflows used the shared saved estimator for candidate search and verification. "
        "The runtime differences are single-run measurements. [Cost measurements and trace](optimization-cost.json).",
    ]
    return lines


def audit_benchmark(output, replay=False):
    output = output.resolve()
    manifest = read_json(output / "manifest.json")
    checks = {f"snapshot/{name}": digest for name, digest in manifest["provenance"]["files"].items()}
    checks.update(manifest["artifacts"])
    for name, digest in checks.items():
        path = (output / name).resolve()
        if not path.is_relative_to(output) or not path.is_file() or sha256(path) != digest:
            raise ValueError(f"Comparison artifact failed verification: {name}")
    if replay:
        summary = read_json(output / "comparison.json")
        protocol = summary["protocol"]
        code = read_estimator(output, summary["code_generation"])
        for task, data in protocol["tasks"].items():
            runner = Runner(output / "snapshot", "docker", time.time() + 120, image=summary["worker_image"],
                            evaluation_order=summary["evaluation_order"], dataset=output / data["path"])
            for version in protocol["versions"]:
                evidence = read_json(output / "verification" / task / f"{version}.json")["evidence"]["test_runs"]
                for role in ("baseline", "candidate"):
                    recorded = evidence[role]
                    request = recorded["request"]
                    actual = runner.measure(Config(**request["config"]), task, "test", request["seeds"],
                                            code=code if "code_sha256" in request else None)
                    if not identical(recorded, actual):
                        raise ExperimentError(f"{task}, {version}: {role} test predictions changed.")
    return len(checks)
