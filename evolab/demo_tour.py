"""Create one clearly synthetic onboarding project in the visitor's workspace."""

import base64
import csv
import io
import random

from . import experiment_design, lab_workflow, lifecycle
from .storage import file_lock, utc_now, write_json


QUESTION = "Practice project: how does a fictional exposure affect a generated score?"
OUTCOME = "Practice score"
VISIT = "Day 7"
GROUPS = ("Practice control", "Practice exposure")
SEED = 419
N_PER_GROUP = 8


def _setup(store):
    project = lifecycle.create(store, QUESTION)
    folder = lifecycle.project_dir(store, project["id"])
    arms = [experiment_design._arm(group) for group in GROUPS]
    design = {**dict.fromkeys(experiment_design.TEXT_FIELDS, ""), "title": "Synthetic two-group experiment",
              "question": QUESTION, "species": "mouse", "experimental_unit": "Individual animal",
              "primary_outcome": OUTCOME, "secondary_outcomes": [], "time_points": [VISIT], "arms": arms,
              "layout": "two_group", "strategy": "parallel", "assays": {OUTCOME: "continuous"},
              "n_per_group": N_PER_GROUP, "sample_size_source": "Synthetic onboarding fixture", "power": None,
              "alpha": .05, "pmids": [], "source_records": [],
              "gap": {"endpoint": OUTCOME, "reason": "Synthetic demonstration with no published evidence."},
              "randomisation": "Use a computer-generated allocation sequence before exposure.",
              "by": "EvoLab synthetic demo", "original_by": "EvoLab synthetic demo"}
    version = {"version": 1, "parent": None, "locked_at": utc_now(), "reason": "",
               "design": experiment_design._annotate(design)}
    version["fingerprint"] = experiment_design._hash(version)
    project.update(demo=True, confirmed_at=version["locked_at"], question_by="EvoLab synthetic demo",
                   experiment_design={**experiment_design._initial(), "versions": [version]})
    project["stages"]["ask"] = {"status": "done", "summary": "Practice question for a generated dataset."}
    project["stages"]["design"] = {"status": "done", "summary": "Locked practice groups, measurement and analysis plan."}
    write_json(folder / "project.json", project)
    return project


def _sample():
    sample = io.StringIO(newline="")
    rng = random.Random(SEED)
    writer = csv.writer(sample)
    writer.writerow(("animal_id", "group", "time_point", "data_kind", OUTCOME, "unit"))
    for group_index, group in enumerate(GROUPS):
        for slot in range(N_PER_GROUP):
            baseline = 60
            generated = round(rng.normalvariate(baseline + group_index * 5, 3), 3)
            writer.writerow((f"practice-{group_index}-{slot}", group, VISIT, "synthetic", generated, "score points"))
    return {"filename": "practice-generated.csv", "kind": "continuous",
            "data": base64.b64encode(sample.getvalue().encode("utf-8")).decode("ascii")}


def create(store):
    with file_lock(store.root / "demo-tour.lock", blocking=True):
        project = next((item for item in lifecycle.projects(store) if item.get("demo") is True), None) or _setup(store)
        if not project.get("lab_runs"):
            version = experiment_design.state(store, project["id"])["versions"][-1]
            upload = {"fingerprint": version["fingerprint"], "data_kind": "synthetic", "files": [_sample()]}
            preview = lab_workflow.inspect(store, project, upload)
            acknowledged = [item["id"] for item in preview["issues"] if item["severity"] == "warning"]
            dataset = lab_workflow.confirm(store, project, {**upload, "digest": preview["digest"],
                                                            "acknowledged": acknowledged})
            current = lifecycle.load(store, project["id"])
            lab_workflow.run(store, current, {"fingerprint": version["fingerprint"], "dataset_id": dataset["id"]})
    return {"id": project["id"], "data_kind": "synthetic"}
