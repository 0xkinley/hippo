"""Bring-your-own-data research studies on tabular CSV files.

Flow: upload a CSV -> profile its columns -> draft a plan for a question and outcome
column (feasibility, leakage checks, ideas) -> lock the plan -> try single-change ideas
on the validation split in isolated workers -> test the locked winner once on the sealed
test split -> replay it in fresh workers -> report, manifest and memory.
"""

import csv
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

from . import agent, ai_planner, harmonize, reviewer
from .public_errors import validation_message
from .research import event
from .storage import VIRTUAL_MOUSE_STAMP, read_json, reserve_write, sha256, utc_now, write_bytes, write_json
from .tabular_models import auroc, score

MISSING = {"", "na", "n/a", "nan", "null", "none", "?", "-", "missing"}
MAX_BYTES = 64 * 1024 * 1024
MAX_ROWS, MAX_COLUMNS, MAX_LEVELS, MAX_CLASSES = 200_000, 300, 30, 20
SPLIT_SEED, BOOTSTRAP = 2024, 500
AI_SEND = None  # tests replace this with a simulated model
AGENT_SEND = None  # tests replace this with a simulated agent
CEILING = 0.995  # a practice score this high leaves nothing to improve
REVIEW_SEND = None  # tests replace this with a simulated reviewer
CODE_SEND = None  # tests replace this with a simulated code-writing model
MAX_AI_FEATURES = 3
ROOT = Path(__file__).resolve().parent.parent

BASELINE = {"model": "logistic", "l2": 1.0, "k": 15, "scale": True, "flags": False, "log": False, "drop_sparse": False}
CHANGES = [
    ("flags", {"flags": True}, "Add missing-value indicators",
     "Whether a value was recorded at all can carry information, for example when sicker patients are measured more often."),
    ("model:knn15", {"model": "knn", "k": 15}, "Switch to k-nearest neighbours (k=15)",
     "Similar rows may share outcomes in ways a straight-line model can't capture."),
    ("log", {"log": True}, "Log-transform skewed measurements",
     "Lab-style values are often right-skewed; compressing them can make patterns easier to fit."),
    ("l2:0.1", {"l2": 0.1}, "Weaker regularization (λ=0.1)", "The model may be held back too much and underfit."),
    ("l2:10", {"l2": 10.0}, "Stronger regularization (λ=10)", "With many columns, a simpler model may generalize better."),
    ("model:ridge", {"model": "ridge"}, "Switch to a ridge classifier", "A different linear fit that is robust with correlated columns."),
    ("drop_sparse", {"drop_sparse": True}, "Drop mostly-empty columns", "Columns missing in over half the rows may add noise."),
    ("model:knn5", {"model": "knn", "k": 5}, "Switch to k-nearest neighbours (k=5)", "A more local neighbourhood can capture small subgroups."),
    ("model:centroid", {"model": "centroid"}, "Switch to nearest centroid", "A very simple rule can be hard to beat on small data."),
]


# ---------- data intake ----------

def data_dir(store):
    return store.root / "research-data"


def upload(store, filename, data):
    if not 1 <= len(data) <= MAX_BYTES:
        raise ValueError("Upload a CSV between 1 byte and 64 MiB.")
    name = Path(str(filename)).name[:120]
    if not name.lower().endswith((".csv", ".tsv", ".txt")):
        raise ValueError("Upload a .csv file.")
    digest = hashlib.sha256(data).hexdigest()
    folder = data_dir(store)
    path = folder / f"{digest[:12]}.csv"
    header, body = _parse_table(data)
    if not path.exists():
        write_bytes(path, data)
    elif sha256(path) != digest:
        raise ValueError("The stored dataset differs from the uploaded file.")
    meta_path = folder / f"{digest[:12]}.json"
    if not meta_path.exists() or not read_json(meta_path).get("source"):
        write_json(meta_path, {"filename": name, "sha256": digest, "bytes": len(data), "uploaded": utc_now()})
    meta = read_json(meta_path)
    if meta["sha256"] != digest:
        raise ValueError("The stored dataset differs from the uploaded file.")
    return _profile(digest[:12], header, body, meta)


def load_table(store, dataset):
    if len(dataset) != 12 or any(c not in "0123456789abcdef" for c in dataset):
        raise ValueError("Unknown dataset.")
    path = data_dir(store) / f"{dataset}.csv"
    if not path.exists():
        raise ValueError("Upload the dataset again; it is no longer in this workspace.")
    raw = path.read_bytes()
    meta = read_json(data_dir(store) / f"{dataset}.json")
    if hashlib.sha256(raw).hexdigest() != meta["sha256"] or not meta["sha256"].startswith(dataset):
        raise ValueError("The dataset changed after upload. Attach the original file or start a new plan.")
    header, body = _parse_table(raw)
    return header, body, meta


def _parse_table(raw):
    text = raw.decode("utf-8-sig", errors="replace")
    try:
        dialect = csv.Sniffer().sniff(text[:20_000], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.reader(io.StringIO(text), dialect))
    rows = [row for row in rows if any(cell.strip() for cell in row)]
    if len(rows) < 2:
        raise ValueError("The file needs a header row and at least one data row.")
    header = [cell.strip() or f"column_{index + 1}" for index, cell in enumerate(rows[0])]
    if len(header) > MAX_COLUMNS:
        raise ValueError(f"Use at most {MAX_COLUMNS} columns.")
    if len(rows) - 1 > MAX_ROWS:
        raise ValueError(f"This file exceeds the supported limit of {MAX_ROWS} rows.")
    body = [row + [""] * (len(header) - len(row)) for row in rows[1:]]
    for index, name in enumerate(header):
        if name.casefold() == "data_kind" and any(row[index].strip().casefold() == VIRTUAL_MOUSE_STAMP.casefold() for row in body):
            raise ValueError("This file contains virtual-mouse simulations. Use Simulate to inspect these rows. "
                             "Upload observed measurements for a real-data study.")
    return header, body


