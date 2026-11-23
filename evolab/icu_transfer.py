"""Compare experiment selection with and without verified ICU study memory."""

import time
from pathlib import Path

import numpy as np

from . import icu, icu_challenge as challenge
from .execution import CONTAINER_LIMITS, ExperimentError, worker_image_id
from .research import event
from .storage import file_lock, read_json, sha256, utc_now, write_bytes, write_json

ARCHIVES = ("training_setA.zip", "training_setB.zip")
ARMS = {"without": "Without memory", "with": "With memory"}
CANDIDATES = {
    "trends": "Vital-sign trends",
    "with_labs": "Trends plus measured lab values",
    "documentation": "Recording frequency alone",
    "summary_with_labs": "Vital-sign averages plus measured lab values",
    "with_documentation": "Trends plus recording frequency",
    "summary_with_documentation": "Vital-sign averages plus recording frequency",
}


def load_memory(store, source_id):
    source = store.load(source_id)
    if source.get("kind") != "icu" or source["status"] != "completed" or not source["verification"]["replayed"]:
        raise ValueError("Choose a completed ICU pilot with matching replay to supply memory.")
    directory = store.project_dir(source_id)
    manifest = read_json(directory / "manifest.json")
    validation = {}
    for row in source["trials"]:
        if row["status"] == "completed" and row["ridge"] == 1.0:
            path = directory / row["artifact"]
            if sha256(path) != manifest["artifacts"][row["artifact"]]:
                raise ValueError("A prior ICU validation artifact failed its checksum.")
            measured = read_json(path)
            validation[measured["columns"]] = {
                "id": measured["id"], "name": measured["name"], "score": measured["average_precision"],
            }
    base = validation["summary"]["score"]
    trends = validation["trends"]["score"]
    evidence = {}
    for key, reference in (("trends", base), ("documentation", base), ("with_documentation", trends), ("with_labs", trends)):
        record = validation[key]
        evidence[key] = {**record, "reference_score": reference, "gain": record["score"] - reference}
    return {
        "project": source_id, "title": source["title"], "manifest_sha256": sha256(directory / "manifest.json"),
        "evidence": evidence,
    }


def create(store, source_id):
    memory = load_memory(store, source_id)
    state = store.create(
        "ICU memory comparison", "Can ventilation-study experience improve experiment selection on ICU sepsis records?",
        icu.CANDIDATES, icu.SECONDS, "docker", False, [], False, generate_code=True,
    )
    state.update(kind="icu-memory", comparison={"memory": memory, "source": challenge.SOURCE})
    store.save(state)
    return state


def run(store, inputs, project_id):
    state = store.load(project_id)
    project = store.project_dir(project_id)
    with file_lock(project / "run.lock"):
        state.update(status="running")
        try:
            run_comparison(store, project, state, inputs)
        except Exception as error:
            state.update(status="failed", finished=utc_now())
            event(store, state, f"Comparison stopped. {error}", "error")
            raise
    return state


def order_trials(memory):
    priors = memory["evidence"] if memory else {}
    return sorted(CANDIDATES, key=lambda feature: -priors.get(feature, {}).get("gain", 0))


def search(store, project, state, pilot, arm, order, baseline, memory):
    rows = [baseline]
    for i, feature in enumerate(order[:icu.CANDIDATES - 1], 1):
        evidence = memory["evidence"].get(feature) if memory else None
        if evidence:
            reason = f"The prior ICU comparison measured a validation AP change of {evidence['gain']:+.3f}."
        else:
            reason = "This is the next untested feature set in the predefined order."
        rows.append(icu.trial(store, project, state, pilot, f"{arm}-{i:02}", CANDIDATES[feature], feature, 1.0,
                              f"{ARMS[arm]}. {reason}", "baseline", arm))
    best = max(rows, key=lambda row: row["average_precision"])
    rows.append(icu.trial(store, project, state, pilot, arm + "-05", "Stronger regularization", best["columns"], 10.0,
                          f"{ARMS[arm]}. Tune the weights on its strongest validation feature set.", best["id"], arm))
    return max(rows, key=lambda row: row["average_precision"])


def read_test(inputs, development, splits):
    test, test_features = challenge.read_cohort(inputs / ARCHIVES[1], "B")
    if {row["site"] for row in development} & {row["site"] for row in test}:
        raise ValueError("The development and test archives contain overlapping patient identifiers.")
    check_partition(test, "hospital-system B test")
    return test, test_features, {**splits, "test": np.arange(len(development), len(development) + len(test))}


def check_partition(patients, name):
    count = sum(row["label"] for row in patients)
    if count < 5 or len(patients) == count:
        raise ValueError(f"The {name} partition has too few outcomes or controls.")


