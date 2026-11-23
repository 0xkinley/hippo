"""Run and verify EvoLab's exploratory ICU study."""

import time
from pathlib import Path

import numpy as np

from . import icu_cohort
from .execution import CONTAINER_LIMITS, ExperimentError, execute_container, local_docker, worker_image_id
from .research import event
from .storage import file_lock, read_json, sha256, utc_now, write_bytes, write_json

CANDIDATES = 5
SECONDS = 120
MIN_PRIMARY_EVENTS = 30
SCORE_SCALE = 1_000_000
ESTIMATOR = """def fit(training, labels, classifier, neighbors, ridge):
    training[training == -999] = np.nan
    filled = np.zeros(training.shape[1])
    for i, column in enumerate(training.T):
        available = column[np.isfinite(column)]
        if len(available):
            filled[i] = np.median(available)
    training = np.where(np.isfinite(training), training, filled)
    center = training.mean(axis=0)
    scale = training.std(axis=0)
    scale[scale < 1e-9] = 1
    x = np.column_stack((np.ones(len(training)), (training - center) / scale))
    penalty = np.diag([0, *([ridge] * training.shape[1])])
    beta = np.zeros(x.shape[1])
    beta[0] = np.log(labels.mean() / (1 - labels.mean()))
    for _ in range(32):
        p = sigmoid(x @ beta)
        weights = p * (1 - p)
        change = np.linalg.solve(x.T @ (x * weights[:, None]) + penalty,
                                 x.T @ (p - labels) + penalty @ beta)
        beta -= change
        if np.linalg.norm(change) < 1e-8:
            break

    def predict(evaluation):
        evaluation = np.where(evaluation == -999, filled, evaluation)
        x = np.column_stack((np.ones(len(evaluation)), (evaluation - center) / scale))
        return np.rint(1_000_000 * sigmoid(x @ beta)).astype(np.int32)
    return predict


def sigmoid(logits):
    return 1 / (1 + np.exp(-np.clip(logits, -30, 30)))
"""


def average_precision(labels, scores):
    order = np.argsort(-scores, kind="stable")
    sorted_scores, ordered_labels = scores[order], labels[order]
    ends = np.flatnonzero(np.r_[sorted_scores[1:] != sorted_scores[:-1], True])
    positives = np.cumsum(ordered_labels)[ends]
    return float(np.dot(np.diff(np.r_[0, positives]) / positives[-1], positives / (ends + 1)))


def metrics(labels, scores):
    return {
        "average_precision": average_precision(labels, scores),
        "brier": float(np.mean((scores / SCORE_SCALE - labels) ** 2)),
    }


def site_interval(labels, base, winner, sites):
    groups = [np.flatnonzero(sites == site) for site in sorted(set(sites))]
    rng = np.random.default_rng(43)
    deltas = []
    for _ in range(2000):
        rows = np.concatenate([groups[i] for i in rng.integers(len(groups), size=len(groups))])
        if labels[rows].min() != labels[rows].max():
            deltas.append(average_precision(labels[rows], winner[rows]) - average_precision(labels[rows], base[rows]))
    return np.quantile(deltas, [0.025, 0.975]).tolist() if deltas else None


class Pilot:
    def __init__(self, eligible, features, splits, image, deadline, code, feature_sets=None):
        self.eligible = eligible
        self.features = features
        self.splits = splits
        self.image = image
        self.deadline = deadline
        self.code = code
        self.feature_sets = feature_sets if feature_sets is not None else icu_cohort.FEATURES
        self.docker = local_docker()
        self.labels = np.asarray([row["label"] for row in eligible], dtype=int)

    def run(self, columns, ridge, train, evaluation):
        keys = self.feature_sets[columns]
        matrix = [[-999 if row[key] is None else row[key] for key in keys] for row in self.features]
        rows = self.splits[evaluation]
        rng = np.random.default_rng(79)
        order = rng.permutation(len(rows))
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise ExperimentError("The ICU pilot exceeded its Docker execution budget.")
        start = time.monotonic()
        result = execute_container(self.docker, self.image, {
            "training": [matrix[row] for row in train],
            "evaluation": [matrix[row] for row in rows[order]],
            "labels": self.labels[train].tolist(), "code": self.code,
            "config": {"classifier": "ridge", "ridge": ridge},
        }, min(remaining, CONTAINER_LIMITS["max_seconds"]))
        predictions = result.get("predictions", [])
        if len(predictions) != len(rows) or any(type(value) is not int or not 0 <= value <= SCORE_SCALE for value in predictions):
            raise ExperimentError("The ICU worker returned invalid risk scores.")
        scores = np.asarray(predictions)[np.argsort(order)]
        return scores, {
            **metrics(self.labels[rows], scores),
            "seconds": time.monotonic() - start,
            "cpu_seconds": result["total_cpu_seconds"],
        }