def as_number(value):
    value = value.strip()
    if value.lower() in MISSING:
        return None
    for candidate in (value, value.replace(",", "")):
        try:
            return float(candidate)
        except ValueError:
            continue
    return "text"


def describe(header, body):
    columns = []
    for index, name in enumerate(header):
        values = [row[index].strip() for row in body]
        present = [value for value in values if value.lower() not in MISSING]
        parsed = [as_number(value) for value in present]
        numeric = sum(isinstance(value, float) for value in parsed)
        unique = len(set(present))
        kind = "numeric" if present and numeric >= 0.95 * len(present) else "category"
        if not present or unique == 1:
            kind = "constant"
        elif unique == len(body) and (kind == "category" or "id" in name.lower().replace("_", " ").split() or name.lower().endswith("id")):
            kind = "id"
        elif kind == "category" and unique > MAX_LEVELS:
            kind = "text"
        columns.append({
            "name": name, "kind": kind, "missing": round(1 - len(present) / max(len(values), 1), 4), "unique": unique,
            "example": present[0][:40] if present else "", "outcome_ok": 2 <= unique <= MAX_CLASSES,
        })
    return columns


def profile(store, dataset):
    header, body, meta = load_table(store, dataset)
    return _profile(dataset, header, body, meta)


def _profile(dataset, header, body, meta):
    return {"dataset": dataset, "filename": meta["filename"], "sha256": meta["sha256"], "rows": len(body),
            "columns": describe(header, body), "source": meta.get("source")}


# ---------- planning ----------

def clean_label(value):
    """Trim whitespace, stray quotes and escaped tabs that often creep into outcome labels."""
    return value.replace("\\t", "").replace("\t", "").strip().strip("'\"").strip()


def label_cleaning(header, body, target):
    """Which raw outcome labels were merged by cleaning, so the plan can show it."""
    if target not in header:
        return []
    position = header.index(target)
    merged = {}
    for row in body:
        raw = row[position]
        cleaned = clean_label(raw)
        if raw.strip() != cleaned and cleaned.lower() not in MISSING:
            merged.setdefault(raw.strip(), [cleaned, 0])[1] += 1
    return [{"raw": raw, "now": cleaned, "rows": count} for raw, (cleaned, count) in sorted(merged.items())]


def choose_positive(classes, labels, question=""):
    """Which of two outcome labels means 'the outcome happened'."""
    def score(value):
        low = value.lower()
        words = set(re.findall(r"[a-z0-9]+", low))
        points = 0
        if words & {"1", "yes", "true", "positive", "present", "y", "died", "dead", "deceased", "event", "sick", "malignant", "bad"}:
            points += 4
        if re.match(r"(not|no|non|un)[_\s-]?", low) or words & {"negative", "absent", "no", "false", "benign", "healthy", "good"}:
            points -= 4
        if question and re.search(r"\b" + re.escape(low) + r"\b", question.lower()):
            points += 2
        return points
    counts = {value: labels.count(value) for value in classes}
    return max(classes, key=lambda value: (score(value), -counts[value]))


def encode(header, body, target, exclude, positive=None, question=""):
    columns = {column["name"]: column for column in describe(header, body)}
    if target not in columns:
        raise ValueError("Choose the outcome column.")
    if not columns[target]["outcome_ok"]:
        raise ValueError("The outcome column needs between 2 and 20 distinct values. Predicting a continuous number isn't supported yet.")
    index = {name: position for position, name in enumerate(header)}
    labelled = [row for row in body if clean_label(row[index[target]]).lower() not in MISSING]
    labels = [clean_label(row[index[target]]) for row in labelled]
    classes = sorted(set(labels))
    if len(classes) == 2:
        if positive not in classes:
            positive = choose_positive(classes, labels, question)
        classes = [value for value in classes if value != positive] + [positive]
    code = {value: number for number, value in enumerate(classes)}
    y = np.array([code[value] for value in labels], dtype=np.int64)
    features, names, sources = [], [], []
    for name in header:
        column = columns[name]
        if name == target or name in exclude or column["kind"] in ("id", "constant", "text"):
            continue
        raw = [row[index[name]].strip() for row in labelled]
        if column["kind"] == "numeric":
            values = [as_number(value) for value in raw]
            features.append([value if isinstance(value, float) else np.nan for value in values])
            names.append(name)
            sources.append(name)
        else:
            levels = sorted({value for value in raw if value.lower() not in MISSING})
            for level in levels:
                features.append([np.nan if value.lower() in MISSING else float(value == level) for value in raw])
                names.append(f"{name} = {level}")
                sources.append(name)
    if not features:
        raise ValueError("No usable predictor columns are left. Include at least one numeric or category column.")
    x = np.array(features, dtype=float).T
    return x, y, classes, names, sources, columns


def split(y):
    rng = np.random.default_rng(SPLIT_SEED)
    parts = {"train": [], "validation": [], "test": []}
    for label in np.unique(y):
        rows = rng.permutation(np.flatnonzero(y == label))
        test, validation = len(rows) // 5, len(rows) // 5
        parts["test"] += rows[:test].tolist()
        parts["validation"] += rows[test:test + validation].tolist()
        parts["train"] += rows[test + validation:].tolist()
    return {name: np.array(sorted(rows), dtype=np.int64) for name, rows in parts.items()}


def leakage(x, y, names, sources, rows, classes):
    if len(classes) != 2:
        return []
    flagged = {}
    for column in range(x.shape[1]):
        values = x[rows, column]
        known = ~np.isnan(values)
        if known.sum() < 20 or len(np.unique(y[rows][known])) < 2:
            continue
        area = auroc(y[rows][known] == 1, values[known])
        strength = max(area, 1 - area)
        if strength >= 0.97 and strength > flagged.get(sources[column], (0, ""))[0]:
            flagged[sources[column]] = (strength, names[column])
    return [{"column": column, "auroc": round(strength, 4), "feature": feature}
            for column, (strength, feature) in sorted(flagged.items(), key=lambda item: -item[1][0])]


