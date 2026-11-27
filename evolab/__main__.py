"""Run and audit hippo projects from a terminal."""

import argparse
import json
import os
import sys
import time
from pathlib import Path

from . import ai_display
from .evoscientist import DEFAULT_MODEL, DEFAULT_URL, local_connection
from .execution import Runner, identical
from .protocol import Config
from .research import create_project, read_estimator, run_project
from .storage import Store, read_json, research_package, sha256, write_bytes, write_json


class CommandParser(argparse.ArgumentParser):
    def error(self, message):
        super().error(ai_display.text(message.replace("--ollama-url", "--ai-url")))


def report_path(project, identities):
    """Keep an older signed report intact when presenting its researcher-facing copy."""
    path = project / "report.md"
    if path.is_file():
        from .export_files import document_text, read_regular

        original = read_regular(path).decode()
        visible = document_text(original, identities)
        if visible != original:
            path = project / "report-for-researcher.md"
            write_bytes(path, visible.encode())
    return str(path)


def audit(store, project_id, replay, inputs=None):
    project = store.project_dir(project_id)
    state = store.load(project_id)
    manifest = read_json(project / "manifest.json")
    checks = {f"snapshot/{name}": digest for name, digest in manifest["provenance"]["files"].items()}
    checks.update(manifest["artifacts"])
    for name, digest in checks.items():
        path = (project / name).resolve()
        if not path.is_relative_to(project) or not path.is_file() or sha256(path) != digest:
            raise ValueError(f"Artifact failed verification: {name}")
    if replay:
        if state.get("kind") == "icu-memory":
            from .icu_transfer import replay as replay_comparison

            replay_comparison(project, state, inputs or store.root / "icu-memory-inputs")
            print(f"Verified {len(checks)} artifact hashes and all three ICU test score sets.")
            return
        if state.get("kind") == "icu":
            from .icu import replay as replay_icu

            replay_icu(project, state, inputs or store.root / "icu-inputs")
            print(f"Verified {len(checks)} artifact hashes and both ICU test score sets.")
            return
        evidence = read_json(project / "verification.json")
        if "test_runs" not in evidence:
            raise ValueError("This project has no recorded test predictions to replay.")
        runner = Runner(project / "snapshot", state["executor"], time.time() + 45,
                        image=manifest["provenance"].get("worker_image"),
                        evaluation_order=manifest["provenance"].get("evaluation_order"))
        for role in ("baseline", "candidate"):
            recorded = evidence["test_runs"][role]
            request = recorded["request"]
            code = read_estimator(project, state["code_generation"]) if "code_sha256" in request else None
            rerun = runner.measure(Config(**request["config"]), request["task"], request["split"],
                                   request["seeds"], code=code)
            if not identical(recorded, rerun):
                raise ValueError(f"Test predictions changed for the {role}.")
    print(f"Verified {len(checks)} artifact hashes" + (" and both test prediction sets." if replay else "."))


