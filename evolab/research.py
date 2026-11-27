"""Project orchestration, reproducibility checks, and evidence-linked reporting."""

import hashlib
import importlib.util
import platform
import shutil
import time
from dataclasses import asdict
from pathlib import Path

import numpy as np

from . import ai_display, evoscientist, evolution
from .execution import (
    CONTAINER_LIMITS, PRIVATE_EVALUATION_ORDER, ExperimentError, Runner, identical, paired_interval,
    snapshot, worker_image_id,
)
from .protocol import BASELINE, SEEDS, SOURCES, Config, hypothesis, neighboring_configs
from .public_errors import validation_message
from .storage import file_lock, read_json, sha256, utc_now, write_bytes, write_json


def create_project(store, payload):
    title = payload.get("title", "Handwritten digit classification")
    objective = payload.get("objective", "Improve classifier accuracy on the held-out handwritten digits.")
    candidates = payload.get("candidates", 16)
    seconds = payload.get("seconds", 120)
    executor = payload.get("executor", "local")
    evolve = payload.get("evolve", True)
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 100:
        raise ValueError("Enter a project title between 1 and 100 characters.")
    if not isinstance(objective, str) or not 1 <= len(objective.strip()) <= 1000:
        raise ValueError("Enter an objective between 1 and 1,000 characters.")
    if type(candidates) is not int or not 1 <= candidates <= 20:
        raise ValueError("Set the experiment budget between 1 and 20 candidates.")
    if type(seconds) is not int or not 10 <= seconds <= 600:
        raise ValueError("Set the time limit between 10 and 600 seconds.")
    if executor not in ("local", "docker") or type(evolve) is not bool:
        raise ValueError("Invalid experiment executor or workflow setting.")
    if executor == "docker" and not shutil.which("docker"):
        raise ValueError("The Docker command is unavailable.")
    generate_code = payload.get("generate_code", False)
    if type(generate_code) is not bool or (generate_code and executor != "docker"):
        raise ValueError("Generated experiment code requires the Docker executor.")
    use_harness2 = payload.get("harness2", False)
    if type(use_harness2) is not bool or (use_harness2 and not evolve):
        raise ValueError("Harness² requires workflow evaluation.")
    if use_harness2 and importlib.util.find_spec("harness2") is None:
        raise ValueError("Install the pinned Harness² integration before choosing this backend.")
    proposals = validate_proposals(payload.get("proposals", []), candidates)
    connection = payload.get("evoscientist")
    if connection is not None:
        evoscientist.require_developer()
        if not isinstance(connection, dict) or set(connection) - {"model", "url"}:
            raise ValueError("EvoScientist requires a model name and a local Ollama URL.")
        if proposals:
            raise ValueError("Choose live EvoScientist hypotheses or imported proposals.")
        connection = evoscientist.local_connection(
            connection.get("model", evoscientist.DEFAULT_MODEL), connection.get("url", evoscientist.DEFAULT_URL),
        )
        if importlib.util.find_spec("EvoScientist") is None:
            raise ValueError("Install EvoScientist from requirements-evoscientist.txt to generate live hypotheses.")
    if generate_code and connection is None:
        raise ValueError("Enable EvoScientist to generate experiment code.")
    return store.create(title.strip(), objective.strip(), candidates, seconds, executor, evolve,
                        proposals, use_harness2, connection, generate_code)


def validate_proposals(proposals, candidates):
    if not isinstance(proposals, list) or len(proposals) > candidates:
        raise ValueError("The proposal list must fit the candidate budget.")
    allowed = {config: change for config, change in neighboring_configs(BASELINE)}
    checked = []
    for proposal in proposals:
        if not isinstance(proposal, dict) or set(proposal) - {"config", "rationale"}:
            raise ValueError("Each proposal needs a configuration and may include a rationale.")
        try:
            config = Config(**proposal["config"])
        except (TypeError, KeyError, ValueError) as error:
            raise ValueError("Proposal contains an invalid experiment configuration.") from error
        rationale = proposal.get("rationale", "")
        if config not in allowed or any(row["config"] == asdict(config) for row in checked):
            raise ValueError("Imported proposals must be unique, single changes to the baseline.")
        if not isinstance(rationale, str) or len(rationale) > 500:
            raise ValueError("Each rationale must be text of up to 500 characters.")
        checked.append({"config": asdict(config), "intervention": allowed[config], "rationale": rationale})
    return checked


