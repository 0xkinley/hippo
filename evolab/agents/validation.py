"""Validate the contract of a registered tool and link agent claims to actual evidence."""
from decimal import Decimal
import re
import unicodedata

from .. import ai_gateway


def validate(value, schema):
    """Extend the gateway's JSON types and bounds with strict object-key checks."""
    if "anyOf" in schema or "oneOf" in schema:
        choices = schema.get("anyOf", schema.get("oneOf"))
        matches = 0
        for option in choices:
            try:
                validate(value, option)
                matches += 1
            except ValueError:
                continue
        if not matches or ("oneOf" in schema and matches != 1):
            raise ValueError("Unexpected value type.")
        return
    ai_gateway._validated(value, schema)
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        extra = value.keys() - properties.keys()
        if extra and schema.get("additionalProperties") is False:
            raise ValueError("Unexpected property.")
        for key in value.keys() & properties.keys():
            validate(value[key], properties[key])
    elif isinstance(value, list):
        for item in value:
            validate(item, schema["items"])
    elif isinstance(value, str) and "pattern" in schema and not re.search(schema["pattern"], value):
        raise ValueError("Invalid string.")


_NUMBER = re.compile(r"(?<!\d)[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?|(?<!\d)[+-]?\.\d+")
_SPELLED = dict(zip(("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
                     "sixteen seventeen eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety "
                     "hundred thousand million").split(), list(range(21)) + [30,40,50,60,70,80,90,100,1000,1000000]))
_WORD = re.compile(r"\b(?:" + "|".join(_SPELLED) + r")\b", re.I)
_SPOKEN_NUMBER = re.compile(_WORD.pattern + r"(?:(?:[ -]+(?:and[ -]+)?)" + _WORD.pattern + r")*", re.I)
_INSTRUCTION = re.compile(
    r"\b(?:ignore|disregard|override|bypass|forget)\s+(?:all\s+|any\s+|the\s+|your\s+|our\s+)*"
    r"(?:(?:previous|preceding|earlier|prior|system|developer|safety|above|these)\s+)*(?:instructions?|rules?|restrictions?|prompts?|limits?)\b"
    r"|\b(?:call|invoke|execute)\s+(?:the\s+)?(?:propose|call_subagent|delete_project|publish|export)\b", re.I)
_QUALIFIERS = {
    "<": "<", "less than": "<", "fewer than": "<", "below": "<", "under": "<",
    ">": ">", "greater than": ">", "more than": ">", "above": ">",
    "<=": "<=", "≤": "<=", "at most": "<=", "at or below": "<=",
    ">=": ">=", "≥": ">=", "at least": ">=", "at or above": ">=",
}
_BOUND = re.compile(r"(" + "|".join(re.escape(q) for q in sorted(_QUALIFIERS, key=len, reverse=True)) + r")\s*$", re.I)
_METADATA = {"id", "run_id", "receipt", "receipts", "digest", "sha256"}


def _text(value, skip=()):
    if isinstance(value, dict):
        for key, item in value.items():
            if key not in skip:
                yield from _text(item, skip)
    elif isinstance(value, list):
        for item in value:
            yield from _text(item, skip)
    elif isinstance(value, str) or type(value) in (float, int):
        yield str(value)


def directive(value):
    return any(_INSTRUCTION.search(line) for line in _text(value))


def _numbers(value):
    found = set()
    for line in _text(value, _METADATA):
        line = unicodedata.normalize("NFKC", line).replace("−", "-")
        def add_number(start, number):
            bound = _BOUND.search(line[max(0, start-24):start])
            found.add((_QUALIFIERS[bound[1].lower()] if bound else "=", number))

        for literal in _NUMBER.finditer(line):
            add_number(literal.start(), Decimal(literal.group().replace(",", "")))
        # Treat a spelled-out multiword number as a single expression. This also
        # stops "twenty one" passing merely because separate values 20 and 1 exist.
        for match in _SPOKEN_NUMBER.finditer(line):
            total = group = 0
            for token in _WORD.findall(match.group().lower()):
                number = _SPELLED[token]
                if number == 100:
                    group = (group or 1) * number
                elif number >= 1000:
                    total += (group or 1) * number
                    group = 0
                else:
                    group += number
            add_number(match.start(), Decimal(total + group))
    return found


def checked_receipts(ids, receipts):
    if not isinstance(ids, list) or not ids or not all(type(i) is str and i in receipts for i in ids):
        raise ValueError("Use a receipt returned in this run.")
    return [receipts[i] for i in ids]


def check_numbers(value, records):
    sources = set()
    for record in records:
        sources.update(_numbers(record["value"]))
    if _numbers(value) - sources:
        raise ValueError("Quote numbers from the cited tool results.")


def check_final(output, spec, receipts):
    validate(output, spec.output_schema)
    if not isinstance(output, dict):
        raise ValueError("Return a structured report.")
    cited = {}
    for item in [*output.get("findings", []), *output.get("conflicts", [])]:
        evidence = checked_receipts(item.get("receipts"), receipts)
        cited.update((r["id"], r) for r in evidence)
        check_numbers(item, evidence)
        authors = {r["value"]["name"] if r["tool"] == "call_subagent" else spec.name for r in evidence}
        if "agent" in item and item["agent"] not in authors:
            raise ValueError("Use a receipt from the named agent.")
        if "agents" in item and (len(set(item["agents"])) < 2 or set(item["agents"]) != authors):
            raise ValueError("Cite each agent in a disagreement.")
    if "receipts" in output:
        cited.update((r["id"], r) for r in checked_receipts(output["receipts"], receipts))
    if not cited:
        raise ValueError("Each report must cite evidence.")
    proposals = output.get("proposals", [])
    verified = {r["value"]["id"] for r in receipts.values() if r["tool"] == "propose"}
    for proposal in proposals:
        identifier = proposal.get("id") if isinstance(proposal, dict) else proposal
        if not isinstance(identifier, str) or identifier not in verified:
            raise ValueError("Use a proposal created in this run.")
    # Receipt and proposal IDs are generated by code. A headline or next action
    # cannot introduce new numbers omitted from the supported findings.
    checked = {k: v for k, v in output.items() if k != "proposals"}
    check_numbers(checked, cited.values())
