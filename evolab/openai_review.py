"""Stateless, schema-constrained OpenAI calls for the Ask and Know research stages."""

import json
import os
import re
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

MODEL = "gpt-4.1-mini"
ENDPOINT = "https://api.openai.com/v1/responses"
ENV_FILE = Path(__file__).resolve().parent.parent / ".env.local"


def by(model):
    return f"{model} (OpenAI API, check before relying)"


def is_author(label):
    return isinstance(label, str) and bool(re.fullmatch(r"[\w.:/-]+ \(OpenAI API, check before relying\)", label))


def _api_key():
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not key and ENV_FILE.is_file():
        # Read just this setting. Never execute an env file or log its contents.
        for line in ENV_FILE.read_text().splitlines():
            match = re.fullmatch(r"\s*(?:export\s+)?OPENAI_API_KEY\s*=\s*(\S+)\s*", line)
            if match:
                key = match[1].strip("'\x22")
                break
    if not key:
        raise ValueError("Configure OPENAI_API_KEY for EvoLab to use the OpenAI API.")
    return key


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("OpenAI redirected the request. No credentials were forwarded.")


def _send(method, url, body, timeout):
    req = Request(url, method=method, data=json.dumps(body).encode(), headers={
        "Authorization": "Bearer " + _api_key(), "Content-Type": "application/json"})
    try:
        with build_opener(_NoRedirect()).open(req, timeout=timeout) as response:
            return json.load(response)
    except HTTPError as error:
        # Provider messages can echo submitted credentials or text. Report only known safe diagnostics.
        details = {401: "Check the configured key.", 403: "Check the key's project, model and Responses permissions.",
                   429: "Check available API credits and rate limits, then retry.",
                   400: "Check the model and structured response schema."}
        hint = details.get(error.code, "Try the request again.")
        if error.code == 429:
            try:
                if json.loads(error.read()).get("error", {}).get("code") == "insufficient_quota":
                    hint = "This API project has insufficient quota. Check its billing and available credits."
            except (ValueError, TypeError, AttributeError):
                pass
        raise ValueError(f"OpenAI returned HTTP {error.code}. {hint}") from None
    except URLError:
        raise OSError("Could not reach the OpenAI API. Check the network and retry.") from None


def _strict_schema(schema):
    # Use the shared strict subset. Callers enforce size, number and scientific constraints after parsing.
    if isinstance(schema, list):
        return [_strict_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    result = {k: _strict_schema(v) for k, v in schema.items()
              if k not in {"minLength", "maxLength", "minimum", "maximum", "maxItems", "minItems"}}
    if result.get("type") == "object":
        result["additionalProperties"] = False
        result["required"] = list(result["properties"])
    return result


def ask(prompt, schema, send=None, timeout=90):
    model = os.environ.get("EVOLAB_OPENAI_MODEL") or MODEL
    body = {"model": model, "input": prompt, "store": False, "text": {"format": {
        "type": "json_schema", "name": "research_record", "strict": True, "schema": _strict_schema(schema)}}}
    response = (send or _send)("POST", ENDPOINT, body, timeout)
    if not isinstance(response, dict) or response.get("status") != "completed":
        raise ValueError("OpenAI did not complete the response. Retry or check the record manually.")
    actual_model = response.get("model")
    if not isinstance(actual_model, str) or not is_author(by(actual_model)):
        raise ValueError("The response did not identify its model.")
    content = [part for item in response.get("output", []) if isinstance(item, dict) and item.get("type") == "message"
               for part in item.get("content", []) if isinstance(part, dict)]
    if any(part.get("type") == "refusal" for part in content):
        raise ValueError("OpenAI declined this request. Check the record manually.")
    texts = [part.get("text") for part in content if part.get("type") == "output_text"]
    if len(texts) != 1 or not isinstance(texts[0], str):
        raise ValueError("OpenAI returned no single structured record.")
    value = json.loads(texts[0])
    if not isinstance(value, dict):
        raise ValueError("OpenAI returned an invalid structured record.")
    return value, actual_model