def plan_hypotheses(store, project, state):
    if not state.get("evoscientist") or state.get("hypothesis_generation"):
        return
    state.update(status="running", stage="planning")
    event(store, state, "Requesting live hypotheses from EvoScientist.")
    artifact = project / "hypotheses.json"
    count = min(3, state["budget"]["candidates"])
    if artifact.exists():
        evidence = read_json(artifact)
    else:
        evidence = evoscientist.generate(state["evoscientist"], state["objective"], count,
                                        project / "snapshot", state["deadline"])
    checked = validate_proposals(evidence["proposals"], count)
    if len(checked) != count or any(not entry["rationale"].strip() for entry in checked):
        raise ValueError("EvoScientist did not supply the required testable hypotheses.")
    write_json(artifact, evidence)
    state["proposals"] = checked
    state["hypothesis_generation"] = {
        **{key: evidence[key] for key in ("source", "version", "provider", "model", "seconds", "attempts")},
        "count": count, "artifact": artifact.name,
    }
    event(store, state, f"EvoScientist generated {count} validated hypotheses · {evidence['model']}.")


def event(store, state, message, level="info", *, trial=None):
    record = {"at": utc_now(), "message": message, "level": level}
    if trial:
        record["trial"] = trial
    state["events"].append(record)
    store.save(state)


def read_estimator(project, generation):
    path = project / generation["source_file"]
    code = path.read_text()
    if hashlib.sha256(code.encode()).hexdigest() != generation["sha256"]:
        raise ExperimentError("Generated experiment source did not match its recorded hash.")
    return code


def prepare_estimator(store, project, state, runner):
    if not state.get("generate_code"):
        return None
    if generation := state.get("code_generation"):
        return read_estimator(project, generation)
    state["stage"] = "code-generation"
    event(store, state, "Requesting Python estimator code from EvoScientist.")
    generation = generate_checked_estimator(
        project, state["evoscientist"], state["objective"], state["deadline"], runner,
        lambda message: event(store, state, message, "error"),
    )
    state["code_generation"] = generation
    state["stage"] = "experiments"
    event(store, state, "Generated estimator saved. Candidate execution is restricted to isolated containers.")
    return read_estimator(project, generation)


def generate_checked_estimator(project, connection, objective, deadline, runner, log_failure):
    evidence_file = project / "code-generation.json"
    attempts = read_json(evidence_file)["attempts"] if evidence_file.exists() else []
    while (not attempts or attempts[-1]["failures"]) and len(attempts) < 3:
        repair = None
        if attempts:
            previous = attempts[-1]
            repair = {"response": previous["response"]["response"], "failures": previous["failures"]}
        evidence = evoscientist.generate_code(connection, objective, project / "snapshot", deadline, repair=repair)
        failures = runner.validate_estimator(evidence["code"])
        attempts.append({"response": evidence, "failures": failures})
        write_json(evidence_file, {"attempts": attempts})
        if failures:
            log_failure("Generated estimator failed its synthetic contract checks.")
    if attempts[-1]["failures"]:
        raise ExperimentError("Generated estimator failed its synthetic contract checks after three attempts.")
    evidence = attempts[-1]["response"]
    code = evidence["code"]
    source = "generated/estimator.py"
    write_bytes(project / source, code.encode())
    return {
        **{key: evidence[key] for key in ("source", "version", "provider", "model")},
        "seconds": sum(item["response"]["seconds"] for item in attempts),
        "attempts": len(attempts), "checks": "passed",
        "source_file": source, "sha256": sha256(project / source), "artifact": evidence_file.name,
    }


