"""Conservative checks that an abstract passage names the claimed concepts."""

import re


_WORD = re.compile(r"[^\W_]+")
_WORDS_WITHOUT_CONTENT = frozenset(
    "a an the for in of on and or versus vs with after before by at during from to".split()
)
_LABEL_DESCRIPTORS = frozenset(
    "level score value outcome endpoint measurement measure concentration amount".split()
)
_ALIASES = {
    "walking": "walk",
    "gait": "walk",
    "walked": "walk",
    "tumour": "tumor",
}


def _word(word):
    if word.endswith("ies") and len(word) > 4:
        word = word[:-3] + "y"
    elif word.endswith("s") and len(word) > 3 and not word.endswith(("ss", "us", "is")):
        word = word[:-1]
    return _ALIASES.get(word, word)


def mentions(label, passage, *, source=""):
    """Allow plain inflections and documented abbreviations in a source label."""
    label_words = [_word(w) for w in _WORD.findall(label.casefold()) if w not in _WORDS_WITHOUT_CONTENT]
    required = set(label_words) - _LABEL_DESCRIPTORS or set(label_words)
    if not required:
        return False
    available = {_word(w) for w in _WORD.findall(passage.casefold())}
    if required <= available:
        return True
    # A paper can define an abbreviation separately from the passage citing its result.
    for prefix, abbreviation in re.findall(r"([\w -]+)\s*\(([A-Z][A-Z\d-]{1,10})\)", source or passage):
        key = abbreviation.casefold().replace("-", "")
        words = _WORD.findall(prefix)
        if len(key) > len(words):
            continue
        phrase = words[-len(key):]
        if "".join(word[0].casefold() for word in phrase) != key:
            continue
        terms = {_word(word.casefold()) for word in phrase}
        abbreviation_term = _word(abbreviation.casefold())
        if abbreviation_term in available:
            available.update(terms)
        if terms <= available:
            available.add(abbreviation_term)
    return required <= available
