"""Measure offline Qwen3 question interpretation with a preexisting GGUF and llama.cpp."""

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab import ai_gateway, hsre_graph_generation
from evolab.storage import write_json
from scripts import validate_hsre_question_graph as graph_contract


MODEL = "qwen3:4b-local"
THREADS = 4
CONTEXT_TOKENS = 4096
GENERATION_TOKENS = 1300
TIMEOUT_SECONDS = 90
SEED = 1729
_ENVIRONMENT = {"EVOLAB_AI_PROVIDER": "ollama", "EVOLAB_DEV": "1", "EVOLAB_TRUST_CF_ACCESS": "0",
                "EVOLAB_PLANNER_MODEL": "qwen3:4b"}
_SUBPROCESS_ENVIRONMENT = {"PATH": "/opt/homebrew/bin:/usr/bin:/bin", "LC_ALL": "en_US.UTF-8"}


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def read_questions(path):
    rows = json.loads(path.read_bytes())
    required = {"id", "domain", "question"}
    allowed = required | {"family_id"}
    if (not isinstance(rows, list) or not rows or any(
            not isinstance(row, dict) or not required <= row.keys() <= allowed
            or any(not isinstance(value, str) or not value.strip() for value in row.values()) for row in rows)
            or len({row["id"] for row in rows}) != len(rows)):
        raise ValueError("Use a nonempty question-only packet with distinct IDs and no judgments.")
    return rows


def six_family_slice(rows):
    representatives = {}
    for row in sorted(rows, key=lambda row: hashlib.sha256(row["id"].encode()).hexdigest()):
        representatives.setdefault(row.get("family_id", row["id"]), row)
    surgery = [row for row in representatives.values() if row["domain"] == "surgery"][:4]
    others = [row for row in representatives.values() if row["domain"] != "surgery"][:2]
    if len(surgery) != 4 or len(others) != 2:
        raise ValueError("The six-family slice requires at least four surgery and two other families.")
    return surgery + others


def local_transport(model, executable, folder, backend):
    """Return a gateway transport that starts an offline local process instead of HTTP."""
    layers = "99" if backend == "metal" else "0"

    def send(method, url, request, timeout):
        if method != "POST" or request.get("store") is not False:
            raise ValueError("Expected an ephemeral structured gateway request.")
        question = request["input"]
        if any(token in question for token in ("<|im_start|>", "<|im_end|>", "<think>", "</think>")):
            raise ai_gateway.GatewayRefused("local_template_delimiter")
        schema = request["text"]["format"]["schema"]
        schema_text = json.dumps(schema, separators=(",", ":"))
        prompt = (f"<|im_start|>system\n{request['instructions']}<|im_end|>\n<|im_start|>user\n{question}"
                  f"\nReturn JSON following this schema:\n{schema_text}<|im_end|>\n"
                  "<|im_start|>assistant\n<think>\n\n</think>\n\n")
        input_path, schema_path = folder / "prompt.txt", folder / "schema.json"
        input_path.write_text(prompt, encoding="utf-8")
        schema_path.write_text(json.dumps(schema), encoding="utf-8")
        command = [str(executable), "--offline", "--model", str(model), "--file", str(input_path),
                   "--json-schema-file", str(schema_path), "--no-display-prompt", "--no-conversation", "--no-warmup",
                   "--threads", str(THREADS), "--ctx-size", str(CONTEXT_TOKENS), "--gpu-layers", layers,
                   "--temp", "0", "--seed", str(SEED), "--n-predict", str(GENERATION_TOKENS)]
        if layers == "0":
            command.extend(("--device", "none"))
        try:
            result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                    timeout=min(timeout, TIMEOUT_SECONDS), cwd=folder, env=_SUBPROCESS_ENVIRONMENT)
        except subprocess.TimeoutExpired as error:
            raise OSError("The local model exceeded the offline time limit.") from error
        if result.returncode != 0:
            raise OSError("The local model process could not complete.")
        output = result.stdout.strip().removesuffix(" [end of text]").strip()
        return {"status": "completed", "model": MODEL, "output": [
            {"type": "message", "content": [{"type": "output_text", "text": output}]}]}

    return send