def experiment(store, state, runner, config, parent, intervention, rationale="", proposal_source=None, code=None):
    project = store.project_dir(state["id"])
    count = len(state["trials"])
    trial_id = "baseline" if count == 0 else f"exp-{count:02}"
    text, source = hypothesis(config, intervention)
    ancestor = next((row["id"] for row in state["trials"] if row["config"] == asdict(parent)), None)
    entry = {
        "id": trial_id, "name": config.label, "config": asdict(config),
        "parent": ancestor, "intervention": intervention, "hypothesis": text,
        "source": source, "rationale": rationale, "status": "running",
        "seeds": list(SEEDS), "metric": "accuracy", "split": "validation",
        "acceptance": "Higher mean validation accuracy than the baseline; one winner proceeds to verification.",
        "time_limit_seconds": min(25, max(0, state["deadline"] - time.time())),
    }
    if proposal_source:
        entry["proposal_source"] = proposal_source
        if proposal_source == "EvoScientist":
            entry["hypothesis"] = rationale
    if code is not None:
        entry["code_sha256"] = state["code_generation"]["sha256"]
    state["trials"].append(entry)
    if count:
        reason = f"{proposal_source} proposal" if proposal_source else (
            f"{state['provenance']['workflow_policy'].capitalize()} search from {ancestor.upper()}"
        )
        message = f"{trial_id.upper()} selected · {config.label} · {reason}. Running three seeds."
    else:
        message = f"Measuring the reference classifier · {config.label} · three seeds."
    event(store, state, message, trial=trial_id)
    artifact = f"trials/{trial_id}.json"
    try:
        measured = runner.measure(config, code=code)
    except ExperimentError as error:
        message = validation_message(error, "The experiment worker could not complete this trial.")
        entry.update(status="failed", error=message, artifact=artifact)
        write_json(project / artifact, entry)
        event(store, state, f"{trial_id.upper()} failed · {message}", "error", trial=trial_id)
        return
    entry.update(
        status="completed", accuracy=measured["accuracy"],
        seed_scores=[trial["accuracy"] for trial in measured["trials"]],
        seconds=measured["wall_seconds"], fit_cpu_seconds=measured["fit_cpu_seconds"],
        total_cpu_seconds=measured["total_cpu_seconds"], artifact=artifact,
    )
    write_json(project / artifact, {"proposal": entry, **measured})
    event(store, state, f"{trial_id.upper()} scored · {entry['accuracy']:.2%} mean validation accuracy", trial=trial_id)


def verify(project, runner, baseline, winner, code=None, task="digits", progress=None):
    old_validation = read_json(project / winner["artifact"])
    if progress:
        progress("Replaying the winning configuration to check its saved validation predictions.")
    replay = runner.measure(Config(**winner["config"]), task, code=code)
    validation_reproduced = identical(old_validation, replay)
    if not validation_reproduced:
        return {
            "status": "replay-failed", "winner": winner["id"], "validation_reproduced": False,
            "validation_replay": replay,
        }
    if progress:
        progress("Validation predictions matched exactly. Scoring the winner and baseline on held-out images.")
    reference = runner.measure(Config(**baseline["config"]), task, split="test")
    candidate = runner.measure(Config(**winner["config"]), task, split="test", code=code)
    if progress:
        progress(f"Held-out accuracy · winner {candidate['accuracy']:.2%}, baseline {reference['accuracy']:.2%}. Replaying the test predictions.")
    rerun = runner.measure(Config(**winner["config"]), task, split="test", code=code)
    test_reproduced = identical(candidate, rerun)
    interval = paired_interval(reference, candidate, runner.labels)
    passed = test_reproduced and interval[0] > 0
    return {
        "status": "verified" if passed else "inconclusive",
        "winner": winner["id"], "validation_reproduced": validation_reproduced,
        "test_reproduced": test_reproduced, "baseline": reference["accuracy"],
        "candidate": candidate["accuracy"], "gain": candidate["accuracy"] - reference["accuracy"],
        "interval": interval, "test_examples": len(candidate["trials"][0]["evaluation_rows"]),
        "test_runs": {"baseline": reference, "candidate": candidate, "replay": rerun},
        "validation_replay": replay,
    }


def summarize_verification(result):
    return {key: value for key, value in result.items() if key not in ("test_runs", "validation_replay")}


def summarize_workflow(result):
    return {key: value for key, value in result.items() if key not in ("development", "held_out")}


