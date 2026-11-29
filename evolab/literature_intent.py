"""Interpret explicit question structure for isolated literature retrieval."""

import re

from .search_concepts import _split


_AUXILIARY = r"what|how|which|whether|does|do|did|can|could|would|will|may|might|is|are|was|were|has|have|had"
_FRAME = re.compile(rf"^(?:in|for|among|when)\s+(.+),\s*(?=(?:{_AUXILIARY})\b)", re.I)
_TITLE_FRAME = re.compile(r"^(?:in|for|among)\s+", re.I)
_EVIDENCE = re.compile(
    r"^(?:(?:what (?:is|does) )?(?:the )?(?:(?:published|current|clinical|scientific) )?evidence"
    r"(?: say| show)? (?:about|for|on|of|regarding)|what is known about|"
    r"(?:a )?(?:systematic |literature |scoping )?review of|studies (?:on|of|about))\s+",
    re.I,
)
_EFFECT = re.compile(r"^(?:(?:what|how much) (?:is|are|was|were) )?(?:the )?(?:effects?|impact|influence) of\s+", re.I)
_LEAD = re.compile(rf"^(?:(?:{_AUXILIARY})(?:\s+|$))+", re.I)
_COHORT = (
    r"(?:(?:[\w-]+(?:\s+|$)){0,4}?"
    r"(?:patients?|people|participants?|persons?|adults?|children|infants?|neonates?|adolescents?|"
    r"men|women|populations?|cohorts?|humans?|mice|rats?|animals?|volunteers?))"
)
_SCOPED_COHORT = (
    r"(?:(?:older|younger|newborn|elderly|adolescent|pediatric|paediatric|hospitali[sz]ed|adult|"
    r"healthy|young|aged|preterm|term|male|female|pregnant|postmenopausal|obese|at-risk|"
    r"symptomatic|asymptomatic)\s+){0,4}"
    r"(?:patients?|people|participants?|persons?|adults?|children|infants?|neonates?|adolescents?|"
    r"men|women|populations?|cohorts?|humans?|mice|rats?|animals?|volunteers?)"
)
_TRAILING_SCOPE = rf"\s+(?:in\s+(?={_SCOPED_COHORT}\b)|among\s+(?!other\s+things\b))"
_COMPARATOR = (
    r"\s*,?\s+(?:versus|vs\.?|compar(?:e|es|ed|ing)\s+(?:with|to)|relative\s+to|"
    r"than\s+(?:after|on|with|among|following)|(?:rather|instead)\s+than)\s+"
)
_ENDPOINT = r"\s+(?:in terms of|with respect to|with regard to|for)\s+"
_RELATION = (
    r"\s+(?:(?:is|are|was|were|be)\s+)?"
    r"(?:associated with|linked to|correlated with|predict(?:s|ed)?|"
    r"(?:affect|alter|impact|influence|improve|increase|decrease|reduce|lower|"
    r"shorten|lengthen|change|worsen|prevent|delay|raise|accelerate|prolong|give|yield|produce)(?:s|d|ed)?|"
    r"help(?:s|ed)?(?: to)?|mak(?:e|es|ing) it (?:less|more) likely(?: that)?|"
    r"protect(?:s|ed)? against|lead(?:s)? to|result(?:s|ed)? in)\s+(?!in\b)"
)
_DIRECTIONAL_FOCUS = re.compile(
    r"^(.+?)\s+(?:less|more)\s+(?:common|likely|frequent)\s+(?:after|with|on|following)\s+(.+)$",
    re.I,
)
_CONDITIONAL_COMPARISON = re.compile(
    r"^how (?:do|does|did) (?P<outcome>.+?)\s+(?:compare|differ)"
    r"(?P<when>.*?)\s+(?P<link>between|when|if|after|following)\s+(?P<arms>.+)$",
    re.I,
)
_OUTCOME_FIRST = re.compile(
    r"^(?:what happens to|how often (?:does|do|did)|what is the (?:rate|incidence|prevalence) of)\s+"
    r"(?P<outcome>.+?)\s+(?:when|if|after|following)\s+(?P<arms>.+)$",
    re.I,
)
_DIRECTIONAL_OUTCOME = re.compile(r"^(?:different|better|worse|higher|lower|more|fewer|less|greater)\s+", re.I)
_MODIFIERS = frozenset({
    "antegrade", "anterior", "arthroscopic", "bilateral", "closed", "conservative", "conventional", "delayed",
    "distal", "early", "elective", "endoscopic", "external", "immediate", "internal", "laparoscopic",
    "late", "lateral", "limited", "medial", "minimally invasive", "open", "percutaneous", "posterior", "primary",
    "proximal", "radical",
    "retrograde", "robot-assisted", "robotic", "single-stage", "staged", "standard", "subtotal",
    "total", "two-stage", "unilateral",
})
_NUMBER_WORD = (
    r"one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|"
    r"sixteen|seventeen|eighteen|nineteen|twenty(?:[- ](?:one|two|three|four|five|six|seven|eight|nine))?|"
    r"thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|several|few"
)
_NUMBER = rf"(?:\d+(?:\.\d+)?|{_NUMBER_WORD})"
_TIME = re.compile(
    r"(?P<timing>(?:within|at|after|before|over|during|by|between|through|up to|for|in)\s+"
    r"(?:(?:approximately|about|at least|at most|more than|less than|the first|the next)\s+)?"
    rf"{_NUMBER}(?:\s*(?:[-–—]|\bto\b|\band\b)\s*{_NUMBER})?[- ]"
    r"(?:minutes?|hours?|days?|weeks?|months?|years?)"
    r"(?:\s+(?:of follow[- ]?up|post[- ]?operatively|later|"
    r"(?:after|before|of|from|following)\s+[^,;?]+))?)$",
    re.I,
)
_AGE = re.compile(r"\b(?:of age|old|older|younger)\b", re.I)
_UNRESOLVED = re.compile(
    r"\b(?:it|they|these|those|this|that)\s+(?:treatment|procedure|intervention|approach|patients?|stud(?:y|ies))\b"
    r"|\b(?:the (?:same|other|usual) (?:one|approach|procedure)|like before|as above|as mentioned|the former|the latter)\b",
    re.I,
)
_CONTEXT = re.compile(
    rf"^{_COHORT}(?:\s+(?:who\s+(?:are|were)|currently|newly|previously))*"
    r"(?:\s+(?:diagnosed|hospitali[sz]ed|admitted|presenting|living|treated|enrolled))?"
    r"\s+(?P<relation>with|undergoing|having|receiving|treated for|admitted for)\s+(?P<term>.+)$",
    re.I,
)
_ENROLLMENT = frozenset({"undergoing", "having", "receiving"})


