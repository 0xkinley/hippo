"""Measure one-time Harness² overhead and account for saved workflow runs."""

import time
from tempfile import TemporaryDirectory
from pathlib import Path

from .comparison import audit_benchmark, write_report
from .evoscientist import DEFAULT_URL, local_connection
from .execution import ExperimentError, Runner, snapshot
from .research import generate_checked_estimator, read_estimator
from .storage import read_json, sha256, utc_now, write_json


def compute_cost(measurements):
    return {
        "measurements": len(measurements),
        "worker_cpu_seconds": sum(row["total_cpu_seconds"] for row in measurements),
        "container_attempts": sum(
            seed["container_attempts"] for row in measurements for seed in row["trials"]
        ),
    }


def saved_evaluation_cost(output, summary):
    selections = read_json(output / "validation-selection.json")
    evaluation = {}
    for task, data in selections.items():
        evaluation[task] = {}
        for version, arm in data.items():
            saved = read_json(output / "verification" / task / f"{version}.json")
            evidence = saved["evidence"]
            measurements = [
                read_json(output / row["artifact"]) for row in arm["trials"] if row["status"] == "completed"
            ]
            measurements += [evidence["validation_replay"], *evidence["test_runs"].values()]
            evaluation[task][version] = {
                "total_wall_seconds": saved["seconds_including_setup"],
                "wall_seconds": saved["seconds_including_setup"] - summary["shared_setup_seconds"],
                "failed_candidates": len(arm["trials"]) - 1 - arm["completed"],
                **compute_cost(measurements),
            }
    return evaluation


def profile_comparison(output, ollama_url=DEFAULT_URL):
    from .harness2_adapter import run_development

    output = output.resolve()
    audit_benchmark(output)
    summary = read_json(output / "comparison.json")
    protocol = summary["protocol"]
    original, optimized = protocol["original"], protocol["optimized"]
    original_policy, optimized_policy = (protocol["versions"][version] for version in (original, optimized))
    code = read_estimator(output, summary["code_generation"])

    def runner(source, seconds):
        return Runner(source, "docker", time.time() + seconds, image=summary["worker_image"],
                      evaluation_order=summary["evaluation_order"])

    with TemporaryDirectory(prefix="evolab-cost-") as folder:
        workspace = Path(folder)
        measured_runner = runner(output / "snapshot", 120)
        selected, development, trace = run_development(
            measured_runner, original_policy, workspace / "harness2", code=code,
        )
        if selected != optimized_policy:
            raise ExperimentError(f"The cost replay selected {selected}, expected {optimized_policy}.")
        print(f"Harness² optimization replayed in {trace['cost']['wall_seconds']:.2f} seconds.", flush=True)

        generation_workspace = workspace / "generation"
        snapshot(generation_workspace)
        connection = local_connection(summary["code_generation"]["model"], ollama_url)
        started = time.monotonic()
        meter_runner = runner(output / "snapshot", 120)
        generate_checked_estimator(
            generation_workspace, connection, "Compare frozen search policies on unseen image classification tasks.",
            meter_runner.deadline, meter_runner, lambda message: print(message, flush=True),
        )
        setup_wall = time.monotonic() - started
        generation = read_json(generation_workspace / "code-generation.json")
        generated_hash = sha256(generation_workspace / "generated/estimator.py")

    model_calls = [call for attempt in generation["attempts"] for call in attempt["response"]["model_usage"]]
    if not model_calls or any(not {"prompt_eval_count", "eval_count"} <= call.keys() for call in model_calls):
        raise ExperimentError("Ollama did not return the token counts for the code-generation replay.")
    baseline_cost = compute_cost([
        trial for record in development if record["policy"] == original_policy for trial in record["trials"]
    ])
    full_cost = compute_cost([trial for record in development for trial in record["trials"]])
    base_rollout = next(row for row in trace["cost"]["rollouts"] if row["id"] == "base")
    baseline_cost["wall_seconds"] = base_rollout["wall_seconds"]
    full_cost["wall_seconds"] = trace["cost"]["wall_seconds"]
    extra = {key: full_cost[key] - baseline_cost[key] for key in full_cost}
    summary["cost_profile"] = {
        "measured_at": utc_now(),
        "evaluation": saved_evaluation_cost(output, summary),
        "optimization": {
            "policy": selected, "revision": trace["revision"], "original_development": baseline_cost,
            "full": full_cost, "extra": extra, "host_python_cpu_seconds": trace["cost"]["host_python_cpu_seconds"],
            "model_calls": trace["cost"]["model_calls"], "input_tokens": trace["cost"]["input_tokens"],
            "output_tokens": trace["cost"]["output_tokens"],
        },
        "shared_generation": {
            "model": connection["model"], "wall_seconds": setup_wall,
            "model_calls": len(model_calls), "input_tokens": sum(call["prompt_eval_count"] for call in model_calls),
            "output_tokens": sum(call["eval_count"] for call in model_calls),
            "model_eval_seconds": sum(call.get("prompt_eval_duration", 0) + call.get("eval_duration", 0)
                                      for call in model_calls) / 1e9,
            "same_code_sha256": generated_hash == summary["code_generation"]["sha256"],
        },
    }
    write_json(output / "optimization-cost.json", {
        "cost_profile": summary["cost_profile"], "worker_image": summary["worker_image"],
        "estimator_sha256": summary["code_generation"]["sha256"], "development": development,
        "harness2_trace": trace, "metered_code_generation": generation, "metered_code_sha256": generated_hash,
    })
    write_json(output / "comparison.json", summary)
    results = {
        task: {version: read_json(output / "verification" / task / f"{version}.json")
               for version in (original, optimized)}
        for task in protocol["tasks"]
    }
    write_report(output, summary, results)
    manifest = read_json(output / "manifest.json")
    for name in ("comparison.json", "report.md", "optimization-cost.json"):
        manifest["artifacts"][name] = sha256(output / name)
    write_json(output / "manifest.json", manifest)
    audit_benchmark(output)
    return summary["cost_profile"]