def test_run(pilot, row):
    refit = np.concatenate([pilot.splits["train"], pilot.splits["validation"]])
    first, result = pilot.run(row["columns"], row["ridge"], refit, "test")
    second, replay = pilot.run(row["columns"], row["ridge"], refit, "test")
    return first, {
        **result, "replayed": bool(np.array_equal(first, second)),
        "replay_seconds": replay["seconds"], "replay_cpu_seconds": replay["cpu_seconds"],
    }


def run_comparison(store, project, state, inputs):
    study = state["comparison"]
    icu.stage(state, store, "planning", "Freezing the ICU memory comparison and its shared rules.")
    image = worker_image_id()
    study["inputs"] = {name: sha256(inputs / name) for name in ARCHIVES}
    memory = study["memory"]
    orders = {"without": order_trials(None), "with": order_trials(memory)}
    study["orders"] = orders
    write_json(project / "icu-protocol.json", {
        "source": challenge.SOURCE, "input_checksums": study["inputs"], "memory": memory,
        "budget_per_arm": state["budget"], "immutable_image": image, "container_limits": CONTAINER_LIMITS,
        "candidate_pool": CANDIDATES, "orders": orders, "feature_sets": challenge.FEATURES,
        "landmark_hours": challenge.LANDMARK, "horizon_hours": challenge.HORIZON,
        "outcome": "First positive released SepsisLabel in the following 48 rows, during the ICU record.",
        "selection": "Four feature sets then one tuning trial. Select by validation AP only; ties keep earlier.",
        "verification": "Lock both winners before opening B. Same Docker refit, two runs per result, independent score and paired patient-bootstrap interval.",
    })
    write_bytes(project / "generated/estimator.py", icu.ESTIMATOR.encode())
    snapshots = {}
    for name in ("icu_transfer.py", "icu_challenge.py", "icu.py", "execution.py", "container_worker.py"):
        dest = f"evolab/{name}"
        target = project / "snapshot" / dest
        write_bytes(target, Path(__file__).with_name(name).read_bytes())
        snapshots[dest] = sha256(target)
    state["provenance"] = {"files": snapshots, "worker_image": image, "container_limits": CONTAINER_LIMITS}
    eligible, features = challenge.read_cohort(inputs / ARCHIVES[0], "A")
    splits = challenge.development_split(eligible)
    study["splits"] = {}
    for name, indexes in splits.items():
        partition = [eligible[i] for i in indexes]
        check_partition(partition, name)
        study["splits"][name] = {"stays": len(partition), "events": sum(row["label"] for row in partition)}
    icu.stage(state, store, "experiments", "Development cohort A is ready. Test cohort B stays closed until both winners are selected.")

    pilot = icu.Pilot(eligible, features, splits, image, time.monotonic() + icu.SECONDS, icu.ESTIMATOR, challenge.FEATURES)
    base = icu.trial(store, project, state, pilot, "baseline", "Vital-sign baseline", "summary", 1.0,
                     "Both arms use the same pipeline and reference features.")
    search_seconds = {}
    winners = {}
    for arm, order in orders.items():
        start = time.monotonic()
        pilot.deadline = start + icu.SECONDS - base["seconds"]
        event(store, state, f"{ARMS[arm]} starts with {CANDIDATES[order[0]].lower()}.")
        winners[arm] = search(store, project, state, pilot, arm, order, base, memory if arm == "with" else None)
        search_seconds[arm] = time.monotonic() - start + base["seconds"]
        event(store, state, f"{ARMS[arm]} selected {winners[arm]['name'].lower()} by validation alone.")
    study["winners"] = {arm: row["id"] for arm, row in winners.items()}
    write_json(project / "workflow.json", {
        "orders": orders, "memory": memory, "winners": study["winners"],
        "comparison": "Both validation winners were frozen before cohort B was opened.",
    })
    icu.stage(state, store, "verification", "Both winners are locked. Opening hospital-system B for independent scoring and replay.")
    test, test_features, splits = read_test(inputs, eligible, splits)
    study["splits"]["test"] = {"stays": len(test), "events": sum(row["label"] for row in test)}
    pilot = icu.Pilot(eligible + test, features + test_features, splits, image,
                      time.monotonic() + icu.SECONDS, icu.ESTIMATOR, challenge.FEATURES)
    base_start = time.monotonic()
    baseline_scores, baseline_result = test_run(pilot, base)
    baseline_test_time = time.monotonic() - base_start
    arms = {}
    predictions = {"baseline": baseline_scores.tolist()}
    labels = pilot.labels[splits["test"]]
    units = np.asarray([row["site"] for row in test])
    for arm, row in winners.items():
        start = time.monotonic()
        pilot.deadline = start + icu.SECONDS - search_seconds[arm] - baseline_test_time
        arm_scores, result = test_run(pilot, row)
        predictions[arm] = arm_scores.tolist()
        arms[arm] = {
            **result, "best_validation": row["average_precision"], "winner": row["id"], "name": row["name"],
            "gain_vs_baseline": result["average_precision"] - baseline_result["average_precision"],
            "wall_seconds": search_seconds[arm] + baseline_test_time + time.monotonic() - start,
            "candidates": sum(trial.get("arm") == arm for trial in state["trials"]),
            "tokens": 0,
        }
        event(store, state, f"{ARMS[arm]} scored {result['average_precision']:.4f} AP. " +
              ("Test replay matched." if result["replayed"] else "Test replay differed."))
    interval = icu.site_interval(labels, np.asarray(predictions["without"]), np.asarray(predictions["with"]), units)
    replayed = baseline_result["replayed"] and all(result["replayed"] for result in arms.values())
    gain = arms["with"]["average_precision"] - arms["without"]["average_precision"]
    outcome = "replay-failed" if not replayed else "inconclusive"
    if replayed and interval:
        if gain > 0 and interval[0] > 0:
            outcome = "improved"
        elif gain < 0 and interval[1] < 0:
            outcome = "worse"
    state["verification"] = {
        "status": outcome, "baseline": baseline_result, "arms": arms, "gain": gain,
        "interval": interval, "replayed": replayed, "test_examples": len(test), "test_events": int(labels.sum()),
    }
    write_json(project / "verification.json", {**state["verification"], "test_scores_millionths": predictions})
    event(store, state, f"Paired difference with memory {gain * 100:+.2f} AP points. Result {outcome}.")
    write_report(project, state)
    state.update(stage="report", status="completed", finished=utc_now())
    event(store, state, "Saved the comparison, prior evidence, Docker scores, and exact replay records.")