def prior_knowledge(store, dataset_sha, target):
    """What earlier completed, replayed studies on the same file learned."""
    from . import memory

    knowledge = {"studies": [], "notes": [], "helped": [], "hurt": [], "leaks": []}
    for state in sorted(store.list(), key=lambda item: item["created"]):
        if (state.get("kind") != "research" or state["status"] != "completed" or not memory.replayed(state)
                or state["plan"]["dataset_sha256"] != dataset_sha or state["plan"]["target"] != target
                or (state.get("review") or {}).get("verdict") == "reject"):
            continue
        knowledge["studies"].append(state["id"])

        base = next(row["accuracy"] for row in state["trials"] if row["id"] == "baseline")
        for row in state["trials"]:
            if row.get("parent") == "baseline":
                bucket = "helped" if row["accuracy"] > base + 0.002 else "hurt" if row["accuracy"] < base - 0.01 else None
                if bucket:
                    name = next((change[2] for change in CHANGES if change[0] == row["intervention"]), "Derived feature")
                    knowledge["notes"].append(f"{name} {bucket} on development practice rows.")
                if bucket and row["intervention"] not in knowledge[bucket]:
                    knowledge[bucket].append(row["intervention"])
        knowledge["leaks"] += [item["column"] for item in state["plan"].get("leakage", []) if item["column"] not in knowledge["leaks"]]
    knowledge["notes"] = list(dict.fromkeys(knowledge["notes"]))[:12]
    return knowledge


TIMING_WORDS = re.compile(r"discharg|length[_ ]?of[_ ]?stay|\blos\b|death|died|mortality|deceased|readmi|follow[_ ]?up|"
                          r"post[_ ]?op|outcome|final[_ ]?diag|disposition|survival|days[_ ]?to", re.IGNORECASE)


def timing_names(columns, target):
    """Columns whose names suggest they're recorded at or after the outcome."""
    return [{"column": column["name"], "reason": "Its name suggests it is recorded at or after the outcome (e.g. at discharge)."}
            for column in columns.values() if column["name"] != target and column["kind"] in ("numeric", "category")
            and TIMING_WORDS.search(column["name"].replace("_", " ") + " " + column["name"])]


def plans_dir(store):
    return data_dir(store) / "plans"


def all_columns(header, body, target, y):
    """Every usable predictor, ignoring the user's exclusions, so flagged columns stay on record."""
    x, _, _, names, sources, _ = encode(header, body, target, set())
    return x, y, names, sources


def draft_plan(store, payload):
    question = str(payload.get("question", "")).strip()
    if not 5 <= len(question) <= 500:
        raise ValueError("Write your research question in 5 to 500 characters.")
    dataset, target = str(payload.get("dataset", "")), str(payload.get("target", ""))
    exclude = payload.get("exclude") or []
    if not isinstance(exclude, list) or not all(isinstance(name, str) for name in exclude):
        raise ValueError("Excluded columns must be a list of column names.")
    candidates = payload.get("candidates", 12)
    seconds = payload.get("seconds", 120)
    if type(candidates) is not int or not 1 <= candidates <= 20:
        raise ValueError("Set the experiment budget between 1 and 20 ideas.")
    if type(seconds) is not int or not 20 <= seconds <= 900:
        raise ValueError("Set the time limit between 20 and 900 seconds.")
    header, body, meta = load_table(store, dataset)
    basket = None
    if "basket" in payload:
        basket = harmonize.inspect(store, {**payload["basket"], "target": target, "exclude": exclude}, confirm=True)
        if basket["development"] != dataset:
            raise ValueError("Select the same development dataset when confirming the mapping.")
        header, body = harmonize.aligned(header, body, basket, 0)
    x, y, classes, names, sources, columns = encode(header, body, target, set(exclude), question=question)
    parts = split(y)
    counts = {classes[label]: int((y == label).sum()) for label in range(len(classes))}
    smallest = min(counts.values())
    test_smallest = min(int((y[parts["test"]] == label).sum()) for label in range(len(classes)))
    metric = "auroc" if len(classes) == 2 else "balanced_accuracy"
    if len(y) < 60 or smallest < 15 or test_smallest < 3:
        feasibility = {"level": "blocked", "message": f"Too little data to answer this: the rarest outcome ('{min(counts, key=counts.get)}') "
                       f"has {smallest} rows and only {test_smallest} would reach the final exam. Any result would be noise."}
    elif smallest < 50 or test_smallest < 10:
        feasibility = {"level": "warning", "message": f"The rarest outcome has only {smallest} rows ({test_smallest} in the final exam). "
                       "Results will be noisy, and an honest 'inconclusive' is likely."}
    else:
        feasibility = {"level": "ok", "message": f"Enough data: the rarest outcome has {smallest} rows, {test_smallest} of them in the final exam."}
    used = sorted(set(sources))
    skipped = [{"column": column["name"], "reason": {"id": "looks like an ID (unique per row)", "constant": "never changes",
                                                    "text": "free text with too many distinct values"}[column["kind"]]}
               for column in columns.values() if column["kind"] in ("id", "constant", "text") and column["name"] != target]
    knowledge = prior_knowledge(store, meta["sha256"], target)
    rule_order = ([key for key, *_ in CHANGES if key in knowledge["helped"]]
                  + [key for key, *_ in CHANGES if key not in knowledge["helped"] and key not in knowledge["hurt"]]
                  + [key for key, *_ in CHANGES if key in knowledge["hurt"]])
    leaks = leakage(*all_columns(header, body, target, y), parts["train"], classes)
    ideas = {key: {"id": key, "name": name, "why": why} for key, _, name, why in CHANGES}
    ai = {"used": False, "reason": "AI planner turned off for this plan."}
    if payload.get("use_ai", True):
        ai = ai_planner.plan({
            "question": question, "target": target, "counts": {classes[label]: int((y == label).sum()) for label in range(len(classes))},
            "columns": [{key: column[key] for key in ("name", "kind", "missing")} for column in columns.values()
                        if column["name"] != target and column["kind"] in ("numeric", "category")],
            "leakage": leaks,
        "timing_names": timing_names(columns, target), "memory": knowledge["notes"], "ideas": [ideas[key] for key in rule_order],
        }, send=AI_SEND)
    order = ai["order"] if ai.get("used") else rule_order
    plan = {
        "question": question, "dataset": dataset, "filename": meta["filename"], "dataset_sha256": meta["sha256"],
        "source": meta.get("source"),
        "label_cleaning": label_cleaning(header, body, target),
        "target": target, "classes": classes, "counts": counts, "rows": int(len(y)),
        "metric": metric, "metric_name": "AUROC" if metric == "auroc" else "balanced accuracy",
        "metric_help": ("How often the model ranks a row with the outcome above a row without it. 0.5 is a coin flip, 1.0 is perfect."
                        if metric == "auroc" else "Average share of each outcome class predicted correctly. 1 / classes is chance."),
        "positive": classes[1] if len(classes) == 2 else None,
        "splits": {name: int(len(rows)) for name, rows in parts.items()},
        "features": {"columns": used, "encoded": len(names)}, "excluded": sorted(exclude), "skipped": skipped,
        "missing": {name: columns[name]["missing"] for name in used}, "final_exam_rarest": test_smallest,
        "leakage": leaks,
        "timing_names": timing_names(columns, target),
        "feasibility": feasibility, "candidates": candidates, "seconds": seconds,
        "baseline": "Logistic regression on scaled columns, missing values filled with the training median",
        "ideas": [{**ideas[key], "note": ai.get("notes", {}).get(key, "") if ai.get("used") else
                   ("Helped in an earlier study on this file." if key in knowledge["helped"] else
                    "Hurt in an earlier study on this file, so it goes last." if key in knowledge["hurt"] else "")} for key in order],
        "memory": knowledge,
        "ai": ai,
        "search": "agent" if ai.get("used") and payload.get("use_agent", True) else "rules",
        "ai_code": bool(ai.get("used") and payload.get("use_agent", True) and payload.get("ai_code", True)),
        "success": "The locked winner must beat the baseline on the sealed final exam, with a 95% interval for the gain that stays above zero, "
                   "and must give identical predictions when re-run.",
        "planner": (f"{ai['model']} via the AI gateway, checked by EvoLab's rules" if ai.get("used") else
                    "EvoLab rule-based planner" + (" using memory from earlier studies" if knowledge["studies"] else "")),
    }
    if basket:
        plan["basket"] = basket
    plan["fingerprint"] = hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()
    write_json(plans_dir(store) / f"{plan['fingerprint']}.json", plan)
    return plan


