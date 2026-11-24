"""Reproducible synthetic four-group lab fixture for integration and copied-workspace checks."""

import base64
import csv
import io
import math
import random
from unittest.mock import patch

from evolab import design_workflow, experiment_design, lifecycle, virtual_mouse
from evolab.storage import utc_now, write_json

OUTCOME = "Ejection fraction"
PCR = "Nppa expression"
BLOT = "Bax protein abundance"
GROUPS = ("Saline", "Doxorubicin", "Stress", "Doxorubicin + stress")
VISITS = ("Baseline", "Week 2", "Week 4")
FACTORS = ((0, 0), (1, 0), (0, 1), (1, 1))
QUESTION = "Synthetic practice project. How do doxorubicin and stress affect cardiac outcomes in mice?"


def prepare(store, n=8, *, summary_statistics=None):
    """Create a locked synthetic demo only in the provided fixture workspace."""
    project = lifecycle.create(store, QUESTION)
    arms = []
    for name, (drug, stress) in zip(GROUPS, FACTORS):
        arm = experiment_design._arm(name, "Doxorubicin" if drug else "", "stress" if stress else "", (drug, stress))
        arm.update(schedule="Synthetic demonstration schedule", cumulative_dose_mg_kg=24 if drug else None)
        arms.append(arm)
    design = {**dict.fromkeys(experiment_design.TEXT_FIELDS, ""),
              "title": "Synthetic cardiac assay analysis", "question": QUESTION, "species": "mouse",
              "strain": "C57BL/6N", "sex": "male", "age": "Adult", "primary_outcome": OUTCOME,
              "reference_control": "Gapdh for qPCR and total protein for western blot",
              "randomisation": "Use a computer-generated allocation sequence before exposure.",
              "blinding": "Synthetic demonstration only", "exclusions": "Document unusable acquisitions",
              "humane_endpoints": "Synthetic demonstration only", "experimental_unit": "Animal",
              "layout": "factorial_2x2", "factorial_contrast": "interaction", "strategy": "factorial",
              "time_points": list(VISITS), "secondary_outcomes": [PCR, BLOT],
              "assays": {OUTCOME: "continuous", PCR: "qpcr", BLOT: "western"},
              "arms": arms, "alpha": 0.05, "n_per_group": n, "power": None, "sample_size_source": "",
              "pmids": [], "source_records": [], "by": "Synthetic integration fixture",
              "original_by": "Synthetic integration fixture", "candidate_id": "synthetic-cardio", "plan_id": "synthetic-cardio",
              "gap": {"endpoint": OUTCOME, "reason": "Synthetic demonstration only", "plan_id": "synthetic-cardio"}}
    if summary_statistics:
        design["summary_statistics"] = summary_statistics
    version = {"version": 1, "parent": None, "locked_at": utc_now(), "reason": "",
               "design": experiment_design._annotate(design)}
    version["fingerprint"] = experiment_design._hash(version)
    project.update(confirmed_at=version["locked_at"], experiment_design={**experiment_design._initial(), "versions": [version]})
    for stage in ("ask", "know", "design", "simulate"):
        project["stages"][stage] = {"status": "done", "summary": "Synthetic practice project setup."}
    write_json(lifecycle.project_dir(store, project["id"]) / "project.json", project)
    return project, version


def freeze(store, project, version, registered_at="2025-01-02T00:00:00+00:00", *, endpoint=OUTCOME):
    """Register one fabricated forecast with a controlled time in the fixture workspace."""
    design = version["design"]
    arm = design["arms"][1]
    requested = design_workflow._arm_query(design, arm, endpoint, 28, arm["cumulative_dose_mg_kg"], arm["coexposure"])
    effect, bounds = (-8., [-18., 0.]) if endpoint == OUTCOME else (0.4, [-1., 2.])
    prediction = {"status": "predicted", "effect": effect, "query": virtual_mouse._context(requested),
                  "prediction_interval": bounds, "studies": []}
    with patch.object(virtual_mouse, "utc_now", return_value=registered_at):
        return virtual_mouse.freeze_prediction(store.root, project["id"], version["fingerprint"], prediction)


def _csv(header, rows):
    writer_buffer = io.StringIO(newline="")
    writer = csv.writer(writer_buffer)
    writer.writerow(header)
    writer.writerows(rows)
    return writer_buffer.getvalue().encode("utf-8")


def raw_files(n=8, *, invalid=False, data_kind="synthetic"):
    """Generate measurements from the fixed seed. Malformed variant plants two failures."""
    rng = random.Random(2481)
    continuous, qpcr, western = [], [], []
    for arm_number, (group, (drug, stress)) in enumerate(zip(GROUPS, FACTORS), 1):
        for subject in range(1, n + 1):
            identifier = f"G{arm_number:02d}-A{subject:03d}"
            metadata = [identifier, group, "male", f"{arm_number}-{(subject-1)//4+1}", f"Block {(subject-1)//4+1}"]
            baseline = 66 + rng.gauss(0, 2.2)
            for fraction, visit in zip((0, .5, 1), VISITS):
                effect = (-8 * drug - 2.7 * stress - 6 * drug * stress) * fraction
                echo = round(baseline + effect + rng.gauss(0, 1.5), 3)
                continuous.append([*metadata, visit, echo, "%"])
            reference_ct = 18.5 + rng.gauss(0, .2)
            delta_ct = 5.1 - drug * .6 - stress * .2 - drug * stress * 1.1 + rng.gauss(0, .35)
            for repeat in range(1, 3):
                qpcr.append([*metadata, VISITS[-1], PCR, round(reference_ct + delta_ct + rng.gauss(0, .05), 3),
                             round(reference_ct + rng.gauss(0, .05), 3), "Gapdh", repeat, "Ct"])
            reference = 900 + rng.gauss(0, 30)
            abundance = math.exp(.2 * drug + .11 * stress + .35 * drug * stress + rng.gauss(0, .09))
            western.append([*metadata, VISITS[-1], BLOT, round(reference * abundance, 3),
                            round(reference, 3), "Total protein", "", "densitometry"])
    if invalid:
        continuous[0][6] = 130
        continuous.append(continuous[1][:])
    core = ["animal_id", "group", "sex", "cage", "block", "time_point"]
    assays = [*core, "outcome", "target", "reference", "reference_name", "replicate", "unit"]
    tables = {"echo": ("continuous", [*core, OUTCOME, "unit"], continuous),
              "qpcr": ("qpcr", assays, qpcr), "western": ("western", assays, western)}
    label = "synthetic" if data_kind == "synthetic" else "fixture"
    return {f"{name}-{label}.csv": (kind, _csv([*header, "data_kind"], ([*row, data_kind] for row in rows)))
            for name, (kind, header, rows) in tables.items()}


def files(n=8, *, invalid=False, data_kind="synthetic"):
    return [{"filename": name, "kind": kind, "data": base64.b64encode(data).decode("ascii")}
            for name, (kind, data) in raw_files(n, invalid=invalid, data_kind=data_kind).items()]
