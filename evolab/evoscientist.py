"""Use EvoScientist to plan controlled interventions and write estimator code."""

import json
import re
import subprocess
import sys
import time
from dataclasses import asdict
from urllib.parse import urlsplit

from .protocol import BASELINE, SOURCES, neighboring_configs

DEFAULT_MODEL = "qwen3:4b"
DEFAULT_URL = "http://127.0.0.1:11434"


def proposal_prompt():
    choices = [asdict(config) for config, _ in neighboring_configs(BASELINE)]
    evidence = "\n".join(f"- {source['title']} ({source['url']})" for source in SOURCES.values())
    return f"""Propose three controlled interventions to improve validation accuracy on UCI
8 × 8 handwritten digits under a fixed CPU budget. The baseline is nearest
centroid on raw pixels. EvoLab supplies the data, partitions, seeds, and scorer.

Return only a JSON array of exactly three objects. Each object must have
a config copied from the allowed configurations and a rationale string up to
500 characters. Use each config at most once. Write the rationale as a
testable prediction. Output JSON directly without running tools or code.

Sources
{evidence}

Allowed configurations
{json.dumps(choices, indent=2)}
"""


def local_connection(model, url):
    if not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./:-]{0,127}", model):
        raise ValueError("Enter a valid Ollama model name.")
    if not isinstance(url, str):
        raise ValueError("Enter a loopback HTTP URL for Ollama.")
    parsed = urlsplit(url)
    if (
        parsed.scheme != "http" or parsed.hostname not in ("localhost", "127.0.0.1", "::1")
        or parsed.username is not None or parsed.password is not None
        or parsed.path not in ("", "/") or parsed.query or parsed.fragment or not parsed.port
    ):
        raise ValueError("Enter a loopback HTTP URL with a port for Ollama.")
    return {"model": model, "url": url.rstrip("/")}


def generate(connection, objective, count, source, deadline):
    return run_model({**connection, "objective": objective, "count": count, "kind": "hypotheses"}, source, deadline)


def generate_code(connection, objective, source, deadline, repair=None):
    return run_model({**connection, "objective": objective, "kind": "estimator", "repair": repair}, source, deadline)


def run_model(request, source, deadline):
    remaining = deadline - time.time()
    if remaining <= 0:
        raise RuntimeError("The project budget expired before EvoScientist could respond.")
    try:
        process = subprocess.run(
            [sys.executable, "-B", "-s", "-m", "evolab.evoscientist"],
            cwd=source, input=json.dumps({**request, "timeout": remaining}), capture_output=True, text=True,
            env={"LANGSMITH_TRACING": "false", "LANGCHAIN_TRACING_V2": "false"},
            timeout=remaining, check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("EvoScientist exceeded the project wall-clock budget.") from error
    if process.returncode:
        error = process.stderr.strip().splitlines()
        raise RuntimeError(error[-1] if error else "EvoScientist could not complete its request.")
    return json.loads(process.stdout)


def parse_hypotheses(text, count, choices):
    result = json.loads(text)
    if not isinstance(result, dict) or set(result) != {"hypotheses"}:
        raise ValueError("Expected a JSON object containing hypotheses.")
    records = result["hypotheses"]
    if not isinstance(records, list) or len(records) != count:
        raise ValueError(f"Expected exactly {count} live hypotheses.")
    proposals = []
    seen = set()
    for record in records:
        if not isinstance(record, dict) or set(record) != {"intervention", "hypothesis"}:
            raise ValueError("Each hypothesis needs one intervention and a testable prediction.")
        choice, hypothesis = record["intervention"], record["hypothesis"]
        if not isinstance(choice, str) or choice not in choices or choice in seen:
            raise ValueError("Each live hypothesis must use a different allowed intervention.")
        if not isinstance(hypothesis, str) or not 1 <= len(hypothesis.strip()) <= 500:
            raise ValueError("Each live hypothesis needs a prediction of up to 500 characters.")
        seen.add(choice)
        proposals.append({"config": choices[choice], "rationale": hypothesis.strip()})
    return proposals


def model_response(request, role, prompt, schema, parse, max_tokens):
    from importlib.metadata import version

    from EvoScientist import get_chat_model
    from EvoScientist.prompts import EVOSCIENTIST_IDENTITY

    system = EVOSCIENTIST_IDENTITY + f"\nFor this call your only role is {role}. You have no tools."
    model = get_chat_model(
        model=request["model"], provider="ollama", base_url=request["url"],
        client_kwargs={"timeout": request["timeout"], "trust_env": False},
        reasoning=False, temperature=0.1, num_predict=max_tokens, num_ctx=4096,
    )
    start = time.monotonic()
    messages = [("system", system), ("human", prompt)]
    completion = model.bind(format=schema) if schema is not None else model
    model_usage = []
    for attempt in range(1, 3):
        response = completion.invoke(messages)
        metadata = response.response_metadata
        model_usage.append({key: metadata[key] for key in (
            "prompt_eval_count", "prompt_eval_cached_count", "eval_count", "prompt_eval_duration",
            "eval_duration", "load_duration", "total_duration",
        ) if key in metadata})
        text = response.content
        try:
            if not isinstance(text, str):
                raise ValueError("EvoScientist did not return textual JSON.")
            parsed = parse(text)
        except (SyntaxError, ValueError) as error:
            if attempt == 2:
                raise ValueError(f"EvoScientist returned invalid {role} output: {error}") from error
            retry_format = "a fresh JSON object" if schema is not None else "one complete Python module"
            messages.append(("human", f"Return {retry_format} and fix the contract error: {error}"))
        else:
            return {
                "source": "EvoScientist", "version": version("EvoScientist"), "provider": "ollama",
                "model": metadata.get("model") or request["model"],
                "seconds": time.monotonic() - start, "attempts": attempt, "messages": messages,
                "response": text, "model_usage": model_usage, **parsed,
            }


def invoke(request):
    if request.get("kind") == "estimator":
        return invoke_estimator(request)
    count = request["count"]
    choices = {
        f"{change}:{getattr(config, change)}": asdict(config)
        for config, change in neighboring_configs(BASELINE)
    }
    schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["hypotheses"],
        "properties": {
            "hypotheses": {
                "type": "array", "minItems": count, "maxItems": count,
                "items": {
                    "type": "object", "additionalProperties": False,
                    "required": ["intervention", "hypothesis"],
                    "properties": {
                        "intervention": {"type": "string", "enum": list(choices)},
                        "hypothesis": {"type": "string", "minLength": 1, "maxLength": 500},
                    },
                },
            },
        },
    }
    prompt = (
        "EvoLab studies 8 × 8 UCI handwritten digits. Its baseline is nearest centroid "
        "on raw pixel intensities, and it selects by mean validation accuracy over three fixed seeds. "
        f"Project objective: {request['objective']}\n"
        f"Select exactly {count} distinct interventions below. Each changes one baseline setting. "
        "For each, predict how the change will affect validation accuracy and give a brief mechanism. "
        "Return the requested JSON object. Avoid claiming measured results or using external citations.\n"
        + "\n".join(f"- {choice}: {config}" for choice, config in choices.items())
    )
    return model_response(
        request, "hypothesis generation", prompt, schema,
        lambda text: {"proposals": parse_hypotheses(text, count, choices)}, 768,
    )


