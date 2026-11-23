"""Build a time-bounded, retrospective cohort from the public eICU demo."""

import csv
import gzip
import math
from collections import defaultdict

import numpy as np

from .storage import sha256

SOURCE_URL = "https://physionet.org/content/eicu-crd-demo/2.0.1/"
TABLES = ("patient", "respiratoryCare", "treatment", "vitalPeriodic", "lab")
CUTOFF = 360
PRIMARY_END = CUTOFF + 12 * 60
PILOT_END = CUTOFF + 48 * 60
VENT_CODE = "pulmonary|ventilation and oxygenation|mechanical ventilation"
VITALS = ("sao2", "respiration", "heartrate", "systemicmean")
LABS = ("ph", "paco2", "bicarbonate")
FEATURES = {
    "summary": ("age", *VITALS),
    "trends": ("age", *VITALS, *(f"{name}_change" for name in VITALS)),
    "documentation": ("monitor_readings", "lab_results"),
    "with_documentation": (
        "age", *VITALS, *(f"{name}_change" for name in VITALS), "monitor_readings", "lab_results",
    ),
    "with_labs": ("age", *VITALS, *(f"{name}_change" for name in VITALS), *LABS),
}


def source_hashes(directory):
    expected = dict(
        (name.removeprefix("./"), digest)
        for digest, name in (line.split() for line in (directory / "SHA256SUMS.txt").read_text().splitlines() if line.strip())
    )
    hashes = {}
    for table in TABLES:
        name = table + ".csv.gz"
        hashes[name] = sha256(directory / name)
        if hashes[name] != expected.get(name):
            raise ValueError(f"PhysioNet checksum mismatch for {name}.")
    return hashes


def rows(directory, table):
    with gzip.open(directory / (table + ".csv.gz"), "rt", newline="") as source:
        yield from csv.DictReader(source)


def age(value):
    return 90 if value == "> 89" else int(value or 0)


def ventilation_records(directory):
    airway = defaultdict(list)
    invasive = set()
    starts = defaultdict(list)
    treatments = defaultdict(list)
    for row in rows(directory, "respiratoryCare"):
        stay = row["patientunitstayid"]
        if row["airwaytype"] in {"Oral ETT", "Nasal ETT", "Tracheostomy"}:
            invasive.add(stay)
            airway[stay].append(int(row["respcarestatusoffset"]))
        for field in ("ventstartoffset", "priorventstartoffset"):
            if row[field]:
                starts[stay].append(int(row[field]))
    for row in rows(directory, "treatment"):
        code = row["treatmentstring"]
        if code == VENT_CODE or code.startswith(VENT_CODE + "|"):
            treatments[row["patientunitstayid"]].append(int(row["treatmentoffset"]))
    return airway, invasive, starts, treatments


def cohort(directory):
    records = list(rows(directory, "patient"))
    airway, invasive, starts, treatments = ventilation_records(directory)
    users = set()
    eligible = []
    primary_events = 0
    for row in sorted(records, key=lambda record: int(record["patientunitstayid"])):
        stay, patient = row["patientunitstayid"], row["uniquepid"]
        if (
            not patient or patient in users or not row["hospitalid"]
            or row["unitvisitnumber"] != "1" or row["unitstaytype"] != "admit" or age(row["age"]) < 18
        ):
            continue
        users.add(patient)
        discharge = int(row["unitdischargeoffset"])
        if not CUTOFF < discharge:
            continue
        clinical = sorted(offset for offset in starts.get(stay, []) if offset <= discharge)
        coded = sorted(offset for offset in treatments.get(stay, []) if offset <= discharge)
        evidence = clinical + coded + airway.get(stay, [])
        if any(offset <= CUTOFF for offset in evidence):
            continue
        primary_events += int(stay in invasive and bool(clinical) and clinical[0] <= PRIMARY_END)
        eligible.append({
            "stay": stay, "site": row["hospitalid"], "age": age(row["age"]),
            "label": int(bool(coded) and coded[0] <= PILOT_END),
        })
    return eligible, {
        "source_stays": len(records),
        "released_site_codes": len({row["hospitalid"] for row in records if row["hospitalid"]}),
        "eligible_stays": len(eligible),
        "primary_events": primary_events,
        "proxy_events": sum(row["label"] for row in eligible),
    }


def feature_rows(directory, eligible):
    ids = {row["stay"] for row in eligible}
    vitals = defaultdict(lambda: defaultdict(list))
    labs = defaultdict(lambda: defaultdict(list))
    lab_counts = defaultdict(int)
    for row in rows(directory, "vitalPeriodic"):
        stay = row["patientunitstayid"]
        offset = int(row["observationoffset"])
        if stay in ids and 0 <= offset < CUTOFF:
            for name in VITALS:
                if row[name]:
                    value = float(row[name])
                    if math.isfinite(value):
                        vitals[stay][name].append((offset, value))
    for row in rows(directory, "lab"):
        stay = row["patientunitstayid"]
        if stay not in ids or not row["labresult"] or not row["labresultrevisedoffset"]:
            continue
        observed, revised = int(row["labresultoffset"]), int(row["labresultrevisedoffset"])
        if 0 <= observed <= revised < CUTOFF:
            value = float(row["labresult"])
            if math.isfinite(value):
                lab_counts[stay] += 1
                name = row["labname"].strip().lower()
                if name in LABS:
                    labs[stay][name].append(value)
    result = []
    for row in eligible:
        stay = row["stay"]
        values = {"age": row["age"], "lab_results": lab_counts[stay]}
        observed_minutes = set()
        for name in VITALS:
            measured = sorted(vitals[stay][name])
            observed_minutes.update(offset for offset, _ in measured)
            values[name] = sum(value for _, value in measured) / len(measured) if measured else None
            early = [value for offset, value in measured if offset < CUTOFF // 2]
            late = [value for offset, value in measured if offset >= CUTOFF // 2]
            values[name + "_change"] = sum(late) / len(late) - sum(early) / len(early) if early and late else None
        values["monitor_readings"] = len(observed_minutes)
        for name in LABS:
            measured = labs[stay][name]
            values[name] = sum(measured) / len(measured) if measured else None
        result.append(values)
    return result


def split_by_site(eligible):
    """Allocate outcome-bearing and other pseudonymous site codes separately."""
    all_sites = {row["site"] for row in eligible}
    event_sites = {row["site"] for row in eligible if row["label"]}
    rng = np.random.default_rng(17)
    splits = {name: set() for name in ("train", "validation", "test")}
    for sites in (event_sites, all_sites - event_sites):
        sequence = rng.permutation(sorted(sites)).tolist()
        count = len(sequence) // 4
        splits["test"].update(sequence[:count])
        splits["validation"].update(sequence[count:2 * count])
        splits["train"].update(sequence[2 * count:])
    return {
        name: np.asarray([i for i, row in enumerate(eligible) if row["site"] in sites], dtype=int)
        for name, sites in splits.items()
    }
