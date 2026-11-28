"""Validate the contract of a registered tool and link agent claims to actual evidence."""
from decimal import Decimal, InvalidOperation
import math
import re
import unicodedata


class ReportProblems(ValueError):
    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__("\n".join(self.problems))


def _location(path):
    if not path:
        return "report"
    parts = []
    for component in path:
        if isinstance(component, int):
            if parts:
                parts[-1] += f" {component + 1}"
            else:
                parts.append(f"item {component + 1}")
        else:
            parts.append({"findings": "finding", "conflicts": "conflict"}.get(component, component))
    return ".".join(parts)


def schema_problems(value, schema, path=()):
    """Collect every independent violation. Locations contain schema keys, never draft values."""
    location = _location(path)
    for keyword in ("anyOf", "oneOf"):
        if keyword in schema:
            alternatives = [schema_problems(value, option, path) for option in schema[keyword]]
            matches = alternatives.count([])
            if matches == 1 or (matches and keyword == "anyOf"):
                return []
            if matches:
                return [f"{location}: matches multiple alternatives."]
            return [f"{location}: must match an allowed alternative.", *min(alternatives, key=len)]
    expected = schema["type"]
    types = expected if isinstance(expected, list) else [expected]
    actual = {dict:"object", list:"array", str:"string", int:"integer", float:"number",
              bool:"boolean", type(None):"null"}.get(type(value))
    if actual not in types and not (actual == "integer" and "number" in types):
        return [f"{location}: expected {' or '.join(types)}."]
    problems = []
    if ("enum" in schema and value not in schema["enum"]) or ("const" in schema and value != schema["const"]):
        options = schema.get("enum", [schema.get("const")])
        problems.append(f"{location}: choose " + " | ".join(map(str, options)) + ".")
    if isinstance(value, dict):
        fields = schema.get("properties", {})
        for key in schema.get("required", ()):
            if key not in value:
                problems.append(f"{_location((*path, key))}: required field is missing.")
        for index, (key, item) in enumerate(value.items(), 1):
            if key in fields:
                problems.extend(schema_problems(item, fields[key], (*path, key)))
            elif schema.get("additionalProperties") is False or key in {"pmid", "nct_id", "doi", "by", "source_id"}:
                problems.append(f"{location}: unexpected property at position {index}.")
    elif isinstance(value, list):
        minimum, maximum = schema.get("minItems", 0), schema.get("maxItems", math.inf)
        if not minimum <= len(value) <= maximum:
            problems.append(f"{location}: expected {minimum} to {maximum} items.")
        for index, item in enumerate(value):
            problems.extend(schema_problems(item, schema["items"], (*path, index)))
    elif isinstance(value, str):
        minimum, maximum = schema.get("minLength", 0), schema.get("maxLength", math.inf)
        if not minimum <= len(value) <= maximum:
            problems.append(f"{location}: expected {minimum} to {maximum} characters.")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            problems.append(f"{location}: string does not match the required format.")
    elif actual in {"number", "integer"}:
        if ((isinstance(value, float) and not math.isfinite(value)) or
                not schema.get("minimum", -math.inf) <= value <= schema.get("maximum", math.inf)):
            problems.append(f"{location}: number must be finite and within the allowed range.")
    return problems


def specialist_view(value, schema, receipts):
    """Give semantic checks the intact parts of an already rejected, malformed draft.

    The original draft and its schema diagnostics always determine rejection. The
    view stays in memory and never becomes evidence, a repair draft, or output.
    """
    if not schema_problems(value, schema):
        return value

    def shape(item, rule, name=""):
        alternatives = rule.get("anyOf", rule.get("oneOf", ()))
        if alternatives:
            rule = min(alternatives, key=lambda option: len(schema_problems(item, option)))
        types = rule["type"] if isinstance(rule["type"], list) else [rule["type"]]
        if "object" in types:
            raw = item if isinstance(item, dict) else {}
            return {key: shape(raw.get(key), child, key) for key, child in rule.get("properties", {}).items()
                    if key in raw or key in rule.get("required", ())}
        if "array" in types:
            entries = item if isinstance(item, list) else []
            if name == "receipts":
                return [ref for ref in entries if isinstance(ref, str) and ref in receipts]
            return [shape(entry, rule["items"]) for entry in entries]
        if "string" in types:
            # Empty sentinel for invalid enum values. A validation view cannot
            # attribute an absent statement or verdict to the researcher.
            return item if isinstance(item, str) and ("enum" not in rule or item in rule["enum"]) else ""
        if "null" in types and item is None:
            return None
        if "integer" in types or "number" in types:
            return item if type(item) in (float, int) else 0
        return item if type(item) is bool else False

    return shape(value, schema)