def collect(args):
    questions_hash = digest(args.questions)
    rows = read_questions(args.questions)
    if args.six_family_slice:
        rows = six_family_slice(rows)
    model, executable = args.model.resolve(strict=True), args.executable.resolve(strict=True)
    if not model.is_file() or not executable.is_file() or not os.access(executable, os.X_OK):
        raise ValueError("Choose a local GGUF model and an existing executable file.")
    with model.open("rb") as source:
        if source.read(4) != b"GGUF":
            raise ValueError("The model does not have a GGUF header.")
    model_hash = digest(model)
    if model_hash != args.model_sha256.lower():
        raise ValueError("The local GGUF does not match the specified SHA-256.")
    files = {"runner": Path(__file__), "generator": Path(hsre_graph_generation.__file__),
             "gateway": Path(ai_gateway.__file__), "validator": Path(graph_contract.__file__),
             "schema": graph_contract.SCHEMA, "executable": executable}
    hashes = {name: digest(path) for name, path in files.items()}
    result = {"question_sha256": questions_hash, "planned_ids": [row["id"] for row in rows],
              "model": MODEL, "model_sha256": model_hash, "source_sha256": hashes,
              "backend": args.backend, "threads": THREADS, "context_tokens": CONTEXT_TOKENS,
              "temperature": 0, "seed": SEED, "max_generated_tokens": GENERATION_TOKENS,
              "timeout_seconds": TIMEOUT_SECONDS, "started_at_utc": datetime.now(timezone.utc).isoformat(),
              "observations": []}
    if args.out.exists():
        raise ValueError("Choose a new observations output path.")
    with TemporaryDirectory(prefix="hsre-local-model-") as working, patch.dict(os.environ, _ENVIRONMENT, clear=True):
        send = local_transport(model, executable, Path(working), args.backend)
        for row in rows:
            start = perf_counter()
            model_result = hsre_graph_generation.generate_graph(row["question"], validate=graph_contract.validate_graph,
                                                                 send=send)
            elapsed = round(perf_counter() - start, 3)
            rule_result = hsre_graph_generation.generate_rule_graph(row["question"], validate=graph_contract.validate_graph)
            result["observations"].append({"id": row["id"], "domain": row["domain"], "elapsed_seconds": elapsed,
                                           "model": model_result, "rules": rule_result})
            write_json(args.out, result)
            print(row["id"], row["domain"], model_result["status"], model_result.get("reason", ""), elapsed, flush=True)
    if (digest(args.questions) != questions_hash or digest(model) != model_hash
            or any(digest(path) != hashes[name] for name, path in files.items())):
        raise ValueError("An evaluation input changed during collection.")
    result["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
    write_json(args.out, result)
    print("Sealed local observations", digest(args.out), flush=True)


def simplified(result):
    graph = result.get("graph")
    if not graph:
        return {"entities": [], "relations": [], "constraints": [], "uncertainties": []}
    roles = {}
    for frame in graph["frames"]:
        for binding in frame["role_bindings"]:
            roles.setdefault(binding["entity_id"], set()).add(binding["role"])
    labels = {entity["id"]: entity["label"] for entity in graph["entities"]}
    return {"entities": [{**entity, "roles": sorted(roles.get(entity["id"], set())),
                           "evidence": [span["text"] for span in entity["grounding"]]} for entity in graph["entities"]],
            "relations": graph["relations"], "constraints": [{**bound, "unit": bound.get("unit", ""),
                "anchor": labels.get(bound.get("anchor"), "")} for bound in graph["constraints"]],
            "uncertainties": graph["uncertainties"]}


def score(args):
    from scripts.eval_hsre_interpretation import score_form

    if digest(args.results) != args.seal:
        raise ValueError("Observations do not match the local model seal.")
    observed = json.loads(args.results.read_bytes())
    if (not observed.get("finished_at_utc") or not observed["observations"]
            or [row["id"] for row in observed["observations"]] != observed["planned_ids"]):
        raise ValueError("Finish and seal every planned attempt before opening judgments.")
    if digest(args.questions) != observed["question_sha256"]:
        raise ValueError("The scoring questions differ from the sealed collection inputs.")
    questions = {row["id"]: row for row in read_questions(args.questions)}
    judgments = {row["id"]: row for row in json.loads(args.judgments.read_bytes())}
    groups = {"all": observed["observations"]}
    groups["surgery"] = [row for row in groups["all"] if row["domain"] == "surgery"]
    groups["other"] = [row for row in groups["all"] if row["domain"] != "surgery"]
    summary = {}
    for method in ("model", "rules"):
        summary[method] = {}
        for group, rows in groups.items():
            if not rows:
                continue
            grades = [score_form(questions[row["id"]]["question"], simplified(row[method]), judgments[row["id"]])
                      for row in rows]
            summary[method][group] = {
                "forms": len(rows), "statuses": Counter(row[method]["status"] for row in rows),
                "metrics": {name: sum((grade["counts"][name] for grade in grades), Counter())
                            for name in grades[0]["counts"]},
                "whole_graph_agreement": sum(grade["whole_question_fidelity"] for grade in grades),
                "comparators_separated": sum(grade["comparison_separated"] is True for grade in grades),
                "comparators_expected": sum(grade["comparison_separated"] is not None for grade in grades),
            }
            if method == "model":
                summary[method][group]["attempt_latency_p50_seconds"] = median(row["elapsed_seconds"] for row in rows)
    result = {"observations_sha256": args.seal, "questions_sha256": observed["question_sha256"],
              "judgments_sha256": digest(args.judgments), "metrics": summary}
    if args.out.exists():
        raise ValueError("Choose a new scoring output path.")
    write_json(args.out, result)
    print(json.dumps(result, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(required=True)
    run = sub.add_parser("collect")
    run.set_defaults(handler=collect)
    for option in ("questions", "model", "executable", "out"):
        run.add_argument("--" + option, type=Path, required=True)
    run.add_argument("--model-sha256", required=True)
    run.add_argument("--backend", choices=("cpu", "metal"), default="cpu")
    run.add_argument("--six-family-slice", action="store_true")
    report = sub.add_parser("score")
    report.set_defaults(handler=score)
    for option in ("results", "questions", "judgments", "out"):
        report.add_argument("--" + option, type=Path, required=True)
    report.add_argument("--seal", required=True)
    args = parser.parse_args()
    args.handler(args)


if __name__ == "__main__":
    main()