# ---------- running ----------

def create(store, payload):
    fingerprint = str(payload.get("fingerprint", ""))
    path = plans_dir(store) / f"{fingerprint}.json"
    if len(fingerprint) != 64 or any(c not in "0123456789abcdef" for c in fingerprint) or not path.exists():
        raise ValueError("Draft and review a plan before starting the study.")
    plan = read_json(path)
    stored = {key: value for key, value in plan.items() if key != "fingerprint"}
    if hashlib.sha256(json.dumps(stored, sort_keys=True).encode()).hexdigest() != fingerprint:
        raise ValueError("The saved plan was modified after it was drafted.")
    requested = {"question": str(payload.get("question", "")).strip(), "dataset": payload.get("dataset"), "target": payload.get("target"),
                 "excluded": sorted(payload.get("exclude") or []), "candidates": payload.get("candidates"), "seconds": payload.get("seconds")}
    if any(plan[key] != value for key, value in requested.items()):
        raise ValueError("The plan changed since you reviewed it. Review the updated plan and approve it again.")
    if load_table(store, plan["dataset"])[2]["sha256"] != plan["dataset_sha256"]:
        raise ValueError("The dataset changed since the plan was drafted.")
    if "basket" in plan:
        confirmed = payload.get("basket") or {}
        stored_mapping = [{k: m[k] for k in ("dataset", "columns", "labels")} for m in plan["basket"]["mapping"]]
        if (confirmed.get("confirmed") is not True or confirmed.get("datasets") != [m["dataset"] for m in stored_mapping]
                or confirmed.get("mapping") != stored_mapping):
            raise ValueError("The data basket changed. Confirm the mapping and review the updated plan.")
        for source in plan["basket"]["sources"]:
            if load_table(store, source["dataset"])[2]["sha256"] != source["sha256"]:
                raise ValueError("A basket source changed since the plan was drafted.")
    elif payload.get("basket"):
        raise ValueError("Draft a new plan for this basket.")
    if plan["feasibility"]["level"] == "blocked":
        raise ValueError(plan["feasibility"]["message"])
    if type(payload.get("personal_data")) is not bool:
        raise ValueError("Say whether the data contains information about people.")
    title = plan["question"] if len(plan["question"]) <= 100 else plan["question"][:97] + "…"
    state = store.create(title, plan["question"], plan["candidates"], plan["seconds"], "local", False, [], False)
    state.update(kind="research", plan=plan, personal_data=payload["personal_data"],
                 dataset={"id": plan["dataset"], "filename": plan["filename"], "sha256": plan["dataset_sha256"], "rows": plan["rows"]})
    store.save(state)
    write_json(store.project_dir(state["id"]) / "plan.json", plan)
    return state


def config_name(config):
    model = {"logistic": f"Logistic (λ={config['l2']:g})", "ridge": f"Ridge (λ={config['l2']:g})",
             "knn": f"kNN (k={config['k']})", "centroid": "Nearest centroid"}[config["model"]]
    extras = [label for key, label in (("flags", "+ missing flags"), ("log", "+ log"), ("drop_sparse", "− sparse cols")) if config.get(key)]
    return " · ".join([model, *extras]) if extras else model


