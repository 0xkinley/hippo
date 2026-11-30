"""Assess whether a verbatim passage supports the direction of a reported finding."""

import re
from collections import Counter


_WORD = re.compile(r"[^\W_]+")
_SKIP = frozenset(
    "a an the for in of on and or versus vs with after before by at during from to "
    "level score value outcome endpoint measurement measure concentration amount".split()
)
_SPELLINGS = {
    "death": "mortality",
    "gait": "walk",
    "walked": "walk",
    "walking": "walk",
    "tumour": "tumor",
    "hospitalisation": "hospitalization",
    "hyperglycaemia": "hyperglycemia",
    "hypoglycaemia": "hypoglycemia",
}
_ABBREVIATION = re.compile(r"([\w -]+)\s*\(([A-Z][A-Za-z\d-]{1,12})\)")
_DIRECTION = re.compile(
    r"(?P<unchanged>\b(?:unchanged|(?:no|without)(?:\s+\w+){0,3}\s+(?:difference|change)s?"
    r"|(?:were|was)\s+(?:similar|comparable)|(?:did|were|was)\s+not\s+differ\w*)\b)"
    r"|(?P<increase>\b(?:increas\w*|ris(?:e|es|ing|en)|rose|higher|elevat\w*|raised|grew"
    r"|aggravat\w*|exacerbat\w*|amplif\w*)\b)"
    r"|(?P<decrease>\b(?:decreas\w*|fell|fall(?:s|ing|en)?|lower(?:ed)?|reduc\w*|declin\w*|dropped)\b)",
    re.I,
)
_NEGATION = re.compile(r"\b(?:not|never|no|without|failed to)\b(?:\s+\w+){0,3}[\s-]*$", re.I)
_CLAUSE = re.compile(
    r"\s*;\s*|(?:,?\s+)\b(?:but|whereas|while|however|except for)\b\s+",
    re.I,
)
_JOINED = re.compile(r",?\s+and\s+", re.I)
_PREDICATE = re.compile(r"\b(?:was|were|did|led|measur\w*)\b", re.I)
_REFERS_BACK = re.compile(r"^(?:it|this (?:outcome|endpoint|measure|value)|the corresponding value)\b", re.I)


def _terms(text):
    for word in _WORD.findall(text.casefold()):
        if word.endswith("ies") and len(word) > 4:
            word = word[:-3] + "y"
        elif word.endswith("s") and len(word) > 3 and not word.endswith(("ss", "us", "is")):
            word = word[:-1]
        if word not in _SKIP:
            yield _SPELLINGS.get(word, word)


def _definitions(source):
    definitions = []
    for prefix, abbreviation in _ABBREVIATION.findall(source):
        key = abbreviation.casefold().replace("-", "")
        words = _WORD.findall(prefix)[-len(key):]
        if "".join(word[0].casefold() for word in words) == key:
            definitions.append((set(_terms(" ".join(words))), set(_terms(abbreviation))))
    return definitions


def _mentions(endpoint, clause, definitions):
    required = set(endpoint)
    available = set(_terms(clause))
    if 2 <= len(endpoint) <= 6 and "".join(term[0] for term in endpoint) in available:
        return True
    for terms, abbreviation in definitions:
        if abbreviation <= available:
            available.update(terms)
        if terms <= available:
            available.update(abbreviation)
    return bool(required) and required <= available


def _directions(text):
    return {
        "no clear difference" if match.lastgroup == "unchanged" else match.lastgroup
        for match in _DIRECTION.finditer(text)
        if match.lastgroup == "unchanged" or not _NEGATION.search(text[:match.start()])
    }


def _clauses(quote):
    for clause in _CLAUSE.split(quote):
        start = 0
        for match in _JOINED.finditer(clause):
            left, right = clause[start:match.start()], clause[match.end():]
            left_direction = _DIRECTION.search(left)
            right_direction = _DIRECTION.search(right)
            shared_subject = left_direction and right_direction and right_direction.start() == 0
            if (not shared_subject and (left_direction or _PREDICATE.search(left))
                    and (right_direction or _PREDICATE.search(right))):
                yield left
                start = match.end()
        yield clause[start:]


def clarify(findings, passages, source, first_abstract_id, *, adjacent=True):
    """Retain verified passages and expose weak directional support as unclear."""
    normalized = " ".join(source.casefold().split())
    definitions = _definitions(source)
    # Identical passages can appear in different sections with different neighbours.
    repeats = Counter(passages.values())
    positions = {passage: index for index, passage in passages.items() if repeats[passage] == 1}
    updated = []
    for item in findings:
        quote = item["quote"]
        endpoint = list(_terms(item["endpoint"]))
        states = set().union(*(_directions(clause) for clause in _clauses(quote)
                               if _mentions(endpoint, clause, definitions)))
        if item["direction"] == "unclear" or states == {item["direction"]}:
            updated.append(item)
            continue

        # A result sentence can refer back to the endpoint without repeating its name.
        index = positions.get(quote)
        for start in (index - 1, index) if adjacent and index is not None and not states else ():
            endpoint_text, result_text = passages.get(start, ""), passages.get(start + 1, "")
            pair = f"{endpoint_text} {result_text}"
            if (start >= first_abstract_id and _REFERS_BACK.match(result_text)
                    and _mentions(endpoint, endpoint_text, definitions) and len(pair) <= 1200
                    and pair.casefold() in normalized
                    and _directions(result_text) == {item["direction"]}):
                updated.append({**item, "quote": pair})
                break
        else:
            updated.append({**item, "direction": "unclear"})
    return updated
