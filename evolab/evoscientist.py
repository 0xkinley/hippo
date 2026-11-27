"""Use EvoScientist to plan controlled interventions and write estimator code."""

import json
import re
import os
import time
from contextlib import nullcontext
from dataclasses import asdict
from urllib.parse import urlsplit

from . import ai_gateway
from .protocol import BASELINE, SOURCES, neighboring_configs

DEFAULT_MODEL = "qwen3:4b"
DEFAULT_URL = "http://127.0.0.1:11434"


def proposal_prompt():
    choices = [asdict(config) for config, _ in neighboring_configs(BASELINE)]
    evidence = "\n".join(f"- {source['title']} ({source['url']})" for source in SOURCES.values())
    return f"""Propose three controlled interventions to improve validation accuracy on UCI
8 × 8 handwritten digits with a fixed amount of CPU time. The baseline is nearest
centroid on raw pixels. hippo supplies the data, partitions, seeds, and scorer.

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


def require_developer():
    if os.getenv("EVOLAB_DEV") != "1" or os.getenv("EVOLAB_TRUST_CF_ACCESS") == "1":
        raise ValueError("This adapter is restricted to developer workspaces.")


def run_model(request, source, deadline):
    remaining = deadline - time.time()
    if remaining <= 0:
        raise RuntimeError("The project budget expired before EvoScientist could respond.")
    require_developer()
    configured = ai_gateway.status()
    if (not configured["available"] or configured.get("provider") != "ollama"
            or request["model"] != configured["model"] or
            request["url"] != os.getenv("EVOLAB_OLLAMA_URL", DEFAULT_URL).rstrip("/")):
        raise ValueError("Select the developer provider, model and endpoint configured for this workspace.")
    # The CLI supplies the same trusted project layout as the dashboard.
    project = source.parent
    local = nullcontext()
    if ai_gateway.current_scope() is None:
        if project.parent.name == "projects" and re.fullmatch(r"[a-f0-9]{12}", project.name):
            local = ai_gateway.scope(project.parent.parent, project.name, "local", project_kind="projects")
        else:
            # Explicit developer benchmark/profiling jobs may use arbitrary output directories.
            local = ai_gateway.scope(project, user="local")
    with local:
        return invoke({**request, "timeout": remaining})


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

    from EvoScientist.prompts import EVOSCIENTIST_IDENTITY

    start = time.monotonic()
    instructions = EVOSCIENTIST_IDENTITY + f"\nFor this call your role is {role}.\n" + prompt
    parts = [{"class": "user_text", "text": request["objective"]}]
    usage = {}
    data, model = ai_gateway.complete(role, parts, schema=schema, instructions=instructions, timeout=request["timeout"],
                                      max_output_tokens=max_tokens, usage=usage)
    text = json.dumps(data)
    return {"source": "EvoScientist", "version": version("EvoScientist"), "provider": "ollama", "model": model,
            "seconds": time.monotonic() - start, "attempts": 1, "response": text, "model_usage": [usage], **parse(text)}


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
        "hippo studies 8 × 8 UCI handwritten digits. Its baseline is nearest centroid "
        "on raw pixel intensities, and it selects by mean validation accuracy over three fixed seeds. "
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
        "integer choices for pairwise, solve, and vote. hippo will emit the Python.\n"
        + json.dumps(options, indent=2)
    )
    if repair := request.get("repair"):
        prior_choices = parse_estimator(repair["response"])["kernel_choices"]
        prompt += "\nThe following choices failed the synthetic contract checks. Revise them.\n" + json.dumps(prior_choices)
    return model_response(request, "experiment code generation", prompt, schema, parse_estimator, 256)