class Worker:
    """Runs one configuration per fresh, isolated Python process."""

    def __init__(self, folder, x, y, classes, missing, deadline, columns=()):
        self.folder, self.x, self.y, self.deadline = folder, x, y, deadline
        self.classes, self.missing = np.arange(len(classes)), missing
        self.columns, self.feature_code = list(columns), {}

    def scores(self, config, train_rows, eval_rows=None, *, external_x=None):
        remaining = self.deadline - time.time()
        if remaining <= 1:
            raise TimeoutError("The study's time limit was reached.")
        arrays = {"train_x": self.x[train_rows], "train_y": self.y[train_rows],
                  "eval_x": self.x[eval_rows] if external_x is None else external_x,
                  "missing": np.asarray(self.missing), "classes": self.classes}
        # The five numeric arrays are stored without compression. Include room for ZIP and NPY headers.
        size = sum(array.nbytes for array in arrays.values()) + 4096
        path = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.folder, suffix=".npz", delete=False) as handle:
                path = Path(handle.name)
                with reserve_write(path, size):
                    np.savez(handle, **arrays)
                    handle.flush()
            environment = {"PATH": os.environ.get("PATH", ""), "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1",
                           "MKL_NUM_THREADS": "1", "VECLIB_MAXIMUM_THREADS": "1"}
            command = [sys.executable, "-I", "-c",
                       f"import sys; sys.path.insert(0, {str(ROOT)!r}); from evolab.tabular_worker import main; main()"]
            request = {"arrays": str(path), "config": config, "columns": self.columns,
                       "feature_code": {key: self.feature_code[key] for key in config.get("features", [])}}
            result = subprocess.run(command, input=json.dumps(request) + "\n", capture_output=True,
                                    text=True, timeout=min(remaining, 300), env=environment, cwd=self.folder)
        except subprocess.TimeoutExpired:
            raise TimeoutError("An experiment ran past the study's time limit.") from None
        finally:
            if path is not None:
                path.unlink(missing_ok=True)
        if result.returncode:
            raise RuntimeError(result.stderr.strip().splitlines()[-1] if result.stderr.strip() else "The worker failed.")
        return np.array(json.loads(result.stdout)["scores"], dtype=float)


def digest(matrix):
    return hashlib.sha256(np.ascontiguousarray(matrix, dtype=np.float64).tobytes()).hexdigest()


def best_experiment(scored):
    return max(scored, key=lambda identifier: (scored[identifier][1], -list(scored).index(identifier)))


def check_feature(code, columns, stats, seconds=30):
    """Run the sandbox's property checks in a fresh, CPU-limited process."""
    command = [sys.executable, "-I", "-c",
               f"import sys; sys.path.insert(0, {str(ROOT)!r}); from evolab.feature_sandbox import check_cli; check_cli()"]
    try:
        result = subprocess.run(command, input=json.dumps({"code": code, "columns": columns, "stats": stats}), capture_output=True,
                                text=True, timeout=seconds, env={"PATH": os.environ.get("PATH", ""), "OMP_NUM_THREADS": "1"})
    except subprocess.TimeoutExpired:
        return {"ok": False, "checks": [], "error": "The code took too long on test data."}
    if result.returncode:
        return {"ok": False, "checks": [], "error": (result.stderr.strip().splitlines() or ["The check process failed."])[-1][:300]}
    return json.loads(result.stdout)


def write_feature_step(store, state, plan, scored, parent, worker, stats, deadline):
    """Ask the agent for feature code, check it in the sandbox, and register it. Returns (config, reason, feature)."""
    existing = state.setdefault("ai_features", [])
    event(store, state, "The agent is writing a new feature as code…")
    safe_columns = [{"name": col["name"], "missing": col["missing"]} for col in stats
                    if col["name"] in plan["features"]["columns"] and " = " not in col["name"]]
    draft = agent.write_feature({"question": plan["question"], "target": plan["target"], "stats": safe_columns, "existing": existing,
                                 "seconds_left": deadline - time.time()}, send=CODE_SEND)
    report = check_feature(draft["code"], [column["name"] for column in stats], stats)
    feature = {"id": f"ai-{len(existing) + 1}", "name": draft["name"], "idea": draft["idea"], "code": draft["code"],
               "sha256": hashlib.sha256(draft["code"].encode()).hexdigest(), "checks": report["checks"], "accepted": report["ok"],
               "error": report["error"]}
    if not report["ok"]:
        state.setdefault("rejected_features", []).append(feature)
        return None, f"The sandbox rejected its code: {report['error']}", feature
    existing.append(feature)
    worker.feature_code[feature["id"]] = feature["code"]
    write_bytes(store.project_dir(state["id"]) / "features" / f"{feature['id']}.py",
                (f"# {feature['name']}: {feature['idea']}\n# AI-written by {plan.get('ai', {}).get('model')}; passed: "
                 + "; ".join(report["checks"]) + "\n" + feature["code"] + "\n").encode())
    event(store, state, f"Sandbox approved the AI-written feature '{feature['name']}' ({report['columns']} new column(s)).")
    config = {**scored[parent][0], "features": [*scored[parent][0].get("features", []), feature["id"]]}
    return config, None, feature