def run_project(store, project_id):
    project = store.project_dir(project_id)
    with file_lock(project / "run.lock"):
        state = store.load(project_id)
        if state["status"] == "completed":
            return state
        try:
            return _run(store, project, state)
        except KeyboardInterrupt:
            state["status"] = "interrupted"
            event(store, state, "Project interrupted. Completed experiments were saved.", "error")
            raise
        except Exception as error:
            state["status"] = "failed"
            event(store, state, validation_message(error, "The study stopped before it could finish."), "error")
            if state.get("provenance"):
                report(project, state)
            return state


def _run(store, project, state):
    if "provenance" not in state:
        registry = store.registry()
        active = registry["active"]
        image = worker_image_id() if state.get("generate_code") else None
        state["provenance"] = {
            "files": snapshot(project), "python": platform.python_version(), "numpy": np.__version__,
            "platform": platform.platform(), "workflow_version": active,
            "workflow_policy": registry["versions"][active]["policy"],
            "optimizer_sha256": sha256(Path(evolution.__file__)),
        }
        if image:
            state["provenance"].update(
                worker_image=image, container_limits=CONTAINER_LIMITS, evaluation_order=PRIVATE_EVALUATION_ORDER,
            )
        (project / "snapshot").chmod(0o755)
        for name in state["provenance"]["files"]:
            (project / "snapshot" / name).chmod(0o644)
        state["deadline"] = time.time() + state["budget"]["seconds"]
        state["research_protocol"] = {
            "dataset": "UCI handwritten digits", "metric": "accuracy", "seeds": list(SEEDS),
            "selection_split": "validation", "verification_split": "test",
            "evidence": SOURCES, "baseline": asdict(BASELINE),
            "acceptance": "Exact prediction replay and a positive lower bound on the 95% paired bootstrap interval.",
        }
        event(store, state, "Research protocol and source snapshot saved.")
    for name, expected in state["provenance"]["files"].items():
        if sha256(project / "snapshot" / name) != expected:
            raise ValueError("Research snapshot integrity check failed.")
    plan_hypotheses(store, project, state)
    runner = Runner(project / "snapshot", state["executor"], state["deadline"],
                    image=state["provenance"].get("worker_image"),
                    evaluation_order=state["provenance"].get("evaluation_order"))
    state.update(status="running", stage="experiments")
    for row in state["trials"]:
        if row["status"] == "running":
            artifact = project / "trials" / f"{row['id']}.json"
            if artifact.exists():
                recovered = read_json(artifact)
                row.update(recovered.get("proposal", recovered))
            else:
                row.update(status="failed", error="Execution interrupted before results were saved.",
                           artifact=f"trials/{row['id']}.json")
                write_json(project / row["artifact"], row)
    store.save(state)
    if not state["trials"]:
        experiment(store, state, runner, BASELINE, BASELINE, "baseline")
    baseline = state["trials"][0]
    if baseline["status"] != "completed":
        raise ExperimentError("The baseline failed. The trial record contains the execution error.")
    code = prepare_estimator(store, project, state, runner)
    policy = state["provenance"]["workflow_policy"]
    while len(state["trials"]) <= state["budget"]["candidates"] and time.time() < state["deadline"]:
        seen = {Config(**row["config"]) for row in state["trials"]}
        proposal = next((row for row in state["proposals"] if Config(**row["config"]) not in seen), None)
        if proposal:
            experiment(store, state, runner, Config(**proposal["config"]), BASELINE,
                       proposal["intervention"], proposal["rationale"],
                       proposal_source="EvoScientist" if state.get("hypothesis_generation") else "Imported",
                       code=code)
            continue
        next_trial = evolution.next_config(policy, state["trials"])
        if next_trial is None:
            break
        experiment(store, state, runner, *next_trial, code=code)
    for row in state["trials"][1:]:
        if row["status"] == "completed":
            row["delta"] = row["accuracy"] - baseline["accuracy"]
    if state["verification"] is None:
        state["stage"] = "verification"
        winner = max(
            (row for row in state["trials"] if row["status"] == "completed"),
            key=lambda row: row["accuracy"],
        )
        event(store, state, f"Validation winner locked · {winner['id'].upper()} · {winner['accuracy']:.2%}", trial=winner["id"])
        evidence = project / "verification.json"
        if evidence.exists():
            result = read_json(evidence)
        elif winner["id"] == "baseline":
            result = {"status": "no-improvement", "winner": "baseline"}
        else:
            try:
                result = verify(
                    project, runner, baseline, winner, code=code,
                    progress=lambda message: event(store, state, message, trial=winner["id"]),
                )
            except ExperimentError as error:
                result = {"status": "incomplete", "winner": winner["id"],
                          "reason": validation_message(error, "Verification could not finish.")}
        write_json(evidence, result)
        state["verification"] = summarize_verification(result)
        event(store, state, f"Verification · {result['status'].replace('-', ' ')}")
    if state["evolve"] and state["workflow"] is None:
        state["stage"] = "workflow"
        event(store, state, "Checking the workflow registry for a held-out assessment.")
        suite = workflow_suite_id(state["provenance"])
        try:
            result = evolution.assess(store, state["id"], runner, suite,
                                      state["provenance"]["workflow_version"], policy,
                                      project / "harness2" if state.get("harness2") else None)
        except ExperimentError as error:
            result = {"status": "incomplete", "reason": validation_message(error, "Workflow assessment could not finish.")}
        write_json(project / "workflow.json", result)
        state["workflow"] = summarize_workflow(result)
        if result["status"] == "already-assessed":
            event(store, state, f"The held-out suite already has a saved assessment. Active workflow · {result['active']}.")
        else:
            event(store, state, f"Workflow · {result['status'].replace('-', ' ')}")
    state.update(status="completed", stage="report", finished=utc_now())
    report(project, state)
    event(store, state, "Research report and reproducibility manifest saved.")
    return state