def _clean(value):
    return value.strip(" \t\n\r?!.,;:")


def _partition(text, separator):
    pattern = rf"(?i:{separator})"
    left = next(_split(text, pattern))
    if len(left) == len(text):
        return text, ""
    split_at = re.compile(pattern).match(text, len(left))
    return _clean(left), _clean(text[split_at.end():])


def _scope(text):
    if match := _FRAME.match(text):
        return _clean(match[1]), text[match.end():]
    if prefix := _TITLE_FRAME.match(text):
        lead, body = _partition(text[prefix.end():], r"\s*,\s+")
        if body and any(_partition(body, marker)[1] for marker in (_COMPARATOR, _RELATION)):
            return lead, body
    unscoped, population = _partition(text, _TRAILING_SCOPE)
    return population, unscoped


def _share_head(exposure, comparator):
    for earlier, later in ((exposure, comparator), (comparator, exposure)):
        if earlier.casefold() not in _MODIFIERS:
            continue
        for modifier in sorted(_MODIFIERS, key=len, reverse=True):
            if later.casefold().startswith(modifier + " "):
                earlier += later[len(modifier):]
                return (earlier, later) if later == comparator else (later, earlier)
    return exposure, comparator


def _comparison(text, named_effect):
    marker = r"\s+on\s+" if named_effect else _RELATION
    first, right = _partition(text, _COMPARATOR)
    if not right:
        exposure, outcome = _partition(text, marker)
        if _DIRECTIONAL_OUTCOME.match(outcome):
            endpoint, alternative = _partition(outcome, r"\s+than\s+(?!\d)")
            if alternative:
                return exposure, alternative, endpoint
        return exposure, "", outcome
    exposure, outcome = _partition(first, marker)
    if outcome:
        return exposure, right, outcome
    if focus := _DIRECTIONAL_FOCUS.match(first):
        return _clean(focus[2]), right, _clean(focus[1])
    comparator, outcome = _partition(right, marker)
    if not outcome:
        comparator, outcome = _partition(right, _ENDPOINT)
    if outcome:
        comparator = re.sub(r"\s+(?:compare|differ)$", "", comparator, flags=re.I)
    exposure, comparator = _share_head(exposure, comparator)
    return exposure, comparator, outcome