def search(store, state, plan, scored, seen, record, deadline, worker=None, stats=None):
    """Choose experiments one at a time: the AI agent decides, EvoLab's rules check it and fill in."""
    by_key = {key: (change, name, why) for key, change, name, why in CHANGES}
    notes = {idea["id"]: idea.get("note") or by_key[idea["id"]][2] for idea in plan["ideas"]}
    order = [idea["id"] for idea in plan["ideas"]]
    base_value = scored["baseline"][1]
    mode = plan.get("search", "rules")
    trace = {"mode": mode, "model": plan.get("ai", {}).get("model") if mode == "agent" else None, "steps": [], "status": "running"}
    state["agent"] = trace
    failures, counter = 0, 0
    if base_value >= CEILING:
        trace["steps"].append({"n": 1, "source": "rules", "thought": "", "rejected": None, "finished": True,
                               "why": f"The starting model already scores {base_value:.3f} on practice data. There is no room left to improve, "
                                      "so EvoLab skips the search. A near-perfect score can also mean a column gives the answer away."})
        event(store, state, f"Baseline already near-perfect ({plan['metric_name']} {base_value:.3f}); skipping the search. "
                            "Check that no column gives the answer away.")
        trace["status"] = "done"
        store.save(state)
        return

    def make_config(parent, key):
        return {**scored[parent][0], **by_key[key][0]}

    def rule_next():
        for key in order:
            if json.dumps(make_config("baseline", key), sort_keys=True) not in seen:
                return "baseline", key, notes[key]
        gains = {row["intervention"]: row["accuracy"] - base_value for row in state["trials"] if row.get("parent") == "baseline"}
        best = best_experiment(scored)
        for key, _ in sorted(gains.items(), key=lambda item: -item[1]):
            if gains[key] > 0 and json.dumps(make_config(best, key), sort_keys=True) not in seen:
                return best, key, f"Combine the best result so far with: {by_key[key][1].lower()}."
        return None

    while counter < plan["candidates"] and time.time() < deadline:
        step = {"n": len(trace["steps"]) + 1, "source": "rules", "thought": "", "rejected": None}
        choice = None
        if mode == "agent" and failures < agent.MAX_FAILURES:
            trace["status"] = "thinking"
            store.save(state)
            results = [{"id": row["id"], "parent": row.get("parent"), "name": row["name"], "score": row["accuracy"]} for row in state["trials"]]
            parents = sorted(scored, key=lambda identifier: -scored[identifier][1])[:4]
            parents += ["baseline"] if "baseline" not in parents else []
            moves = [f"{parent}+{key}" for parent in parents for key in order
                     if json.dumps(make_config(parent, key), sort_keys=True) not in seen]
            if plan.get("ai_code") and worker is not None and len(state.get("ai_features", [])) < MAX_AI_FEATURES:
                moves += [f"{parent}+write_feature" for parent in parents[:2]]
            if not moves:
                break
            context = {"question": plan["question"], "metric": plan["metric_name"], "baseline": base_value, "results": results, "moves": moves,
                       "changes": [(key, by_key[key][1]) for key in order] + [("write_feature", "Write a brand-new feature as code (you'll write the code next)")],
                       "memory": plan.get("memory", {}).get("notes", []),
                       "tried": [f"{row['parent']}+{row['intervention']}" for row in state["trials"] if row.get("parent")],
                       "left": plan["candidates"] - counter, "seconds_left": deadline - time.time()}
            written = None
            try:
                proposal, _ = agent.decide(context, send=AGENT_SEND)
                step.update(thought=proposal["thought"][:300], action=proposal["action"], why=proposal["why"][:200])
                if proposal["change"] == "write_feature" and f"{proposal['parent']}+write_feature" in moves:
                    config, reason, written = write_feature_step(store, state, plan, scored, proposal["parent"], worker, stats, deadline)
                    step["feature"] = written
                else:
                    config, reason = agent.check(proposal, scored, by_key, seen, make_config, counter)
            except (OSError, ValueError, KeyError, TypeError) as error:
                config, reason = None, validation_message(error, "The AI agent could not propose a valid experiment.")
            if reason:
                failures += 1
                step["rejected"] = reason
                event(store, state, f"Guardrail rejected the agent's move: {reason}")
                if failures >= agent.MAX_FAILURES:
                    event(store, state, f"The agent failed {failures} times in a row; EvoLab's rules choose the remaining experiments.", "error")
            elif config is None:
                step.update(source="agent", finished=True)
                trace["steps"].append(step)
                event(store, state, f"The agent decided to stop: {proposal['why'] or proposal['thought']}")
                break
            elif written:
                failures = 0
                choice = (proposal["parent"], "feature:" + written["id"], written["idea"] or proposal["why"], "agent", config)
            else:
                failures = 0
                choice = (proposal["parent"], proposal["change"], proposal["why"] or proposal["thought"], "agent")
        if choice is None:
            fallback = rule_next()
            if fallback is None:
                trace["steps"].append({**step, "finished": True, "source": "rules", "why": "Every useful idea has been tried."})
                break
            choice = (*fallback, "rules")
        parent, key, why, source, *explicit = choice
        counter += 1
        identifier = f"exp-{counter:02d}"
        trace["status"] = "running"
        value = record(identifier, explicit[0] if explicit else make_config(parent, key), parent, key, why)
        if source == "rules" and step.get("why"):
            step["proposal"] = {"action": step.pop("action", ""), "why": step.pop("why")}
        step.update(source=source, parent=parent, change=key, change_name=by_key[key][1] if key in by_key else "AI-written feature", why=why,
                    experiment=identifier, score=value, delta=None if value is None else value - base_value)
        trace["steps"].append(step)
        store.save(state)
        if value is None:
            break
    trace["status"] = "done"
    store.save(state)


def run(store, project_id):
    state = store.load(project_id)
    try:
        _run(store, state)
    except Exception as error:  # noqa: BLE001 - every failure is recorded on the study
        state["status"] = "failed"
        event(store, state, validation_message(error, "The prediction study stopped before it could finish."), "error")


def paired_interval(metric, truth, candidate, baseline, class_ids):
    rng = np.random.default_rng(SPLIT_SEED)
    differences = []
    for _ in range(BOOTSTRAP):
        sample = rng.integers(0, len(truth), len(truth))
        if len(np.unique(truth[sample])) < len(class_ids):
            continue
        differences.append(score(metric, truth[sample], candidate[sample], class_ids)
                           - score(metric, truth[sample], baseline[sample], class_ids))
    return [float(np.quantile(differences, 0.025)), float(np.quantile(differences, 0.975))] if differences else None


