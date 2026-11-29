"""Select bounded, verbatim abstract evidence for the isolated scientific ranker."""

from collections import Counter
from math import fsum, log1p
import re

from .literature_first_page import _GENERIC, _tokens


MODES = ("fixed", "full", "query_sentences", "query_context")
MAX_FULL_ABSTRACT_CHARS = 12_000
MAX_BATCH_ABSTRACT_CHARS = 120_000
_PASSAGE_BOUNDARY = " […] "
_EDGE_MARK = "[…]"
_BOUNDARY = re.compile(r"""(?<=[.!?])(?:["'”’\)\]]*)\s+|\s+(?=[A-Z][A-Z /-]{2,32}:\s)""")
_ABBREVIATION = re.compile(
    r"""(?:\b(?:et al|vs|figs?|refs?|nos?|approx|dr|mr|mrs|ms|prof)\.|"""
    r"""(?:\b[a-z]\.){2,}|\b[A-Z]\.)(?:["'”’\)\]]*)$""",
    re.IGNORECASE,
)
_WORD = re.compile(r"[^\W_]+(?:[-‐‑][^\W_]+)*")
_QUESTION_WORDS = frozenset(
    "how why what which when who where whose do doe did is are was were be been being has have had "
    "can could will would should may might compare compared comparing difference effect impact "
    "association associated evaluate determine measure among between their these those this that "
    "there than then any more less each also".split()
) | _GENERIC


def fixed_excerpt(abstract, limit):
    """Preserve the original ranking policy's literal head and tail."""
    if len(abstract) <= limit:
        return abstract
    available = limit - len(_PASSAGE_BOUNDARY)
    left = available * 2 // 5
    right = available - left
    head = abstract[:left].rsplit(" ", 1)[0] if " " in abstract[:left] else abstract[:left]
    tail = abstract[-right:].split(" ", 1)[-1] if " " in abstract[-right:] else abstract[-right:]
    return head.rstrip() + _PASSAGE_BOUNDARY + tail.lstrip()


def sentences(abstract):
    """Split sentences while keeping common abbreviations, decimal values and section headings."""
    result, start = [], 0
    for boundary in _BOUNDARY.finditer(abstract):
        end = boundary.start() + len(boundary.group().rstrip())
        piece = abstract[start:end].strip()
        if not piece or _ABBREVIATION.search(piece):
            continue
        result.append(piece)
        start = boundary.end()
    tail = abstract[start:].strip()
    if tail:
        result.append(tail)
    return result


def _terms(text):
    return tuple(word for word in _tokens(text)
                 if len(word) > 1 and not word.isnumeric() and word not in _QUESTION_WORDS)


def _evidence_weights(question, parts):
    query = _terms(question)
    vocabulary = set(query)
    pairs = set(zip(query, query[1:]))
    words = [_terms(part) for part in parts]
    shared = [set(row) & vocabulary for row in words]
    frequencies = Counter(word for row in shared for word in row)
    weights = {word: log1p((len(parts) - count + 0.5) / (count + 0.5))
               for word, count in frequencies.items()}
    proximity = [fsum(weights[first] + weights[second] for first, second in pairs & set(zip(row, row[1:])))
                 for row in words]
    return shared, weights, proximity


def _render(parts, chosen):
    if not chosen:
        return ""
    indices = sorted(chosen)
    text = (_EDGE_MARK + " " if indices[0] else "") + parts[indices[0]]
    for previous, index in zip(indices, indices[1:]):
        text += (" " if previous + 1 == index else _PASSAGE_BOUNDARY) + parts[index]
    return text + (" " + _EDGE_MARK if indices[-1] + 1 < len(parts) else "")


def _best_anchor(remaining, shared, weights, proximity, covered):
    def merit(index):
        base = fsum(weights[word] for word in shared[index])
        novel = fsum(weights[word] for word in shared[index] - covered)
        return base + 0.6 * novel + 0.35 * proximity[index], -index

    return max(remaining, key=merit)


