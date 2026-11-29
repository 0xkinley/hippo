"""Generate grounded scientific question graphs for isolated search."""

from collections import Counter
from decimal import Decimal
import re

from . import ai_gateway, literature_intent


PURPOSE = "Interpret literature search question"
_MAX_QUESTION_LENGTH = 8000
_STRING = {"type": "string", "minLength": 1}
_QUOTE = {"type": "string", "minLength": 1, "maxLength": _MAX_QUESTION_LENGTH}
_VALUE = {"type": ["number", "string", "null"]}
_OPTIONAL_LINK = {"type": ["string", "null"], "minLength": 1}


def _enum(values, *, optional=False):
    return {"type": ["string", "null"] if optional else "string",
            "enum": [*values.split(), None] if optional else values.split()}


def _array(items, limit, minimum=0):
    return {"type": "array", "items": items, "maxItems": limit, "minItems": minimum}


def _object(**fields):
    return {"type": "object", "properties": fields, "required": list(fields)}


_GROUNDING = _array(_QUOTE, 8, 1)
_STATUS = _enum("explicit composed unresolved")
_BINDING = _object(entity_id=_STRING, role=_enum(
    "population intervention comparator exposure outcome condition reference_standard mediator context species "
    "strain sex study_design measurement_method exclusion adjustment"))

# The gateway uses a restricted JSON Schema dialect. Numeric and role validation
# of the assembled native graph stays with the caller's versioned validator.
_SCHEMA = _object(
    entities=_array(_object(id=_STRING, label=_STRING, status=_STATUS, grounding=_GROUNDING,
        type=_enum("population organism cell condition intervention exposure measurement mechanism material "
                   "context study_design assay attribute event unknown")), 40),
    relations=_array(_object(id=_STRING, subject=_STRING, object=_STRING, via=_OPTIONAL_LINK,
        modality=_enum("question researcher_assumption unknown", optional=True),
        direction=_enum("higher lower different unspecified", optional=True), status=_STATUS, grounding=_GROUNDING,
        predicate=_enum("compares_with evaluates associated_with affects uses_reference_standard mediates measured_by "
                        "adjusted_for excludes has_characteristic occurs_in reported_by precedes includes")), 48),
    constraints=_array(_object(id=_STRING, target=_STRING, anchor=_OPTIONAL_LINK, grounding=_GROUNDING,
        value=_VALUE, max={"type": ["number", "null"]}, unit=_OPTIONAL_LINK, kind=_enum("numeric temporal"),
        operator=_enum("eq lt lte gt gte within duration range season before after approximately same_admission")), 24),
    frames=_array(_object(id=_STRING, role_bindings=_array(_BINDING, 48), relations=_array(_STRING, 48),
        intent=_enum("comparison effect association diagnostic mechanism description measurement methods unknown")), 12),
    uncertainties=_array(_object(question=_STRING, grounding=_GROUNDING, targets=_array(_STRING, 48)), 16),
)

_INSTRUCTIONS = (
    "Extract the meaning of the question for literature search. Return only the structured graph. "
    "Use exact quotes from the question as grounding, including sufficient adjacent words to distinguish repeats. "
    "An explicit or unresolved entity label must be a literal phrase in its grounding. A composed label may "
    "combine existing words for a shared head, such as a modifier and a procedure, but never introduce new terms. "
    "Preserve negation. Put each condition, operation, comparator, outcome, and measured quantity in its own entity. "
    "Use frame roles to distinguish alternatives, reference standards, covariates, and outcomes. Each relation's "
    "participants must have roles in the same frame. Attach a numeric bound to the measured entity and a time "
    "window to the endpoint or relationship the words modify. Preserve the unit and operator. Record ambiguous "
    "references or attachments as uncertainty and leave unspecified details unresolved. Leave optional values "
    "null. Use an empty list for an absent category. Do not infer diagnoses, eligibility, mechanisms, effect "
    "direction, clinical advice, or evidence IDs."
)