def stage(state, store, name, message):
    state["stage"] = name
    event(store, state, message)


def trial(store, project, state, pilot, identifier, name, columns, ridge, hypothesis, parent=None, arm=None):
    row = {
        "id": identifier, "name": name, "hypothesis": hypothesis, "parent": parent,
        "columns": columns, "ridge": ridge, "status": "running",
    }
    if arm:
        row["arm"] = arm
    state["trials"].append(row)
    event(store, state, f"Testing {name.lower()}. {hypothesis}", trial=identifier)
    try:
        scores, result = pilot.run(columns, ridge, pilot.splits["train"], "validation")
    except (OSError, ValueError, RuntimeError) as error:
        row.update(status="failed", error=str(error), artifact=f"trials/{identifier}.json")
        write_json(project / row["artifact"], row)
        event(store, state, f"{name} failed during execution. {error}", "error", trial=identifier)
        raise
    row.update(result, status="completed", artifact=f"trials/{identifier}.json")
    write_json(project / row["artifact"], {**row, "validation_scores_millionths": scores.tolist()})
    event(store, state, f"{name} scored {result['average_precision']:.3f} average precision on validation.", trial=identifier)
    return row


def evaluate(pilot, base, winner):
    train = np.concatenate([pilot.splits["train"], pilot.splits["validation"]])
    scores = {}
    for name, row in (("baseline", base), ("winner", winner)):
        first, result = pilot.run(row["columns"], row["ridge"], train, "test")
        second, _ = pilot.run(row["columns"], row["ridge"], train, "test")
        scores[name] = (first, {**result, "replayed": bool(np.array_equal(first, second))})
    base_scores, base_metrics = scores["baseline"]
    selected_scores, selected_metrics = scores["winner"]
    rows = pilot.splits["test"]
    interval = site_interval(
        pilot.labels[rows], base_scores, selected_scores,
        np.asarray([pilot.eligible[row]["site"] for row in rows]),
    )
    gain = selected_metrics["average_precision"] - base_metrics["average_precision"]
    replayed = base_metrics["replayed"] and selected_metrics["replayed"]
    return {
        "status": "replay-failed" if not replayed else
        "improved" if gain > 0 and interval and interval[0] > 0 else "inconclusive",
        "winner": winner["id"], "baseline": base_metrics, "candidate": selected_metrics,
        "gain": gain, "interval": interval, "replayed": replayed,
        "test_examples": len(rows),
        "test_events": int(pilot.labels[rows].sum()),
    }, {"baseline": base_scores.tolist(), "winner": selected_scores.tolist()}


def write_evidence(project, state):
    study = state["icu"]
    audit = state.get("verification")
    lines = [
        "# ICU ventilation documentation pilot", "",
        f"Source: [eICU demo v2.0.1]({icu_cohort.SOURCE_URL}), ODbL 1.0.", "",
        "Retrospective exploratory study. The endpoint measures treatment charting before ICU discharge and within 48 hours after an hour-six landmark.",
        "Hospital-size and population claims cannot be inferred from anonymized site codes in the demo.", "",
        "## Decision log", "",
        *(f"- {item['message']}" for item in state["events"]), "",
        "## Validation experiments", "",
        "| Method | Average precision | Brier score | Worker seconds |", "| --- | ---: | ---: | ---: |",
        *(f"| {row['name']} | {row['average_precision']:.4f} | {row['brier']:.4f} | {row['seconds']:.3f} |"
          for row in state["trials"] if row["status"] == "completed"),
    ]
    if audit:
        lines += [
            "", "## Locked test", "",
            f"Baseline AP {audit['baseline']['average_precision']:.4f}. Final candidate AP {audit['candidate']['average_precision']:.4f}.",
            f"AP difference {audit['gain']:+.4f}. Paired 95% site-code bootstrap interval {audit['interval']}.",
            f"{audit['test_examples']} test stays, {audit['test_events']} documentation events. Exact replay {audit['replayed']}.",
        ]
    lines += [
        "", "## Limitations", "",
        "The original 12-hour endpoint used respiratory-care start offsets with an invasive-airway record. That endpoint failed the minimum count for this pilot.",
        "The alternate endpoint uses a pulmonary mechanical-ventilation treatment code. Its offset is a chart entry, which may lag care and may miss unrecorded events.",
        "One adult admission per released patient code is chosen deterministically before checking the outcomes.",
        "Source files use anonymized site codes. This split only establishes separation by released code.",
        "Model selection used validation only. The locked test was scored outside Docker and reused only for exact replay and the paired interval.",
        "The learning decisions use preset rules and within-study results. This run does not establish cross-study transfer.",
        f"Generated estimator and split seed are recorded. The study allowed {CANDIDATES} candidate trials and {SECONDS} seconds for fitting, scoring and replay.",
        f"Verified input source hashes: {study['inputs']}.",
    ]
    write_bytes(project / "report.md", ("\n".join(lines) + "\n").encode())
    artifacts = ["report.md", "generated/estimator.py", "icu-protocol.json"]
    artifacts.extend(row["artifact"] for row in state["trials"] if row.get("artifact"))
    if audit:
        artifacts.append("verification.json")
    write_json(project / "manifest.json", {
        "provenance": state["provenance"], "artifacts": {path: sha256(project / path) for path in artifacts},
    })


