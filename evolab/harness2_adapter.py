"""Expose EvoLab development runs to the upstream Harness² recursion core."""

import time
from pathlib import Path

from harness2.core.recursion import run_parallel
from harness2.core.proposer import Proposer, Reply
from harness2.core.spec import BenchPrompts, BenchSpec, ChannelSpec, RunView
from harness2.substrate.opencode import OpencodeSubstrate

from .evolution import POLICIES, compare, improvements
from .execution import ExperimentError
from .protocol import DEV_TASKS
from .storage import write_json

REVISION = "6868817518876de8fd170c6a8354daca273b6191"
POLICY_FILE = "systemprompt.md"


class DevelopmentAdapter:
    def __init__(self, runner, root, original, code):
        self.runner = runner
        self.root = root
        self.original = original
        self.code = code
        self.substrate = OpencodeSubstrate()
        channel = ChannelSpec("opencode", "local/deterministic")
        self.spec = BenchSpec(
            name="evolab", runs_root=root, install_mode="workspace_config",
            prompts=BenchPrompts(work="choose a search workflow for classifying handwritten digits"),
            channels={"proposer": channel, "selector": channel},
        )
        self.results = {}
        self.rollouts = []

    def task_prompt(self, task_id):
        return "Choose a workflow that identifies strong classifiers under four candidate trials."

    def task_files(self, task_id):
        return None

    def base_harness(self):
        return self.root / "harnesses" / "base"

    def validate_tree(self, tree):
        if set(tree) - set(self.substrate.surface().always_on) or tree.get(POLICY_FILE, "").strip() not in POLICIES:
            raise ValueError("Set the workflow to one of the registered policies.")

    def execute(self, task_id, harness_dir, run_id):
        start = time.monotonic()
        policy = (harness_dir / POLICY_FILE).read_text().strip() if harness_dir else self.original
        cached = policy in self.results
        if not cached:
            self.results[policy] = compare(self.runner, DEV_TASKS, policy, (), code=self.code)
        directory = self.root / "rollouts" / run_id
        rows = [{"task": row["task"], "validation_accuracy": row["accuracy"]} for row in self.results[policy]]
        write_json(directory / "result.json", {"policy": policy, "development": rows})
        self.rollouts.append({
            "id": run_id, "policy": policy, "cached": cached, "wall_seconds": time.monotonic() - start,
        })
        return directory

    def delivered(self, run_dir):
        return (run_dir / "result.json").is_file()

    def trajectory(self, run_dir, *, obs_trunc):
        return "[ACTION] Run the registered experiment policy\n[OBSERVATION]\n" + self.deliverable_text(run_dir)

    def deliverable_text(self, run_dir):
        return (run_dir / "result.json").read_text()

    def deliverable_files(self, run_dir):
        return {"result.json": self.deliverable_text(run_dir)}


class PolicyProposer(Proposer):
    def __init__(self, adapter):
        super().__init__(adapter.spec.channels["proposer"])
        self.adapter = adapter
        self.alternatives = tuple(policy for policy in POLICIES if policy != adapter.original)

    def call(self, mission, context_dir, label, **kwargs):
        if label.startswith("inv"):
            policy = self.alternatives[0]
        elif label.startswith("dom"):
            policy = self.alternatives[1]
        else:
            development = [
                row for trials in self.adapter.results.values() for row in trials
            ]
            if not set(self.alternatives) <= set(self.adapter.results):
                raise ExperimentError("Harness² development probes did not complete.")
            policy = max(
                self.alternatives,
                key=lambda option: sum(improvements(development, self.adapter.original, option).values()),
            )
        workspace = Path(context_dir) / "harness"
        (workspace / POLICY_FILE).write_text(policy + "\n")
        reply = Reply(label=label, text=f"<notes>Use the {policy} workflow.</notes>",
                      ok=True, attempts=1, workspace=workspace)
        self._calls.append(reply)
        return reply


def run_development(runner, original, workspace, *, code=None):
    started, cpu_started = time.monotonic(), time.process_time()
    adapter = DevelopmentAdapter(runner, workspace, original, code)
    task = "digits-development"
    baseline_directory = adapter.execute(task, None, "base")
    base = RunView("base", "base", baseline_directory, ok=True, delivered=True)
    base_tree = {name: "" for name in adapter.substrate.surface().always_on}
    base_tree[POLICY_FILE] = original + "\n"
    result = run_parallel(
        task, 1, [base], adapter=adapter, prop=PolicyProposer(adapter), work_dir=workspace,
        run_id_of=lambda label: label, base_tree=base_tree, propose_workers=1, rollout_workers=1,
    )
    if not result.ok or any(stage.fell_back for stage in result.stages) or not all(
        view.delivered for view in result.rollouts.values()
    ):
        raise ExperimentError("Harness² candidate recursion did not finish successfully.")
    selected = result.trees[result.finals[0]][POLICY_FILE].strip()
    development = [row for trials in adapter.results.values() for row in trials]
    return selected, development, {
        "revision": REVISION, "recursion": result.to_dict(),
        "cost": {
            "wall_seconds": time.monotonic() - started, "host_python_cpu_seconds": time.process_time() - cpu_started,
            "model_calls": 0, "input_tokens": 0, "output_tokens": 0, "rollouts": adapter.rollouts,
        },
    }