def workflow_suite_id(provenance):
    dataset = provenance["files"]["evolab/data/digits.csv.gz"]
    return hashlib.sha256(f"evolab-digits-workflow-v1:{dataset}".encode()).hexdigest()


def report(project, state):
    verification, workflow = state["verification"] or {}, state["workflow"] or {}
    models = ai_display.identities(state)
    title = " ".join(state["title"].splitlines())
    lines = [
        f"# {title}", "", state["objective"], "",
        "## Research protocol", "",
        f"Project `{state['id']}` · {state['status']} · {state['created']}",
        "",
        f"Budget of {state['budget']['candidates']} candidate experiments and {state['budget']['seconds']} wall-clock seconds. "
        f"Executor {state['executor']}. Accuracy was averaged across seeds {', '.join(map(str, SEEDS))}. "
        "All candidates used the same training and validation rows for each seed. Selection used only validation accuracy.",
        "", "## Verification", "",
        f"Outcome **{verification.get('status', 'pending').replace('-', ' ')}**. "
        "See [verification evidence](verification.json) for recorded predictions and split rows."
        if verification else "Verification is pending.",
    ]
    if "gain" in verification:
        low, high = verification["interval"]
        lines += [
            "",
            f"**{verification['candidate']:.2%}** candidate accuracy versus **{verification['baseline']:.2%}** baseline "
            f"on {verification['test_examples']} test images. The paired difference was **{verification['gain'] * 100:+.2f} pp** "
            f"with a 95% paired bootstrap interval of **{low * 100:+.2f} to {high * 100:+.2f} pp**. "
            "The bootstrap samples test images and averages comparisons across seeds within each image.",
            "", f"Validation replay matched: {verification['validation_reproduced']}. "
            f"Test replay matched: {verification['test_reproduced']}.",
        ]
    if "reason" in verification:
        lines += ["", ai_display.text(verification["reason"], identities=models)]
    lines += [
        "", "## Experiment ledger", "",
        "| Experiment | Configuration | Validation accuracy | Δ baseline | Fit CPU s | Outcome |",
        "| --- | --- | ---: | ---: | ---: | --- |",
    ]
    for row in state["trials"]:
        accuracy = f"{row['accuracy']:.2%}" if "accuracy" in row else "—"
        delta = f"{row['delta'] * 100:+.2f} pp" if "delta" in row else "—"
        cpu = f"{row['fit_cpu_seconds']:.4f}" if "fit_cpu_seconds" in row else "—"
        outcome = row["status"]
        if row.get("delta", 0) < 0:
            outcome = "Below baseline"
        link = f"[{row['id']}]({row['artifact']})" if "artifact" in row else row["id"]
        lines.append(f"| {link} | {row['name']} | {accuracy} | {delta} | {cpu} | {outcome} |")
    failures = [row for row in state["trials"] if "error" in row]
    if failures:
        lines += ["", "### Execution failures", ""]
        lines.extend(f"- {row['id']} · {ai_display.text(row['error'], identities=models)}" for row in failures)
    lines += ["", "## Workflow evaluation", ""]
    if workflow:
        lines.append(f"Outcome **{workflow['status'].replace('-', ' ')}**. [Workflow evidence](workflow.json).")
        if "mean_gain" in workflow:
            lines += [
                "", f"Mean held-out gain **{workflow['mean_gain'] * 100:+.2f} pp** across the preregistered "
                "workflow tasks. Both policies received four candidate experiments per task.",
                "", "| Held-out task | Accuracy difference |", "| --- | ---: |",
            ]
            lines.extend(f"| {task} | {delta * 100:+.2f} pp |" for task, delta in workflow["deltas"].items())
    else:
        lines.append("Workflow evaluation was skipped or has yet to finish.")
    if generation := state.get("hypothesis_generation"):
        lines += [
            "", "## Live hypotheses", "",
            ai_display.DRAFT, "",
            f"The planner generated {generation['count']} baseline interventions in {generation['seconds']:.1f} seconds. "
            "The planner received the protocol and objective. It never received image rows or scores. "
            "[Prompt and response](hypotheses.json).",
            "",
        ]
        for row in state["trials"]:
            if row.get("proposal_source") == "EvoScientist":
                trial = f"[{row['id']}]({row['artifact']})" if "artifact" in row else row["id"]
                accuracy = f"{row['accuracy']:.2%} validation accuracy" if "accuracy" in row else row["status"]
                hypothesis_text = ai_display.text(row["hypothesis"], identities=models)
                lines.append(f"- {trial} · {row['name']} · {accuracy}. {hypothesis_text}")
    if generation := state.get("code_generation"):
        limits = state["provenance"]["container_limits"]
        lines += [
            "", "## Generated experiment code", "",
            ai_display.DRAFT, "",
            "The planner selected the numerical kernel implementations "
            f"in {generation['seconds']:.1f} seconds. hippo emitted the Python [estimator]({generation['source_file']}). "
            "The generated code passed synthetic checks for centroid, kNN, and ridge before real candidates ran. "
            "Candidate configurations reused this generated implementation. The baseline used the project’s "
            "reference implementation. [Code generation evidence](code-generation.json).",
            "",
            f"Each seed ran in a fresh container limited to {limits['cpu_cores']} CPU cores, "
            f"{limits['memory_mib']} MiB of memory, and {limits['pids']} processes. "
            "Workers ran as an unprivileged user with a read-only filesystem, disabled networking, and no host mounts. "
            "hippo prepared the data and scored predictions outside the containers. Evaluation labels stayed on the host.",
        ]
    lines += ["", "## Sources", ""]
    lines.extend(f"- {source['note']} [{source['title']}]({source['url']})." for source in SOURCES.values())
    lines += [
        "", "## Reproducibility", "",
        "See the [SHA-256 manifest](manifest.json), [source snapshot](snapshot/evolab/worker.py) "
        "and per-run prediction files. The research, development, and workflow holdout cohorts use disjoint "
        "source images. Workflow tasks reuse some images within the holdout cohort under different transformations. "
        "This study measures performance on one handwritten-digit dataset.",
    ]
    write_bytes(project / "report.md", ("\n".join(lines) + "\n").encode())
    artifact_paths = [project / "report.md", *sorted((project / "trials").glob("*.json"))]
    artifact_paths.extend(
        project / filename for filename in ("verification.json", "workflow.json", "hypotheses.json",
                                            "code-generation.json", "generated/estimator.py")
        if (project / filename).exists()
    )
    write_json(project / "manifest.json", {
        "project": state["id"], "provenance": state["provenance"],
        "artifacts": {str(path.relative_to(project)): sha256(path) for path in artifact_paths},
        "protocol": state["research_protocol"],
    })