def _run(store, state):
    project = store.project_dir(state["id"])
    plan = state["plan"]
    state.update(status="running", stage="planning")
    event(store, state, f"Plan locked before any results (fingerprint {plan['fingerprint'][:12]}). Planned by {plan['planner']}.")
    if plan["memory"]["studies"]:
        event(store, state, f"Recalled {len(plan['memory']['notes'])} verified findings from {len(plan['memory']['studies'])} earlier "
                            "study(ies) on this file; they set the order of ideas.")
    header, body, meta = load_table(store, plan["dataset"])
    if meta["sha256"] != plan["dataset_sha256"]:
        raise ValueError("The dataset changed after the plan was approved.")
    basket = plan.get("basket")
    if basket:
        header, body = harmonize.aligned(header, body, basket, 0)
    x, y, classes, names, sources, descriptions = encode(header, body, plan["target"], set(plan["excluded"]), positive=plan.get("positive"))
    parts = split(y)
    missing = np.isnan(x[parts["train"]]).mean(axis=0)
    deadline = time.time() + plan["seconds"]
    work = project / "work"
    work.mkdir(exist_ok=True)
    worker = Worker(work, x, y, classes, missing, deadline, names)
    labels = {name: y[rows] for name, rows in parts.items()}
    class_ids = np.arange(len(classes))

    def measure(config):
        matrix = worker.scores(config, parts["train"], parts["validation"])
        return matrix, score(plan["metric"], labels["validation"], matrix, class_ids)

    state["stage"] = "experiments"
    event(store, state, f"Final-exam rows ({len(parts['test'])}) sealed. Scoring ideas on {len(parts['validation'])} practice rows.")
    seen, scored = set(), {}

    def record(identifier, config, parent, change, hypothesis):
        key = json.dumps(config, sort_keys=True)
        seen.add(key)
        try:
            matrix, value = measure(config)
        except TimeoutError as error:
            event(store, state, validation_message(error, "The prediction trial exceeded its time limit."), "error")
            return None
        artifact = f"trials/{identifier}.json"
        write_json(project / artifact, {"id": identifier, "config": config, "parent": parent, "change": change,
                                        "validation": value, "scores_sha256": digest(matrix)})
        feature_names = {item["id"]: item["name"] for item in state.get("ai_features", [])}
        label = config_name(config) + "".join(f" · + AI: {feature_names.get(key, key)}" for key in config.get("features", []))
        row = {"id": identifier, "name": label, "config": config, "parent": parent, "intervention": change,
               "hypothesis": hypothesis, "accuracy": value, "status": "completed", "artifact": artifact}
        state["trials"].append(row)
        scored[identifier] = (config, value, matrix)
        event(store, state, f"{row['name']}: {plan['metric_name']} {value:.3f} on practice data.", trial=identifier)
        return value

    if record("baseline", dict(BASELINE), None, "baseline", "The standard starting point every idea is compared with.") is None:
        raise TimeoutError("The time limit was too short to score the baseline.")
    stats = [{"name": name, "mean": float(np.nanmean(column)) if not np.isnan(column).all() else 0.0,
              "std": float(np.nanstd(column)) if not np.isnan(column).all() else 1.0,
              "min": float(np.nanmin(column)) if not np.isnan(column).all() else 0.0, "missing": float(np.isnan(column).mean())}
             for name, column in zip(names, x[parts["train"]].T)]
    search(store, state, plan, scored, seen, record, deadline, worker, stats)
    trace_path = project / "agent-trace.json"
    write_json(trace_path, state["agent"])

    winner = max(scored, key=lambda identifier: (scored[identifier][1], -list(scored).index(identifier)))
    state["stage"] = "verification"
    event(store, state, f"Locked {state['trials'][[row['id'] for row in state['trials']].index(winner)]['name']} as the winner on practice data.")
    deadline_extension = time.time() + 120
    worker.deadline = max(worker.deadline, deadline_extension)
    replay_validation = worker.scores(scored[winner][0], parts["train"], parts["validation"])
    validation_ok = np.array_equal(replay_validation, scored[winner][2])
    verification = {"winner": winner, "metric": plan["metric"], "validation_reproduced": bool(validation_ok)}
    if winner == "baseline":
        verification.update(status="no-improvement", replayed=bool(validation_ok), test_reproduced=None,
                            reason="No idea beat the baseline on practice data, so the final exam stayed sealed.")
        event(store, state, "No idea beat the baseline. The final exam stays sealed.")
    else:
        event(store, state, "Opening the sealed final exam once for the winner and the baseline.")
        test_winner = worker.scores(scored[winner][0], parts["train"], parts["test"])
        test_base = worker.scores(scored["baseline"][0], parts["train"], parts["test"])
        replay_test = worker.scores(scored[winner][0], parts["train"], parts["test"])
        test_ok = np.array_equal(replay_test, test_winner)
        truth = labels["test"]
        candidate = score(plan["metric"], truth, test_winner, class_ids)
        baseline = score(plan["metric"], truth, test_base, class_ids)
        interval = paired_interval(plan["metric"], truth, test_winner, test_base, class_ids)
        gain = candidate - baseline
        status = ("replay-failed" if not (validation_ok and test_ok) else
                  "verified" if interval and interval[0] > 0 else "worse" if interval and interval[1] < 0 else "inconclusive")
        verification.update(status=status, candidate=candidate, baseline=baseline, gain=gain, interval=interval,
                            test_examples=int(len(truth)), test_reproduced=bool(test_ok), replayed=bool(validation_ok and test_ok))
        write_json(project / "predictions.json", {"test_rows": parts["test"].tolist(), "winner": test_winner.tolist(),
                                                 "baseline": test_base.tolist(), "replay": replay_test.tolist()})
        event(store, state, f"Final exam: {plan['metric_name']} {candidate:.3f} vs {baseline:.3f} for the baseline. "
                            f"Re-run {'matched exactly' if test_ok and validation_ok else 'did NOT match'}.")
    if basket:
        results = []
        for index, source in enumerate(basket["sources"][1:], 1):
            event(store, state, f"Opening the external exam for {source['name']}. The winner is locked.")
            h, rows, metadata = load_table(store, source["dataset"])
            if metadata["sha256"] != source["sha256"]:
                raise ValueError(f"The external source {source['name']} changed after approval.")
            h, rows = harmonize.aligned(h, rows, basket, index)
            features, truth = harmonize.external_matrix(h, rows, plan["target"], classes, names, sources, descriptions)
            predictions = {}
            replays = {}
            for key, config in (("winner", scored[winner][0]), ("baseline", scored["baseline"][0])):
                predictions[key] = worker.scores(config, parts["train"], external_x=features)
                repeat = worker.scores(config, parts["train"], external_x=features)
                replays[key] = np.array_equal(predictions[key], repeat)
            candidate = score(plan["metric"], truth, predictions["winner"], class_ids)
            baseline = score(plan["metric"], truth, predictions["baseline"], class_ids)
            result = {"source": source["name"], "dataset": source["dataset"], "rows": len(truth), "candidate": candidate,
                      "baseline": baseline, "gain": candidate - baseline, "replayed": all(replays.values()),
                      "interval": paired_interval(plan["metric"], truth, predictions["winner"], predictions["baseline"], class_ids),
                      "prediction_hashes": {k: digest(v) for k, v in predictions.items()}, "replays": replays}
            results.append(result)
            event(store, state, f"{source['name']}: {len(truth)} external rows. Both prediction replays "
                  + ("matched." if result["replayed"] else "did not match."))
        verification["external"] = results
        if not all(row["replayed"] for row in results):
            verification.update(status="replay-failed", replayed=False)
    write_json(project / "verification.json", verification)
    state["verification"] = verification
    state["stage"] = "review"
    event(store, state, "Reviewer 2 is checking the whole study before anything enters memory.")
    state["review"] = reviewer.review(state, use_ai=bool(plan.get("ai", {}).get("used")), send=REVIEW_SEND)
    write_json(project / "review.json", state["review"])
    counts = {level: sum(item["severity"] == level for item in state["review"]["rules"]) for level in ("blocker", "major", "minor")}
    event(store, state, f"Reviewer 2 verdict: {state['review']['verdict']} ({counts['blocker']} blocking, {counts['major']} major, "
                        f"{counts['minor']} minor concerns).", "error" if state["review"]["verdict"] == "reject" else "info")
    state["stage"] = "report"
    write_bytes(project / "report.md", report(state).encode())
    artifacts = ["report.md", "plan.json", "verification.json", "agent-trace.json", "review.json", *(row["artifact"] for row in state["trials"])]
    if (project / "predictions.json").exists():
        artifacts.append("predictions.json")
    artifacts += [f"features/{item['id']}.py" for item in state.get("ai_features", [])]
    write_json(project / "manifest.json", {
        "project": state["id"], "artifacts": {name: sha256(project / name) for name in artifacts},
        "provenance": {"files": {}, "python": sys.version.split()[0], "numpy": np.__version__,
                       "dataset_sha256": meta["sha256"], "plan_fingerprint": plan["fingerprint"]},
        "protocol": {"split_seed": SPLIT_SEED, "bootstrap": BOOTSTRAP, "metric": plan["metric"]},
    })
    state["provenance"] = {"files": {}, "python": sys.version.split()[0], "numpy": np.__version__, "workflow_version": None}
    state["status"] = "completed"
    state["finished"] = utc_now()
    event(store, state, "Report and reproducibility manifest saved.")