def validate(value, schema):
    problems = schema_problems(value, schema)
    if problems:
        raise ReportProblems(problems)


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
_METADATA = {"id", "run_id", "receipt", "receipts", "digest", "sha256", "revision", "extractor_run", "verifier_run"}
_PUBLIC_REFERENCE = re.compile(
    r"(?<!\w)(?:PMID[\s:#]*(?P<pmid>\d{1,9})(?!\d)|(?P<pmcid>PMC\d{1,9})(?!\d)|"
    r"NCT[\s:#]*(?P<nct>\d{8})(?!\d)|(?P<doi>10\.\d{4,9}/[-._;()/:\w]+)|"
    r"(?P<receipt>(?-i:r_?\d{1,5}))(?!\w|\.\d))", re.I)
_PUBLIC_FIELDS = {"pmid": "pmid", "pmids": "pmid", "pmcid": "pmcid", "nct": "nct", "nct_id": "nct", "doi": "doi"}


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


def _scalar_fields(value, field=None):
    if isinstance(value, dict):
        for key, item in value.items():
            if key not in _METADATA:
                yield from _scalar_fields(item, key)
    elif isinstance(value, list):
        for item in value:
            yield from _scalar_fields(item, field)
    elif isinstance(value, str) or type(value) in (float, int):
        yield field, str(value)


def _public_id(match):
    kind = match.lastgroup
    identifier = match[kind].casefold().rstrip(".,;")
    while identifier.endswith(")") and identifier.count(")") > identifier.count("("):
        identifier = identifier[:-1]
    return kind, identifier


def _typed_reference(field, line):
    kind = _PUBLIC_FIELDS.get(field)
    if (kind == "pmid" or field == "source") and re.fullmatch(r"[1-9]\d{0,8}", line):
        return "pmid", line
    if kind == "nct" and re.fullmatch(r"\d{8}", line):
        return "nct", line
    return None


def _references(value, field=None):
    found = set()
    for key, line in _scalar_fields(value, field):
        if typed := _typed_reference(key, line):
            found.add(typed)
        found.update(_public_id(match) for match in _PUBLIC_REFERENCE.finditer(line))
    return found


def _word_value(expression):
    total = group = 0
    for token in _WORD.findall(expression.lower()):
        number = _SPELLED[token]
        if number == 100:
            group = (group or 1) * number
        elif number >= 1000:
            total += (group or 1) * number
            group = 0
        else:
            group += number
    return total + group


def _numbers(value, field=None):
    found = set()
    for key, line in _scalar_fields(value, field):
        if _typed_reference(key, line):
            continue
        line = unicodedata.normalize("NFKC", line).replace("−", "-")
        line = _PUBLIC_REFERENCE.sub(" ", line)

        def add_number(start, number):
            bound = _BOUND.search(line[max(0, start-24):start])
            found.add((_QUALIFIERS[bound[1].lower()] if bound else "=", number))

        for literal in _NUMBER.finditer(line):
            try:
                number = Decimal(literal.group().replace(",", ""))
            except InvalidOperation:
                # User-visible precision limits must reject unrepresentable exponents too.
                found.add(("invalid", Decimal(0)))
            else:
                add_number(literal.start(), number)
        for match in _SPOKEN_NUMBER.finditer(line):
            add_number(match.start(), Decimal(_word_value(match.group())))
    return found