def write_report(project, state):
    study, result = state["comparison"], state["verification"]
    lines = [
        "# ICU memory comparison", "",
        f"Source [PhysioNet 2019 ICU challenge]({challenge.SOURCE}) by Reyna et al., CC BY 4.0.",
        "Two fixed, identifier-hashed samples of at most 2,500 source patients. First six hours predict the first released positive sepsis label during the following 48 hours of the ICU record.",
        "The publisher shifts the label six hours before its onset definition. This is a retrospective comparison of experiment selection.", "",
        f"Prior study `{study['memory']['project']}` supplied only validation comparisons. Its original clinical endpoint and test scores were excluded from ranking.",
        "Both arms used the same six-feature-set menu, initial baseline, five candidate slots, 120 active seconds, holdout rules and pinned Docker worker.",
        "The control starts in the predefined order; the memory arm changes that order by prior AP differences. Both use the fifth trial to tune their own validation leader. No model tokens were used.", "",
        "| Arm | Selected configuration | Validation AP | Hospital B test AP | Test Brier score | Active seconds | Exact replay |",
        "| --- | --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for arm, item in result["arms"].items():
        lines.append(
            f"| {ARMS[arm]} | {item['name']} | {item['best_validation']:.4f} | {item['average_precision']:.4f} | "
            f"{item['brier']:.4f} | {item['wall_seconds']:.2f} | {item['replayed']} |"
        )
    lines.extend([
        "", f"Shared baseline test AP {result['baseline']['average_precision']:.4f}.",
        f"Paired difference {result['gain'] * 100:+.2f} AP points. 95% paired patient-bootstrap interval in AP units {result['interval']}.",
        f"Held-out hospital-system B contained {result['test_examples']} eligible stays and {result['test_events']} events.",
        "With one held-out hospital system, this interval describes patient variability within that system.", "",
        "## Decision log", "", *(f"- {item['message']}" for item in state["events"]),
    ])
    write_bytes(project / "report.md", ("\n".join(lines) + "\n").encode())
    paths = ["report.md", "icu-protocol.json", "workflow.json", "verification.json", "generated/estimator.py"]
    paths.extend(row["artifact"] for row in state["trials"])
    write_json(project / "manifest.json", {
        "provenance": state["provenance"], "artifacts": {name: sha256(project / name) for name in paths},
    })


def replay(project, state, inputs):
    if {name: sha256(inputs / name) for name in ARCHIVES} != state["comparison"]["inputs"]:
        raise ValueError("The attached ICU archives differ from the scored inputs.")
    eligible, features = challenge.read_cohort(inputs / ARCHIVES[0], "A")
    test, test_features, splits = read_test(inputs, eligible, challenge.development_split(eligible))
    saved = read_json(project / "verification.json")["test_scores_millionths"]
    code = (project / "generated/estimator.py").read_text()
    pilot = icu.Pilot(eligible + test, features + test_features, splits, state["provenance"]["worker_image"],
                      time.monotonic() + icu.SECONDS, code, challenge.FEATURES)
    refit = np.concatenate([splits["train"], splits["validation"]])
    by_id = {row["id"]: row for row in state["trials"]}
    for arm, identifier in {"baseline": "baseline", **state["comparison"]["winners"]}.items():
        row = by_id[identifier]
        scores, _ = pilot.run(row["columns"], row["ridge"], refit, "test")
        if scores.tolist() != saved[arm]:
            raise ExperimentError(f"Test risk scores changed for {arm}.")
