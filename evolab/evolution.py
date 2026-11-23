"""Workflow proposals, controlled probes, and a one-use promotion gate."""

from dataclasses import asdict

from .execution import identical
from .protocol import BASELINE, DEV_TASKS, HOLDOUT_TASKS, SEEDS, Config, neighboring_configs
from .storage import file_lock, utc_now

FEATURE_ORDER = ("centered", "contrast", "smoothed", "edges", "pixel_edges")
POLICIES = {
    "ordered": "Screen feature interventions before classifier changes.",
    "diverse": "Probe both alternative classifiers before screening features.",
    "adaptive": "Probe both alternative classifiers, then refine the strongest branch.",
}


def next_config(policy, attempts):
    seen = {Config(**row["config"]) for row in attempts}
    screens = [(Config(feature=feature), BASELINE, "feature") for feature in FEATURE_ORDER]
    classifiers = [(Config(classifier=model), BASELINE, "classifier") for model in ("knn", "ridge")]
    if policy == "ordered":
        initial = screens + classifiers
    elif policy == "diverse":
        initial = classifiers + screens
    else:
        initial = classifiers + screens[:1]
    for config, parent, intervention in initial:
        if config not in seen:
            return config, parent, intervention
    ranked = sorted(
        (row for row in attempts if row.get("accuracy") is not None),
        key=lambda row: row["accuracy"], reverse=True,
    )
    for row in ranked:
        parent = Config(**row["config"])
        neighbors = list(neighboring_configs(parent))
        if policy == "adaptive":
            neighbors.sort(key=lambda pair: pair[1] == "feature")
        for config, intervention in neighbors:
            if config not in seen:
                return config, parent, intervention
    for config, parent, intervention in screens + classifiers:
        if config not in seen:
            return config, parent, intervention
    return None


def probe(runner, task, policy, baseline, code=None):
    trials = [{**baseline, "config": asdict(BASELINE)}]
    for _ in range(4):
        config, parent, intervention = next_config(policy, trials)
        validation = runner.measure(config, task, seeds=SEEDS[:2], code=code)
        trials.append({
            "config": asdict(config), "parent": asdict(parent), "intervention": intervention,
            **validation,
        })
    winner = max(trials, key=lambda trial: trial["accuracy"])
    return trials, Config(**winner["config"])


def compare(runner, tasks, original, candidates, held_out=False, *, code=None):
    comparisons = []
    for task in tasks:
        baseline = runner.measure(BASELINE, task, seeds=SEEDS[:2])
        for policy in (original, *candidates):
            trials, winner = probe(runner, task, policy, baseline, code=code)
            result = {
                "task": task, "policy": policy, "trials": trials, "winner": asdict(winner),
                "accuracy": max(trial["accuracy"] for trial in trials),
            }
            if held_out:
                winner_code = code if winner != BASELINE else None
                test = runner.measure(winner, task, "test", code=winner_code)
                replay = runner.measure(winner, task, "test", code=winner_code)
                result.update(accuracy=test["accuracy"], test=test, reproduced=identical(test, replay))
            comparisons.append(result)
    return comparisons


def improvements(comparisons, original, challenger):
    active = {row["task"]: row["accuracy"] for row in comparisons if row["policy"] == original}
    return {
        row["task"]: row["accuracy"] - active[row["task"]]
        for row in comparisons if row["policy"] == challenger
    }


def assess(store, project_id, runner, suite, original_version, original, harness2_workspace=None):
    # A registry is allowed one holdout decision for this dataset and implementation.
    # Holding the lock across assessment prevents concurrent tests of different proposals.
    with file_lock(store.root / "workflows.lock", blocking=True):
        registry = store.registry()
        if suite in registry["assessments"]:
            record = registry["assessments"][suite]
            if record["project"] == project_id:
                return record["result"]
            return {"status": "already-assessed", "project": record["project"], "active": registry["active"]}
        if registry["active"] != original_version:
            return {"status": "active-changed", "active": registry["active"]}
        trace = None
        if harness2_workspace is not None:
            from .harness2_adapter import run_development
            candidate, development, trace = run_development(runner, original, harness2_workspace)
        else:
            alternatives = tuple(policy for policy in POLICIES if policy != original)
            development = compare(runner, DEV_TASKS, original, alternatives)
            candidate = max(
                alternatives, key=lambda policy: sum(improvements(development, original, policy).values()),
            )
        dev_deltas = improvements(development, original, candidate)
        result = {
            "status": "rejected", "original": original_version, "original_policy": original,
            "candidate": candidate, "development": development, "development_deltas": dev_deltas,
            "gate": {"minimum_mean_gain": 0.01, "maximum_task_regression": 0.01, "require_replay": True},
        }
        if trace is not None:
            result["harness2"] = trace
        if sum(dev_deltas.values()) <= 0:
            result["reason"] = "No challenger improved mean development accuracy."
            return result
        held_out = compare(runner, HOLDOUT_TASKS, original, (candidate,), held_out=True)
        deltas = improvements(held_out, original, candidate)
        mean = sum(deltas.values()) / len(deltas)
        reproducible = all(row["reproduced"] for row in held_out)
        result.update(held_out=held_out, deltas=deltas, mean_gain=mean, reproduced=reproducible)
        if mean >= 0.01 and min(deltas.values()) >= -0.01 and reproducible:
            version = f"{candidate}-{suite[:8]}"
            registry["versions"][version] = {"policy": candidate, "project": project_id}
            registry["history"].append({
                "at": utc_now(), "from": original_version, "to": version,
                "reason": "passed the held-out workflow gate",
            })
            registry["active"] = version
            result.update(status="promoted", version=version)
        else:
            result["reason"] = "Held-out accuracy or replay fell below the promotion criteria."
        registry["assessments"][suite] = {"project": project_id, "result": result}
        store.save_registry(registry)
        return result