def _long_sentence_window(text, weights, limit):
    """In an overlong unsplit sentence, keep the strongest matching term and nearby wording."""
    best, strength = None, 0.0
    for match in _WORD.finditer(text):
        value = sum(weights.get(word, 0.0) for word in _terms(match.group()))
        if value > strength:
            best, strength = match, value
    if best is None:
        return fixed_excerpt(text, limit)
    available = limit - 2 * (len(_EDGE_MARK) + 1)
    start = max(0, best.start() - available * 2 // 5)
    end = min(len(text), start + available)
    start = max(0, end - available)
    if start and not text[start - 1].isspace() and not text[start].isspace():
        next_space = text.find(" ", start, best.start())
        if next_space >= 0:
            start = next_space + 1
    if end < len(text) and not text[end].isspace() and not text[end - 1].isspace():
        space = text.rfind(" ", best.end(), end)
        if space >= 0:
            end = space
    return (_EDGE_MARK + " " if start else "") + text[start:end].strip() + (
        " " + _EDGE_MARK if end < len(text) else "")


def _select(parts, question, limit, with_context):
    shared, weights, proximity = _evidence_weights(question, parts)
    remaining = {index for index, terms in enumerate(shared) if terms}
    if not remaining:
        return None, [], False
    strongest = _best_anchor(remaining, shared, weights, proximity, set())
    chosen, deferred, anchors, covered = set(), set(), [], set()
    # Reserve room for adjacent methods or results instead of filling the
    # entire context window with isolated keyword hits.
    anchor_limit = (limit * 2 // 3) if with_context else limit
    while remaining:
        index = _best_anchor(remaining, shared, weights, proximity, covered)
        remaining.remove(index)
        proposed = chosen | {index}
        if len(_render(parts, proposed)) <= (anchor_limit if chosen else limit):
            anchors.append(index)
            chosen = proposed
            covered.update(shared[index])
        elif with_context:
            deferred.add(index)
    if not chosen:
        return _long_sentence_window(parts[strongest], weights, limit), [strongest], True
    if with_context:
        for anchor in anchors:
            for neighbor in (anchor - 1, anchor + 1):
                if 0 <= neighbor < len(parts):
                    proposed = chosen | {neighbor}
                    if len(_render(parts, proposed)) <= limit:
                        chosen = proposed
        deferred.difference_update(chosen)
        while deferred:
            index = _best_anchor(deferred, shared, weights, proximity, covered)
            deferred.remove(index)
            proposed = chosen | {index}
            if len(_render(parts, proposed)) <= limit:
                chosen = proposed
                covered.update(shared[index])
    return _render(parts, chosen), sorted(chosen), False


def represent(question, abstract, *, mode="fixed", limit=850):
    """Return selected source wording and local-only evidence-availability details."""
    if mode not in MODES or type(limit) is not int or limit < 20:
        raise ValueError("Choose a supported evidence method and a limit of at least 20 characters.")
    if not isinstance(question, str) or not isinstance(abstract, str):
        raise ValueError("Abstract evidence requires the original question and source wording.")
    parts = sentences(abstract) if abstract else []
    text, selected, clipped, selection = abstract, list(range(len(parts))), False, mode
    if len(abstract) > limit:
        if mode == "fixed":
            text, selected, clipped = fixed_excerpt(abstract, limit), None, True
        else:
            text, selected, clipped = _select(parts, question, limit, mode != "query_sentences")
            if text is None:
                text, selected, clipped = fixed_excerpt(abstract, limit), None, True
                selection = "fixed_no_query_matches"
            elif mode == "full":
                selection = "query_context_over_full_limit"
    status = "missing" if not abstract else "complete" if text == abstract else "excerpt"
    return {"text": text, "status": status, "selection": selection, "source_chars": len(abstract),
            "included_chars": len(text), "sentence_count": len(parts), "sentence_indices": selected,
            "partial_sentence": clipped, "limit": limit}