def main():
    parser = CommandParser(prog="hippo", description=__doc__)
    parser.add_argument("--root", type=Path,
                        default=Path(os.environ.get("EVOLAB_ROOT") or os.environ.get("EVOLAB_HOME", ".evolab")))
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="Create and run a digits research project")
    run.add_argument("--title", default="Handwritten digit classification")
    run.add_argument("--objective", default="Improve classifier accuracy on the held-out handwritten digits.")
    run.add_argument("--candidates", type=int, default=16)
    run.add_argument("--seconds", type=int, default=120)
    run.add_argument("--executor", choices=("local", "docker"), default="local")
    run.add_argument("--skip-evolution", action="store_true")
    run.add_argument("--harness2", action="store_true", help="Use upstream Harness² for the development probes")
    run.add_argument("--generate-code", action="store_true", help="Generate Python with AI for Docker experiments")
    proposals = run.add_mutually_exclusive_group()
    proposals.add_argument("--proposals", type=Path, help="JSON list of structured baseline interventions")
    proposals.add_argument("--ai-hypotheses", dest="evoscientist", nargs="?", const=DEFAULT_MODEL, metavar="MODEL",
                           help="Generate live hypotheses with the configured AI service")
    proposals.add_argument("--evoscientist", nargs="?", const=DEFAULT_MODEL, help=argparse.SUPPRESS)
    resume = commands.add_parser("resume", help="Continue a checkpointed project")
    resume.add_argument("project")
    serve = commands.add_parser("serve", help="Open the local HTTP dashboard")
    serve.add_argument("--port", type=int, default=8765, choices=range(1, 65536), metavar="PORT")
    commands.add_parser("export-feedback", help="Export locally saved pilot feedback as JSON")
    icu = commands.add_parser("run-icu", help="Run the exploratory eICU demo study in Docker")
    icu.add_argument("--inputs", type=Path, required=True, help="Directory containing the verified eICU demo CSVs")
    commands.add_parser("list", help="List stored research projects")
    check = commands.add_parser("audit", help="Verify a project's artifact hashes")
    check.add_argument("project")
    check.add_argument("--replay", action="store_true")
    check.add_argument("--inputs", type=Path, help="Source data directory for an ICU replay")
    bundle = commands.add_parser("package", help="Export a complete research package")
    bundle.add_argument("project")
    bundle.add_argument("output", type=Path)
    commands.add_parser("hypothesis-prompt", help="Print a structured research proposal prompt")
    harness = commands.add_parser("harness2-development", help="Replay upstream Harness² development probes")
    harness.add_argument("project")
    harness.add_argument("--output", type=Path, required=True)
    compare = commands.add_parser("compare-workflows", help="Compare frozen workflows on unseen ML tasks")
    compare.add_argument("--inputs", type=Path, required=True)
    compare.add_argument("--output", type=Path, required=True)
    compare.add_argument("--original", default="ordered-v1")
    compare.add_argument("--optimized", required=True)
    compare.add_argument("--model", default=DEFAULT_MODEL)
    comparison_audit = commands.add_parser("audit-comparison", help="Verify workflow comparison artifacts")
    comparison_audit.add_argument("output", type=Path)
    comparison_audit.add_argument("--replay", action="store_true")
    profile = commands.add_parser("profile-comparison", help="Profile a completed Harness² comparison")
    profile.add_argument("output", type=Path)
    for command in (run, compare, profile):
        command.add_argument("--ai-url", default=DEFAULT_URL, help="Loopback URL for the developer AI service")
        command.add_argument("--ollama-url", dest="ai_url", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    commands.add_parser("workflows", help="Show the active research workflow and its history")
    activate = commands.add_parser("activate", help="Select an existing workflow version")
    activate.add_argument("version")
    argv = sys.argv[1:]
    index = 2 if argv[:1] == ["--root"] else int(bool(argv and argv[0].startswith("--root=")))
    if argv[index:index + 1] == ["evoscientist-prompt"]:
        argv[index] = "hypothesis-prompt"
    args = parser.parse_args(argv)
    store = Store(args.root)
    models = {model for field in ("model", "evoscientist") if (model := getattr(args, field, None))}
    try:
        if args.command == "run-icu":
            from .icu import run

            result = run(store, args.inputs)
            print(f"ICU project {result['id']} · {result['status']}")
            print(store.project_dir(result["id"]) / "report.md")
            return 0
        elif args.command in ("run", "resume"):
            if args.command == "run":
                state = create_project(store, {
                    "title": args.title, "objective": args.objective, "candidates": args.candidates,
                    "seconds": args.seconds, "executor": args.executor, "evolve": not args.skip_evolution,
                    "proposals": read_json(args.proposals) if args.proposals else [], "harness2": args.harness2,
                    "evoscientist": {"model": args.evoscientist, "url": args.ai_url} if args.evoscientist else None,
                    "generate_code": args.generate_code,
                })
                print(f"Project {state['id']}", flush=True)
                project = state["id"]
            else:
                project = args.project
                saved = store.load(project)
                models.update(ai_display.identities(saved))
                if saved.get("kind") in ("icu", "icu-memory"):
                    raise ValueError("Use run-icu to start a fresh ICU pilot.")
            state = run_project(store, project)
            models.update(ai_display.identities(state))
            result = ai_display.project({
                "status": state["status"], "hypothesis_generation": state.get("hypothesis_generation"),
                "code_generation": state.get("code_generation"),
                "verification": state["verification"], "workflow": state["workflow"],
                "last_event": state["events"][-1]["message"],
            }, identities=models)
            result["hypotheses"] = result.pop("hypothesis_generation")
            for field in ("hypotheses", "code_generation"):
                if result[field] and state.get("hypothesis_generation" if field == "hypotheses" else field, {}).get("source") == "EvoScientist":
                    result[field]["source"] = "Hippo"
                    result[field].pop("version", None)
            result["report"] = report_path(store.project_dir(project), models)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0 if state["status"] == "completed" else 1
        if args.command == "serve":
            from .server import serve as dashboard
            dashboard(store, args.port)
        elif args.command == "export-feedback":
            from .hosting import export_feedback

            print(json.dumps(export_feedback(store.root), ensure_ascii=False, indent=2))
        elif args.command == "list":
            for state in store.list():
                print(state["id"], state["status"], state["title"])
        elif args.command == "audit":
            audit(store, args.project, args.replay, args.inputs)
        elif args.command == "package":
            if args.output.exists():
                raise ValueError("Choose an output path that does not already exist.")
            write_bytes(args.output, research_package(store.project_dir(args.project)))
            print(args.output.resolve())
        elif args.command == "hypothesis-prompt":
            from .evoscientist import proposal_prompt
            print(proposal_prompt(), end="")
        elif args.command == "harness2-development":
            from .harness2_adapter import run_development
            project = store.project_dir(args.project)
            state = store.load(args.project)
            runner = Runner(project / "snapshot", state["executor"], time.time() + 120)
            args.output.mkdir(parents=True, exist_ok=False)
            selected, development, trace = run_development(
                runner, state["provenance"]["workflow_policy"], args.output,
            )
            path = args.output / "comparison.json"
            write_json(path, {"candidate": selected, "development": development, **trace})
            print(f"Harness² selected {selected}. Development evidence saved to {path.resolve()}.")
        elif args.command == "compare-workflows":
            from .comparison import benchmark
            result = benchmark(store, args.inputs, args.output, args.original, args.optimized,
                               local_connection(args.model, args.ai_url))
            summary = ai_display.project({
                "tasks": result["tasks"], "mean_difference": result["mean_difference"],
                "passed_workflow_gate": result["passed_workflow_gate"],
            }, identities=models)
            summary["report"] = str(args.output.resolve() / "report.md")
            print(json.dumps(summary, ensure_ascii=False, indent=2))
        elif args.command == "audit-comparison":
            from .comparison import audit_benchmark
            count = audit_benchmark(args.output, args.replay)
            print(f"Verified {count} artifact hashes" + (" and all comparison test predictions." if args.replay else "."))
        elif args.command == "profile-comparison":
            from .profiling import profile_comparison
            profile = profile_comparison(args.output, args.ai_url)
            summary = {"same_estimator": profile["shared_generation"]["same_code_sha256"],
                       "report": str(args.output.resolve() / "report.md")}
            print(json.dumps(summary, ensure_ascii=False, indent=2))
        else:
            registry = store.activate(args.version) if args.command == "activate" else store.registry()
            print(json.dumps(ai_display.project({key: registry[key] for key in ("active", "versions", "history")}),
                             ensure_ascii=False, indent=2))
    except ModuleNotFoundError as error:
        if error.name == "harness2":
            parser.exit(1, "Install Harness² from requirements-harness2.txt first.\n")
        raise
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"{ai_display.text(str(error), identities=models)}\n")
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