def report(state):
    plan, verification = state["plan"], state["verification"]
    lines = [f"# {plan['question']}", "", f"Dataset `{plan['filename']}` (SHA-256 `{plan['dataset_sha256'][:16]}…`), "
             f"{plan['rows']} labelled rows. Outcome column `{plan['target']}`. Metric: {plan['metric_name']}.", "",
             f"Plan fingerprint `{plan['fingerprint']}` was fixed before any results.", "",
             *([f"Data source: {plan['source']['provider']} dataset {plan['source']['id']} ({plan['source']['name']}, version "
                f"{plan['source']['version']}), {plan['source']['url']}, licence: {plan['source']['licence']}. "
                + (f"Original source: {plan['source']['original_url']}. " if plan['source'].get('original_url') else "")
                + (f"Cite: {plan['source']['citation']}" if plan['source'].get('citation') else ""), ""] if plan.get("source") else []),
             "## Feasibility", "",
             plan["feasibility"]["message"], ""]
    if plan["leakage"]:
        lines += ["## Leakage warnings", ""] + [f"- `{item['column']}` alone reached AUROC {item['auroc']:.3f} on training rows."
                                               for item in plan["leakage"]] + [""]
    lines += ["## Experiments (practice data)", "", "| Experiment | Configuration | Score |", "|---|---|---|"]
    lines += [f"| {row['id']} | {row['name']} | {row['accuracy']:.4f} |" for row in state["trials"]]
    lines += ["", "## Final exam", ""]
    if verification.get("candidate") is not None:
        low, high = verification["interval"] or (float("nan"), float("nan"))
        lines.append(f"Winner {verification['candidate']:.4f} vs baseline {verification['baseline']:.4f} on {verification['test_examples']} "
                     f"sealed rows (gain {verification['gain']:+.4f}, 95% bootstrap interval {low:+.4f} to {high:+.4f}). "
                     f"Outcome: **{verification['status']}**.")
    else:
        lines.append(verification.get("reason", ""))
    lines += harmonize.report_section(state)
    review = state.get("review")
    if review:
        lines += ["", f"## Reviewer 2: {review['verdict']}", ""] + [f"- [{item['severity']}] {item['message']}" for item in review["rules"]]
        if review["ai"].get("used"):
            lines += (["", "Design commentary below is the model's original interpretation of practice results. Practice scores are measured only on the development source and expressed in the named metric. The verifier completed the external tests listed above. Its table is the record of what was evaluated."] if plan.get("basket") else [])
            lines += ["", review["ai"]["summary"], ""] + [f"- {item}" for item in review["ai"]["concerns"]]
            if review["ai"].get("next_study"):
                lines += ["", f"Suggested next study: {review['ai']['next_study']}"]
    lines += ["", "Validation replay matched: " + str(verification["validation_reproduced"]) + ". Test replay matched: "
              + str(verification.get("test_reproduced")) + ".", "",
              "## Limitations", "", ("External scores apply to the listed sources and confirmed measurements. This study is retrospective." if plan.get("basket")
               else "Single retrospective split of one dataset. Not externally validated.") + " Not for decisions about individual people."]
    return "\n".join(lines) + "\n"