def _outcome_first(text):
    if conditional := _CONDITIONAL_COMPARISON.match(text):
        arms = conditional["arms"]
        exposure, comparison = _partition(arms, _COMPARATOR)
        if not comparison and conditional["link"].casefold() == "between":
            sides = list(_split(arms, r"(?i:\s+and\s+)"))
            if len(sides) == 2:
                exposure, comparison = (_clean(side) for side in sides)
        if comparison:
            exposure, comparison = _share_head(exposure, comparison)
            outcome = conditional["outcome"] + conditional["when"]
            return exposure, comparison, outcome
    if focus := _OUTCOME_FIRST.match(text):
        exposure, comparison = _partition(focus["arms"], _COMPARATOR)
        if comparison:
            exposure, comparison = _share_head(exposure, comparison)
        return exposure, comparison, focus["outcome"]
    return None


def _timing(text):
    match = _TIME.search(text)
    if match and match.start() > 0 and not _AGE.search(match[0]):
        return _clean(text[:match.start()]), match["timing"]
    return text, ""


def _anchors(fields):
    match = _CONTEXT.match(fields.get("population") or "")
    if not match:
        return {}
    anchor = _clean(match["term"])
    if match["relation"].casefold() in _ENROLLMENT:
        procedure, indication = _partition(anchor, r"\s+for\s+(?:an?\s+|the\s+)?")
        if indication:
            return {"population": [procedure, indication]}
    # A relative clause may contain eligibility criteria. It remains in the full population field.
    topic, _ = _partition(anchor, r"\s+(?:who|whose|that)\s+")
    return {"population": [topic]} if topic else {}


def interpret(question, fields=None):
    """Return retrieval-only fields, provenance, conservative topic anchors and uncertainty."""
    supplied = dict(fields or {})
    question = _clean(" ".join((question or "").split()))
    uncertainty = []
    detected = {}
    if question:
        population, body = _scope(question)
        if population:
            detected["population"] = population
        topical_body = _EVIDENCE.sub("", body)
        effect = _EFFECT.match(topical_body)
        body = topical_body[effect.end():] if effect else _LEAD.sub("", topical_body)
        exposure, comparison, outcome = _outcome_first(topical_body) or _comparison(body, bool(effect))
        timings = []
        for name, value in (("exposure", exposure), ("comparison", comparison), ("outcomes", outcome)):
            value, timing = _timing(_clean(value))
            if value:
                detected[name] = value
            if timing:
                timings.append(timing)
        timings = list(dict.fromkeys(timings))
        if len(timings) == 1:
            detected["time_frame"] = timings[0]
        elif timings:
            detected["time_frame"] = " AND ".join(timings)
            if not supplied.get("time_frame"):
                uncertainty.append("Multiple stated windows may apply to different concepts.")
        if _UNRESOLVED.search(question) and not (supplied.get("exposure") and supplied.get("comparison")):
            uncertainty.append("The question refers to context that may be needed to identify a concept.")
        if not any(supplied.values()) and not (population or comparison or outcome) and body == topical_body:
            if topical_body == question and " " in body:
                uncertainty.append("The question was interpreted as a single topic.")
        elif body == exposure and not (population or comparison or outcome) and _LEAD.match(topical_body):
            if not supplied.get("exposure"):
                uncertainty.append("The question did not identify a separable population, comparator or outcome.")

    result = supplied.copy()
    inferred = {name: value for name, value in detected.items() if not supplied.get(name)}
    result.update(inferred)
    source = "question" if inferred else "empty"
    if any(supplied.values()):
        source = "mixed" if inferred else "provided"
    return {"fields": result, "source": source, "uncertainties": uncertainty, "topic_anchors": _anchors(result)}