def checked_receipts(ids, receipts):
    if not isinstance(ids, list) or not ids or not all(type(i) is str and i in receipts for i in ids):
        raise ValueError("Use a receipt returned in this run.")
    return [receipts[i] for i in ids]


_COUNT_LITERAL = r"(?:\d+(?:,\d{3})*|" + _SPOKEN_NUMBER.pattern + r")"
_RECORD_COUNT = re.compile(
    r"(?<![\w.])(?P<first>" + _COUNT_LITERAL + r")"
    r"(?:(?:\s+(?:out\s+)?of\s+(?:the\s+)?|\s*/\s*)(?P<total>" + _COUNT_LITERAL + r"))?"
    r"\s+(?:(?:included|eligible|retrieved|returned|reviewed|registered|distinct|unique|screened|available|"
    r"total|relevant|candidate|published|identified|matching)\s+)*"
    r"(?P<noun>stud(?:y|ies)|papers?|articles?|publications?|trials?|records?)\b"
    r"(?:\s+(?:out\s+)?of\s+(?:the\s+)?(?P<after>" + _COUNT_LITERAL + r"))?", re.I)


def _count_value(text):
    return Decimal(text.replace(",", "")) if text[0].isdigit() else Decimal(_word_value(text))


def _count_support(records):
    counts = []
    for record in records:
        value = record["value"]
        if record.get("tool") == "count_records":
            counts.append((value["kind"], value["matched"], value["total"]))
        elif record.get("tool") == "search_yield":
            # The established search tool also computes its deduplicated total in Python.
            counts.append(("papers", None, value["unique"]))
    return counts


def _count_problems(line, counts):
    problems = []
    line = _PUBLIC_REFERENCE.sub(" ", line)
    for match in _RECORD_COUNT.finditer(line):
        if re.search(r"\b(?:phase|stage|type|class|grade|level)\s*$", line[:match.start()], re.I):
            continue
        first = _count_value(match["first"])
        denominator = match["total"] or match["after"]
        total = _count_value(denominator) if denominator else None
        noun = match["noun"].lower()
        kinds = ("papers",) if noun.startswith(("paper", "article", "publication")) else ("trials",) if noun.startswith("trial") else ("papers", "trials")
        if not any(kind in kinds and (first in (matched, size) if total is None else (first, total) == (matched, size))
                   for kind, matched, size in counts):
            numbers = _safe_number(first) if total is None else f"{_safe_number(first)} of {_safe_number(total)}"
            problems.append(f"count {numbers} {noun} needs a matching count_records receipt.")
    return problems


def _safe_ref(ref):
    # Never interpolate a free-text string disguised as a receipt ID in a diagnostic.
    return ref if isinstance(ref, str) and re.fullmatch(r"r_?[0-9]{1,5}", ref) else "(invalid ID)"


def _safe_number(number):
    return str(number) if len(number.as_tuple().digits) <= 5 and abs(number.adjusted()) <= 5 else "(long number)"


class _Evidence:
    def __init__(self, records):
        records = list(records)
        self.numbers, self.references = set(), set()
        self.counts = _count_support(records)
        self.ids = ", ".join(_safe_ref(r["id"]) for r in records if "id" in r) or "(none)"
        self.child_text = set()
        for record in records:
            self.numbers.update(_numbers(record["value"]))
            self.references.update(ref for ref in _references(record["value"]) if ref[0] != "receipt")
            if "id" in record:
                self.references.add(("receipt", record["id"]))
            if record.get("tool") == "call_subagent" and record["value"].get("status") == "done":
                # A parent may reproduce a child's already validated finding verbatim.
                self.child_text.update(_text(record["value"].get("output"), _METADATA))

    def problems(self, value, field=None, *, require_computed_counts=True):
        problems = []
        requested = _numbers(value, field)
        if ("invalid", Decimal(0)) in requested:
            problems.append("number has an unrepresentable exponent.")
        for qualifier, number in sorted(requested - self.numbers):
            if qualifier == "invalid":
                continue
            display = ("" if qualifier == "=" else qualifier) + _safe_number(number)
            problems.append(f"number {display} not found in cited receipts {self.ids}.")
        for kind, identifier in sorted(_references(value, field) - self.references):
            if kind == "receipt":
                problems.append(f"receipt {identifier} is not among the report's cited receipts {self.ids}.")
            else:
                problems.append(f"{kind.upper()} reference not found in cited receipts {self.ids}.")
        if require_computed_counts and isinstance(value, str) and value not in self.child_text:
            problems.extend(_count_problems(value, self.counts))
        return problems