_FIELDS = {
    "population": ("population", "population"), "comparison": ("comparator", "intervention"),
    "outcomes": ("outcome", "measurement"), "species": ("species", "organism"),
    "strain": ("strain", "attribute"), "sex": ("sex", "attribute"),
}
_NUMBER_WORDS = dict(zip(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen".split(), range(20)))
_TENS = dict(zip("twenty thirty forty fifty sixty seventy eighty ninety".split(), range(20, 100, 10)))
_WORD_NUMBER = re.compile(rf"\b(?:(?P<tens>{'|'.join(_TENS)})(?:[- ](?P<ones>{'|'.join(list(_NUMBER_WORDS)[1:10])}))?"
                          rf"|(?P<single>{'|'.join(_NUMBER_WORDS)}))\b")
_NUMERIC_LITERAL = re.compile(r"(?<![\w.])[-+]?(?:\d+(?:\.\d+)?|\.\d+)(?![\d.])")
_TOKEN = re.compile(r"\w+|[^\w\s]")


def _valid_question(question):
    return isinstance(question, str) and 0 < len(question) <= _MAX_QUESTION_LENGTH and bool(question.strip())


def _span(question, quote):
    start = question.find(quote)
    if not quote.strip() or start < 0 or question.find(quote, start + 1) >= 0:
        raise ValueError("Grounding must quote one unambiguous location in the question.")
    return {"start": start, "end": start + len(quote), "text": quote}


def _phrase(text, phrase):
    return re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", text, flags=re.I)


def _supported_label(entity, quotes):
    if any(_phrase(quote, entity["label"]) for quote in quotes):
        return True
    if entity["status"] != "composed" or len(quotes) < 2:
        return False
    available = Counter(word for quote in quotes for word in _TOKEN.findall(quote.casefold()))
    return Counter(_TOKEN.findall(entity["label"].casefold())) <= available


def _supported_constraint(entry, quotes):
    source = " ".join(quotes).casefold()
    unit = entry.get("unit")
    if unit and not any(form and _phrase(source, form) for form in (unit, unit + "s", unit.removesuffix("s"))):
        return False
    literals = {Decimal(text.group()) for text in _NUMERIC_LITERAL.finditer(source)}
    for match in _WORD_NUMBER.finditer(source):
        if match["single"]:
            literals.add(_NUMBER_WORDS[match["single"]])
        else:
            literals.add(_TENS[match["tens"]] + _NUMBER_WORDS.get(match["ones"], 0))
    for key in ("value", "max"):
        value = entry.get(key)
        if type(value) in (int, float) and Decimal(str(value)) not in literals:
            return False
        if isinstance(value, str) and not _phrase(source, value):
            return False
    return True


def _native(question, draft):
    graph = {"schema_version": "0.1", "original_wording": question, "frames": draft["frames"]}
    for key in ("entities", "relations", "constraints", "uncertainties"):
        graph[key] = []
        for entry in draft[key]:
            quotes = entry["grounding"]
            if key == "entities" and not _supported_label(entry, quotes):
                raise ValueError("Entity label is unsupported by its grounding.")
            if key == "constraints" and not _supported_constraint(entry, quotes):
                raise ValueError("Constraint value or unit is unsupported by its grounding.")
            graph[key].append({**{name: value for name, value in entry.items()
                                  if name != "grounding" and value is not None},
                               "grounding": [_span(question, quote) for quote in quotes]})
    return graph


def _finish(graph, validate, method, model=None):
    try:
        validate(graph, expected_wording=graph["original_wording"])
    except ValueError:
        return {"status": "rejected", "reason": "invalid_graph", "method": method}
    usable = {node["id"] for node in graph["entities"] if node["status"] != "unresolved"}
    linked = {relation["id"]: relation["predicate"] for relation in graph["relations"]
              if relation["status"] != "unresolved" and {relation["subject"], relation["object"]} <= usable}
    complete = bool(graph["frames"]) and not graph["uncertainties"]
    for frame in graph["frames"]:
        roles = {binding["role"] for binding in frame["role_bindings"] if binding["entity_id"] in usable}
        links = {linked[identifier] for identifier in frame.get("relations", []) if identifier in linked}
        if not roles or frame["intent"] == "unknown":
            complete = False
        if frame["intent"] == "comparison" and ("compares_with" not in links or "comparator" not in roles):
            complete = False
        if frame["intent"] in {"diagnostic", "effect", "association", "mechanism"} and not links:
            complete = False
    return {"status": "ready" if complete else "incomplete", "method": method,
            **({"model": model} if model else {}), "graph": graph}


def generate_graph(question, *, validate, send=None, usage=None):
    """Propose a graph via Hippo's governed structured-output boundary.

    The versioned graph validator accepts a graph and `expected_wording`.
    `send` optionally injects the gateway's transport for in-memory replay.
    """
    method = "model"
    if not _valid_question(question):
        return {"status": "rejected", "reason": "invalid_question", "method": method}
    try:
        draft, model = ai_gateway.complete(PURPOSE, [{"class": "user_text", "text": question}],
                                           schema=_SCHEMA, instructions=_INSTRUCTIONS, send=send, usage=usage,
                                           max_output_tokens=4096)
    except (ai_gateway.GatewayRefused, ai_gateway.ProviderContentRefused):
        return {"status": "blocked", "reason": "provider_refused", "method": method}
    except (ai_gateway.ProviderUnavailable, OSError):
        return {"status": "unavailable", "reason": "provider_unavailable", "method": method}
    except ai_gateway.OutputTokenLimit:
        return {"status": "rejected", "reason": "truncated_output", "method": method}
    except ValueError:
        return {"status": "rejected", "reason": "invalid_output", "method": method}
    try:
        graph = _native(question, draft)
    except ValueError:
        return {"status": "rejected", "reason": "invalid_grounding", "method": method}
    return _finish(graph, validate, method, model)


def generate_rule_graph(question, *, validate):
    """Project the existing rule parser into a graph without contacting a provider."""
    method = "rules"
    if not _valid_question(question):
        return {"status": "rejected", "reason": "invalid_question", "method": method}
    parsed = literature_intent.interpret(question)
    fields, warnings = parsed["fields"], list(parsed["uncertainties"])
    exposure_role = "intervention" if fields.get("comparison") else "exposure"
    roles = {"exposure": (exposure_role, exposure_role), **_FIELDS}
    draft = {"entities": [], "relations": [], "constraints": [], "frames": [], "uncertainties": []}
    bindings = []
    for field, (role, kind) in roles.items():
        label = fields.get(field, "")
        if not label:
            continue
        located = _phrase(question, label)
        # This parser does not provide offsets, so ambiguous and noncontiguous
        # labels require the governed extractor or confirmation from the user.
        if not located or len(list(re.finditer(re.escape(located[0]), question))) != 1:
            warnings.append("Review a concept with ambiguous source wording.")
            continue
        draft["entities"].append({"id": field, "label": located[0], "type": kind, "status": "explicit",
                                  "grounding": [located[0]]})
        bindings.append({"entity_id": field, "role": role})
    nodes = {node["id"]: node for node in draft["entities"]}
    relation_pairs = [("exposure", "compares_with", "comparison"), ("exposure", "evaluates", "outcomes")]
    for subject, predicate, object_id in relation_pairs:
        if subject not in nodes or object_id not in nodes:
            continue
        evidence = nodes[subject]["grounding"] + nodes[object_id]["grounding"]
        if len(set(evidence)) != 2:
            warnings.append("Review roles that share the same concept phrase.")
            continue
        draft["relations"].append({"id": predicate, "subject": subject, "predicate": predicate, "object": object_id,
                                   "status": "explicit", "modality": "question", "grounding": evidence})
    if bindings:
        intent = "comparison" if "comparison" in nodes and "exposure" in nodes else "unknown"
        draft["frames"].append({"id": "question", "intent": intent, "role_bindings": bindings,
                                "relations": [relation["id"] for relation in draft["relations"]]})
    if fields.get("time_frame") or re.search(r"\b\d+(?:[.,]\d+)?(?:\s|-)\w", question):
        warnings.append("Review the scope and attachment of time or numeric limits.")
    # Rule outputs are useful grounded anchors. The parser does not validate
    # endpoint grouping, effect direction, or scientific scope.
    warnings.append("Review the rule-based graph before using it as a complete interpretation.")
    draft["uncertainties"] = [{"question": warning, "grounding": [question], "targets": []}
                              for warning in dict.fromkeys(warnings)]
    return _finish(_native(question, draft), validate, method)
