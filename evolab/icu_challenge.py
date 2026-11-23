"""Prepare a fixed landmark cohort from the public PhysioNet 2019 challenge."""

import csv
import hashlib
import io
import json
import math
import re
import zipfile
from pathlib import PurePosixPath
from statistics import mean

import numpy as np

SOURCE = "https://physionet.org/content/challenge-2019/1.0.0/"
LANDMARK = 6
HORIZON = 48
LIMIT = 2500
VITALS = {"sao2": "O2Sat", "respiration": "Resp", "heartrate": "HR", "systemicmean": "MAP"}
LABS = {"ph": "pH", "paco2": "PaCO2", "bicarbonate": "HCO3"}
SUMMARIES = ("age", *VITALS)
TRENDS = (*SUMMARIES, *(key + "_change" for key in VITALS))
COUNTS = ("monitor_readings", "lab_results")
FEATURES = {
    "summary": SUMMARIES,
    "trends": TRENDS,
    "with_labs": (*TRENDS, *LABS),
    "documentation": COUNTS,
    "summary_with_labs": (*SUMMARIES, *LABS),
    "with_documentation": (*TRENDS, *COUNTS),
    "summary_with_documentation": (*SUMMARIES, *COUNTS),
}


def name_order(name):
    return hashlib.sha256(("evolab-icu-v1/" + name).encode()).digest()


def read_cohort(path, cohort):
    patients = []
    features = []
    prefix = f"challenge-2019/1.0.0/training/training_set{cohort}/"
    with zipfile.ZipFile(path) as archive:
        files = {}
        for item in archive.infolist():
            name = PurePosixPath(item.filename).name
            if re.fullmatch(r"p\d{6}\.psv", name):
                if name in files or item.file_size > 512 * 1024:
                    raise ValueError("Unexpected patient entry in the PhysioNet archive.")
                files[name] = item
        if len(files) < LIMIT:
            raise ValueError(f"PhysioNet cohort {cohort} requires at least {LIMIT} patient files.")
        checksums = None
        if "source-manifest.json" in archive.namelist():
            if archive.getinfo("source-manifest.json").file_size > 512 * 1024:
                raise ValueError("The PhysioNet source manifest is too large.")
            metadata = json.loads(archive.read("source-manifest.json"))
            if metadata["source"] != "https://physionet-open.s3.amazonaws.com/" + prefix:
                raise ValueError("The archive source does not match the attached cohort.")
            checksums = metadata["etag"]
        for name in sorted(files, key=lambda filename: name_order(prefix + filename))[:LIMIT]:
            raw = archive.read(files[name])
            if checksums is not None and hashlib.md5(raw, usedforsecurity=False).hexdigest() != checksums.get(name):
                raise ValueError(f"PhysioNet source checksum mismatch in cohort {cohort}.")
            rows = list(csv.DictReader(io.StringIO(raw.decode()), delimiter="|"))
            result = patient_record(rows)
            if result:
                predictors, label = result
                patients.append({"site": name, "label": label})
                features.append(predictors)
    return patients, features


def patient_record(rows):
    if len(rows) <= LANDMARK:
        return None
    observed = rows[:LANDMARK]
    age = float(observed[0]["Age"])
    if not math.isfinite(age) or age < 18 or any(int(float(row["SepsisLabel"])) for row in observed):
        return None
    features = {"age": min(90, age)}
    monitor = 0
    for key, field in VITALS.items():
        values = [float(row[field]) for row in observed]
        early = [value for value in values[:3] if math.isfinite(value)]
        late = [value for value in values[3:] if math.isfinite(value)]
        features[key] = mean(early + late) if early or late else None
        features[key + "_change"] = mean(late) - mean(early) if early and late else None
        monitor += len(early) + len(late)
    for key, field in LABS.items():
        values = [float(row[field]) for row in observed]
        available = [value for value in values if math.isfinite(value)]
        features[key] = mean(available) if available else None
    fields = tuple(observed[0])[8:34]
    features["monitor_readings"] = monitor
    features["lab_results"] = sum(math.isfinite(float(row[field])) for row in observed for field in fields)
    label = int(any(int(float(row["SepsisLabel"])) for row in rows[LANDMARK:LANDMARK + HORIZON]))
    return features, label


def development_split(patients):
    order = sorted(range(len(patients)), key=lambda idx: name_order(patients[idx]["site"]))
    count = len(order) // 4
    return {"train": np.asarray(order[count:]), "validation": np.asarray(order[:count])}