KERNELS = {
    "pairwise": (
        "a, b",
        "    a_norm = np.sum(a * a, axis=1)[:, None]\n"
        "    b_norm = np.sum(b * b, axis=1)[None, :]\n"
        "    product = a @ b.T\n",
        ("a_norm + b_norm - 2 * product", "np.add(a_norm, b_norm) - np.multiply(2, product)"),
    ),
    "solve": ("x, y, ridge", "", (
        "np.linalg.solve(x.T @ x + ridge * np.eye(x.shape[1]), x.T @ y)",
        "np.linalg.solve(np.matmul(x.T, x) + ridge * np.eye(x.shape[1]), np.matmul(x.T, y))",
    )),
    "vote": ("labels, indices, classes", "    matches = labels[indices, None] == classes\n",
             ("np.sum(matches, axis=1)", "np.count_nonzero(matches, axis=1)")),
}


def parse_estimator(text):
    result = json.loads(text)
    if not isinstance(result, dict) or set(result) != set(KERNELS):
        raise ValueError("Expected implementation choices for pairwise, solve, and vote.")
    functions = []
    for name, (parameters, setup, choices) in KERNELS.items():
        index = result[name]
        if type(index) is not int or not 0 <= index < len(choices):
            raise ValueError(f"Expected a supported implementation choice for {name}.")
        functions.append(f"def {name}({parameters}):\n{setup}    return {choices[index]}")
    code = (
        "import numpy as np\nfrom evolab.protocol import Config\nfrom evolab.worker import train\n\n\n"
        + "\n\n\n".join(functions)
        + "\n\n\ndef fit(x, y, classifier, neighbors, ridge):\n"
        + "    config = Config(classifier=classifier, neighbors=neighbors, ridge=ridge)\n"
        + "    return train(x, y, config, pairwise=pairwise, solve=solve, vote=vote)\n"
    )
    return {"code": code, "kernel_choices": result}


def invoke_estimator(request):
    schema = {
        "type": "object", "required": list(KERNELS), "additionalProperties": False,
        "properties": {name: {"type": "integer", "enum": list(range(len(choices)))}
                       for name, (_, _, choices) in KERNELS.items()},
    }
    options = {name: dict(enumerate(choices)) for name, (_, _, choices) in KERNELS.items()}
    prompt = (
        "Choose one NumPy implementation for each kernel in a digit classifier. "
        "Prefer readable, efficient operations. Return exactly one JSON object with "
        "integer choices for pairwise, solve, and vote. EvoLab will emit the Python.\n"
        + json.dumps(options, indent=2)
    )
    if repair := request.get("repair"):
        prompt += (
            "\nRepair these failures on synthetic data.\n" + "\n".join(repair["failures"])
            + "\nPrior JSON: " + repair["response"]
        )
    return model_response(request, "experiment code generation", prompt, schema, parse_estimator, 256)


if __name__ == "__main__":
    try:
        json.dump(invoke(json.load(sys.stdin)), sys.stdout, allow_nan=False)
    except Exception as error:
        print(f"EvoScientist generation failed: {error}", file=sys.stderr)
        raise SystemExit(1) from error
