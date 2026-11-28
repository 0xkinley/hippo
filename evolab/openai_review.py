"""Schema-constrained research features and attribution for saved AI records."""

import re

from . import ai_gateway

# Injectable provider for the literature integration tests. Production uses the gateway.
SEND = None


def by(model):
    return f"{model} (AI, check before relying)"


def is_author(label):
    # Existing projects retain the provenance recorded by their original provider.
    return isinstance(label, str) and bool(re.fullmatch(r"[\w.:/-]+ \((?:OpenAI API|AI), check before relying\)", label))


def ask(parts, schema, send=None, *, purpose, instructions="", timeout=90, usage=None, model_tier=None, rejected=None,
        max_output_tokens=2048):
    return ai_gateway.complete(purpose, parts, instructions=instructions, schema=schema, send=send or SEND,
                               timeout=timeout, usage=usage, model_tier=model_tier, rejected=rejected,
                               max_output_tokens=max_output_tokens)