def create(store):
    state = store.create(
        "ICU ventilation study", "Can early ICU measurements predict later ventilation documentation?",
        CANDIDATES, SECONDS, "docker", False, [], False, generate_code=True,
    )
    state.update(kind="icu", icu={"source": icu_cohort.SOURCE_URL})
    store.save(state)
    return state


def run(store, inputs, project_id=None):
    state = store.load(project_id) if project_id else create(store)
    state["status"] = "running"
    project = store.project_dir(state["id"])
    with file_lock(project / "run.lock"):
        try:
            stage(state, store, "planning", "Checking the 12-hour ventilation-onset study against the open eICU data.")
            run_pilot(store, project, state, inputs)
        except Exception as error:
            state.update(status="failed", finished=utc_now())
            event(store, state, f"ICU pilot stopped. {error}", "error")
            raise
    return state


def run_pilot(store, project, state, inputs):
    study = state["icu"]
    study["inputs"] = icu_cohort.source_hashes(inputs)
    eligible, counts = icu_cohort.cohort(inputs)
    study["cohort"] = counts
    if counts["primary_events"] >= MIN_PRIMARY_EVENTS:
        raise ExperimentError("This pilot's fallback is for an underpowered 12-hour onset cohort.")
    study["primary_failure"] = {
        "observed": counts["primary_events"], "minimum": MIN_PRIMARY_EVENTS,
        "reason": "Too few usable invasive-airway start records for a split into separate site-code groups.",
    }
    event(store, state, f"12-hour onset check failed. Found {counts['primary_events']} usable starts and required at least {MIN_PRIMARY_EVENTS}.", "error")
    study["next_decision"] = (
        "Keep the six-hour prediction cutoff. Test a 48-hour window for the first charted mechanical-ventilation treatment as a separate endpoint."
    )
    stage(state, store, "cohort", study["next_decision"])
    splits = icu_cohort.split_by_site(eligible)
    study["splits"] = {
        name: {"stays": len(rows), "events": sum(eligible[i]["label"] for i in rows),
               "site_codes": len({eligible[i]["site"] for i in rows})}
        for name, rows in splits.items()
    }
    if any(part["events"] < 5 or part["events"] >= part["stays"] for part in study["splits"].values()):
        raise ExperimentError("The alternate endpoint lacks enough events in at least one partition.")
    event(store, state, f"Prepared {len(eligible)} stays and {counts['proxy_events']} treatment records. Reserved separate site codes for validation and test.")
    features = icu_cohort.feature_rows(inputs, eligible)
    image = worker_image_id()
    source = Path(__file__).parent
    snapshots = {}
    for filename in ("icu.py", "icu_cohort.py", "execution.py", "container_worker.py"):
        path = f"evolab/{filename}"
        target = project / "snapshot" / path
        write_bytes(target, (source / filename).read_bytes())
        snapshots[path] = sha256(target)
    write_bytes(project / "generated/estimator.py", ESTIMATOR.encode())
    state["provenance"] = {"files": snapshots, "worker_image": image, "container_limits": CONTAINER_LIMITS}
    write_json(project / "icu-protocol.json", {
        "dataset": icu_cohort.SOURCE_URL, "inputs": study["inputs"],
        "landmark_minutes": icu_cohort.CUTOFF, "primary_end_minutes": icu_cohort.PRIMARY_END,
        "pilot_end_minutes": icu_cohort.PILOT_END, "primary_minimum_events": MIN_PRIMARY_EVENTS,
        "cohort": counts, "splits": study["splits"], "split_seed": 17, "features": icu_cohort.FEATURES,
        "metric": "Average precision", "selection": "Highest validation AP; ties keep the earlier trial.",
        "budget": state["budget"], "model": "ridge-penalized logistic regression",
        "eligibility": "Adult first-unit admissions, one per patient code, still in ICU at six hours, no earlier recorded start, ventilation code, or invasive airway.",
        "split": "Release site codes are disjoint. Each outcome stratum assigns 25% of codes to validation and 25% to test, rounded down.",
        "documentation_rule": "If counts alone do not beat the baseline on validation, test trends next. Otherwise test trends plus counts next.",
    })
    study["generated_estimator"] = True
    stage(state, store, "experiments", "Starting the held-out validation experiments in resource-limited Docker workers.")
    started = time.monotonic()
    pilot = Pilot(eligible, features, splits, image, started + SECONDS, ESTIMATOR)
    baseline = trial(store, project, state, pilot, "baseline", "Vital-sign baseline", "summary", 1.0,
                     "Establish a reference with age and average vital signs through hour six.")
    counts_trial = trial(store, project, state, pilot, "exp-01", "Recording frequency alone", "documentation", 1.0,
                         "Check whether counts of vital readings and available lab results carry predictive signal.", "baseline")
    gain = counts_trial["average_precision"] - baseline["average_precision"]
    missed = gain <= 0
    ordering = ("trends", "with_documentation") if missed else ("with_documentation", "trends")
    reason = (
        "Recording frequency alone scored below or tied the vital-sign baseline. Test changes in vital signs next."
        if missed else "Recording frequency alone beat the baseline. Test whether it adds to vital-sign trends next."
    )
    study["learning"] = {"evidence": "exp-01", "next": "exp-02", "gain": gain, "message": reason}
    event(store, state, reason, trial="exp-01")
    titles = {"trends": "Vital-sign trends", "with_documentation": "Trends plus recording frequency"}
    hypotheses = {
        "trends": "Compare early and late vital signs to test whether direction of change adds signal.",
        "with_documentation": "Compare a combined model to trends alone to probe the contribution of recording frequency.",
    }
    for number, columns in enumerate(ordering, 2):
        trial(store, project, state, pilot, f"exp-{number:02}", titles[columns], columns, 1.0,
              hypotheses[columns], "exp-01" if number == 2 else "baseline")
    trial(store, project, state, pilot, "exp-04", "Trends plus measured lab values", "with_labs", 1.0,
          "Test if early acid-base measurements add signal to vital-sign trends.", "baseline")
    best = max(state["trials"], key=lambda row: row["average_precision"])
    trial(store, project, state, pilot, "exp-05", "Stronger regularization", best["columns"], 10.0,
          "Penalize large weights more strongly on the best validation feature set.", best["id"])
    best = max(state["trials"], key=lambda row: row["average_precision"])
    study["winner"] = best["id"]
    stage(state, store, "verification", f"Locked {best['name'].lower()} using validation scores. Opening the untouched test partition.")
    result, scores = evaluate(pilot, baseline, best)
    write_json(project / "verification.json", {**result, "test_scores_millionths": scores})
    state["verification"] = result
    study["execution_seconds"] = time.monotonic() - started
    study["validation_events"] = study["splits"]["validation"]["events"]
    event(store, state, "Test risk scores matched on independent reruns." if result["replayed"] else
          "Test reruns produced different risk scores.")
    state.update(stage="report", status="completed", finished=utc_now())
    state["events"].append({"at": utc_now(), "message": "Saved the report, input hashes, run records and replay evidence.", "level": "info"})
    write_evidence(project, state)
    store.save(state)


def replay(project, state, inputs):
    if icu_cohort.source_hashes(inputs) != state["icu"]["inputs"]:
        raise ValueError("The ICU input checksums differ from those used by the study.")
    eligible, counts = icu_cohort.cohort(inputs)
    if counts != state["icu"]["cohort"]:
        raise ValueError("The ICU replay cohort changed.")
    features = icu_cohort.feature_rows(inputs, eligible)
    splits = icu_cohort.split_by_site(eligible)
    expected = read_json(project / "verification.json")["test_scores_millionths"]
    code = (project / "generated/estimator.py").read_text()
    pilot = Pilot(eligible, features, splits, state["provenance"]["worker_image"], time.monotonic() + SECONDS, code)
    by_id = {row["id"]: row for row in state["trials"]}
    train = np.concatenate([splits["train"], splits["validation"]])
    for role, identifier in (("baseline", "baseline"), ("winner", state["verification"]["winner"])):
        row = by_id[identifier]
        scores, _ = pilot.run(row["columns"], row["ridge"], train, "test")
        if scores.tolist() != expected[role]:
            raise ValueError(f"The ICU {role} test risk scores changed on replay.")
