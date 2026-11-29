"""Rerank a bounded PubMed shortlist from citation metadata and search intent."""

from collections import defaultdict
import re
import unicodedata

from . import literature_search_plan as search


RERANK_LIMIT = 32

_WORDS = re.compile(r"[^\W_]+(?:[.,]\d+)?(?:[+%]|[−-](?!\w))?|[<>≤≥]=?")
_PREFIX = re.compile(r"\b(non|un|pre|post)[-‐‑](?=[^\W\d_])")
_SENTENCES = re.compile(r"(?<=[.!?;])\s+")
_CONNECTORS = frozenset("a an the and or to of for with versus vs from in among by at on within".split())
_GENERIC = frozenset("patient participant person people subject group study outcome result".split())
_INFLECTIONS = {"mice": "mouse", "murine": "mouse", "children": "child", "women": "woman", "men": "man",
                "hrs": "hour", "hr": "hour", "min": "minute", "mins": "minute"}
_PRIMARY_COMPARISONS = frozenset({"clinical trial", "comparative study", "controlled clinical trial",
                                  "randomized controlled trial", "pragmatic clinical trial"})
_REVIEW_TYPES = frozenset({"review", "systematic review", "meta-analysis"})
_REVIEW_QUESTION = re.compile(r"\b(?:systematic|scoping|narrative|umbrella) reviews?\b|\bmeta[- ]analys[ie]s\b", re.I)
_ROLES = ("population", "exposure", "comparison", "outcomes", "species", "time_frame")


def _normalize_word(word):
    if word.endswith("-"):
        return word[:-1] + "−"
    if word in {"<=", ">="}:
        return "≤" if word == "<=" else "≥"
    if word in _INFLECTIONS:
        return _INFLECTIONS[word]
    if word.endswith("ies") and len(word) > 4 and word not in {"series", "species"}:
        return word[:-3] + "y"
    if word.endswith("sses"):
        return word[:-2]
    if word.endswith("s") and len(word) > 3 and not word.endswith(("ss", "us", "is", "ous", "ics")):
        return word[:-1]
    return word


def _tokens(text):
    text = _PREFIX.sub(r"\1", unicodedata.normalize("NFKC", text).casefold())
    return tuple(_normalize_word(word) for word in _WORDS.findall(text) if word not in _CONNECTORS)


def _prepare(expression):
    if isinstance(expression, search._Group):
        return search._combine(expression.operator, (_prepare(child) for child in expression.children))
    if expression is None:
        return None
    words = _tokens(expression.text)
    return words if any(word not in _GENERIC for word in words) else None


def _phrases(expression):
    if isinstance(expression, search._Group):
        return tuple(phrase for child in expression.children for phrase in _phrases(child))
    return (expression,) if expression else ()


def _has_nested_arms(exposure, comparison):
    # A phrase that names one qualified arm can contain the other arm's entire
    # label. That occurrence alone is not independent evidence for both arms.
    return any(set(left) <= set(right) or set(right) <= set(left)
               for left in _phrases(exposure) for right in _phrases(comparison))


def _concepts(intent):
    fields = intent.get("fields", intent)
    roles = {role: _prepare(search._field(fields.get(role) or "", role, preserve_time=True)) for role in _ROLES}
    population = intent.get("topic_anchors", {}).get("population", ())
    role_terms = tuple(_prepare(search._field(term, "population", preserve_time=True)) for term in population)
    roles["population"] = search._combine("OR", (roles["population"], *role_terms))
    return roles


def _passage(text):
    words = _tokens(text)
    return words, frozenset(words)


def _match(expression, passage):
    if expression is None:
        return 0.0
    if isinstance(expression, search._Group):
        strengths = (_match(child, passage) for child in expression.children)
        return (min if expression.operator == "AND" else max)(strengths)
    words, vocabulary = passage
    if not vocabulary.issuperset(expression):
        return 0.0
    length = len(expression)
    if length == 1 or any(words[start:start + length] == expression
                          for start, word in enumerate(words) if word == expression[0]):
        return 1.0
    # Match short reorderings such as "fixation of ... fractures" only when all
    # tokens, including explicit numeric and procedural qualifiers, are nearby.
    unique = frozenset(expression)
    if len(unique) == length and any(unique.issubset(words[start:start + length + 3])
                                     for start, word in enumerate(words) if word in unique):
        return 0.70
    return 0.0