def check_numbers(value, records, *, require_computed_counts=True):
    evidence = _Evidence(records)
    problems = [problem for field, line in _scalar_fields(value)
                for problem in evidence.problems(line, field, require_computed_counts=require_computed_counts)]
    if problems:
        raise ReportProblems(problems)


def _fields(value, schema, path=()):
    """Visit schema-declared fields only, keeping untrusted dictionary keys out of diagnostics."""
    yield path, value
    if isinstance(value, dict):
        for key, child in schema.get("properties", {}).items():
            if key in value:
                yield from _fields(value[key], child, (*path, key))
    elif isinstance(value, list) and "items" in schema:
        for index, item in enumerate(value):
            yield from _fields(item, schema["items"], (*path, index))


def check_final_problems(output, spec, receipts):
    problems = schema_problems(output, spec.output_schema)
    if not isinstance(output, dict):
        return problems or ["report: return a structured report."]

    fields = list(_fields(output, spec.output_schema))
    cited = {}
    for path, value in fields:
        if path[-1:] != ("receipts",) or not isinstance(value, list):
            continue
        if not value:
            problems.append(f"{_location(path)}: cite a receipt returned in this run.")
        for index, ref in enumerate(value):
            if not isinstance(ref, str) or ref not in receipts:
                problems.append(f"{_location((*path, index))}: receipt {_safe_ref(ref)} does not exist.")
            else:
                cited[ref] = receipts[ref]
    if not cited:
        problems.append("report: each report must cite evidence.")

    for section in ("findings", "conflicts"):
        items = output.get(section)
        for index, item in enumerate(items if isinstance(items, list) else []):
            if not isinstance(item, dict) or not isinstance(item.get("receipts"), list):
                continue
            evidence = [cited[ref] for ref in item["receipts"] if isinstance(ref, str) and ref in cited]
            authors = {r["value"]["name"] if r["tool"] == "call_subagent" else spec.name for r in evidence}
            if "agent" in item and (not isinstance(item["agent"], str) or item["agent"] not in authors):
                problems.append(f"{_location((section, index))}.agent: cite a receipt from the named agent.")
            agents = item.get("agents")
            if isinstance(agents, list) and all(isinstance(a, str) for a in agents):
                if len(set(agents)) < 2 or set(agents) != authors:
                    problems.append(f"{_location((section, index))}.agents: cite each agent in the disagreement.")

    verified = {r["value"]["id"] for r in receipts.values() if r["tool"] == "propose"}
    proposals = output.get("proposals")
    for index, proposal in enumerate(proposals if isinstance(proposals, list) else []):
        identifier = proposal.get("id") if isinstance(proposal, dict) else proposal
        if not isinstance(identifier, str) or identifier not in verified:
            problems.append(f"proposals {index + 1}: use a proposal created in this run.")

    evidence = _Evidence(cited.values())
    for path, value in fields:
        if not path or isinstance(value, (list, dict)) or "proposals" in path or _METADATA.intersection(path):
            continue
        field = next((part for part in reversed(path) if isinstance(part, str)), None)
        problems.extend(f"{_location(path)}: {problem}" for problem in evidence.problems(value, field))
    return problems


def check_final(output, spec, receipts):
    problems = check_final_problems(output, spec, receipts)
    if problems:
        raise ReportProblems(problems)