def _strength(expression, title, abstract, indexing):
    return max(4 * _match(expression, title),
               2.65 * max((_match(expression, passage) for passage in abstract), default=0),
               1.2 * max((_match(expression, passage) for passage in indexing), default=0))


def _score(record, roles, named_comparison, review_question):
    title = _passage(record.get("title") or "")
    abstract = tuple(_passage(sentence) for section in (record.get("abstract") or ())
                     for sentence in _SENTENCES.split(section) if sentence)
    indexing = tuple(_passage(term) for term in (record.get("indexing") or ()) if term)
    strengths = {role: _strength(expression, title, abstract, indexing) for role, expression in roles.items()}

    # Outcomes (e.g. mortality) occur in many unrelated publications. Let them
    # refine a match in context, with a small contribution for a partial match.
    anchors = [strengths[role] for role in ("population", "exposure") if roles[role]]
    if not anchors:
        anchors = [strengths[role] for role in ("outcomes", "comparison", "species") if roles[role]]
    if not anchors:
        return 0.0
    joint_match = min(anchors)
    score = 0.6 * sum(anchors) + 1.35 * joint_match
    context = min(joint_match / 2.65, 1.0)
    if context == 0:
        return score

    score += context * (0.36 * strengths["outcomes"] + 0.27 * strengths["species"]
                        + 0.16 * strengths["time_frame"])
    publication_types = {label.casefold() for label in (record.get("types") or ()) if label}
    if named_comparison:
        score += context * 0.78 * strengths["comparison"]
        shared_passage = max((min(_match(roles["exposure"], passage), _match(roles["comparison"], passage))
                              for passage in (title, *abstract)), default=0)
        score += context * 0.85 * shared_passage
        if shared_passage and not review_question and publication_types & _PRIMARY_COMPARISONS:
            score += context * 0.55
    if review_question and publication_types & _REVIEW_TYPES:
        score += context * 0.75
    return score


def _source_support(receipts):
    support = defaultdict(float)
    lists = dict.fromkeys(tuple(receipt.get("ids") or ())[:RERANK_LIMIT] for receipt in receipts
                          if receipt.get("status") in {"complete", "partial"})
    for source_order in lists:
        for position, identifier in enumerate(source_order, start=1):
            support[identifier] += 1 / (position + 10)
    return support


def rank(ids, records, intent, receipts=()):
    """Reorder available metadata in the first 32 slots, retaining every candidate."""
    ordered = list(ids)
    roles = _concepts(intent)
    named_comparison = bool(roles["exposure"] and roles["comparison"] and
                            not _has_nested_arms(roles["exposure"], roles["comparison"]))
    review_question = bool(_REVIEW_QUESTION.search(intent.get("question") or ""))
    positions = [position for position, identifier in enumerate(ordered[:RERANK_LIMIT])
                 if records.get(identifier, {}).get("title")]
    if len(positions) < 2:
        return ordered

    support = _source_support(receipts)
    scored = []
    for position in positions:
        identifier = ordered[position]
        relevance = _score(records[identifier], roles, named_comparison, review_question)
        # Keep provider ordering influential on near ties, and unchanged where
        # metadata offers no signal. Repeated provider lists receive one vote.
        prior = 0.85 * (1 - position / RERANK_LIMIT)
        evidence = 0.25 * min(support[identifier], 0.4) if relevance else 0.0
        scored.append((relevance + prior + evidence, position, identifier))
    scored.sort(key=lambda item: (-item[0], item[1]))
    for position, (_, _, identifier) in zip(positions, scored):
        ordered[position] = identifier
    return ordered
