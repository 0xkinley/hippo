"""Form an editable PubMed query from concepts in a research question."""

import re


_REVIEW_LEAD = re.compile(
    r"^(?:what (?:is|does) (?:the )?(?:published |current |clinical )?evidence "
    r"(?:say |show )?(?:of|for|on|about)|(?:a )?(?:systematic |literature |scoping )?review of)\s+",
    re.I,
)
_QUESTION_LEAD = re.compile(
    r"^(?:(?:what|how|whether|does|do|did|can|could|would|will|may|might|is|are|was|were|has|have|had|"
    r"the|a|an|about)(?:\s+|$)|(?:effects? (?:of|on)|exposure to)(?:\s+|$))+",
    re.I,
)
_RELATION = re.compile(
    r"(?<!\S)(?:(?:is|are|was|were)\s+)?(?:associated\s+with|compared\s+(?:with|to)|"
    r"protect(?:s|ed|ing)?(?:\s+against)?|worsen(?:s|ed|ing)?|affect(?:s|ed|ing)?|"
    r"impact(?:s|ed|ing)?|influenc(?:e|es|ed|ing)|improv(?:e|es|ed|ing)|"
    r"increas(?:e|es|ed|ing)|decreas(?:e|es|ed|ing)|reduc(?:e|es|ed|ing))(?=\s|[?,.;]|$)(?!\s+in\b)",
    re.I,
)
_INDUCED = re.compile(r"[-‐‑–]induced(?=\s)", re.I)
_INDUCING_AGENT = r"(?<!\w)(?P<agent>[\w][\w./+−-]*)" + _INDUCED.pattern + r"\s+"
_POPULATION_SCOPE = re.compile(
    r"(?:^|\s+)(?:in|among)\s+(?=(?:(?:adult|aged|older|young|male|female)\s+)*"
    r"(?:mice|rats|humans|patients|adults|children|participants|animals)\b|(?:mouse|rat|human)(?=\s*[?,.;]?$))",
    re.I,
)
_REVIEW_SCOPE = re.compile(r"\s+(?:in|among)\s+(?!vitro\b|vivo\b|situ\b)", re.I)
_SPECIES = {name: group[0] for group in (
    ("mouse", "mice", "murine", "mus musculus"),
    ("rat", "rats", "rattus norvegicus"),
    ("human", "humans", "homo sapiens"),
) for name in group}


def _key(term):
    folded = term.casefold()
    return _SPECIES.get(folded, folded)


def pubmed_query(values, *, group_each=False, question=False):
    """Keep noun phrases intact and remove connective prose between search concepts."""
    groups = {}
    for value in values:
        text = _REVIEW_LEAD.sub("", value) if question else value
        scope = _REVIEW_SCOPE if text != value else _POPULATION_SCOPE
        text = scope.sub(";", _INDUCED.sub(";", _RELATION.sub(";", text)))
        for phrase in re.split(r"\s+AND\s+|[,;]", text):
            alternatives = {}
            for raw in re.split(r"\s+or\s+", phrase, flags=re.I):
                raw = _QUESTION_LEAD.sub("", raw.strip().rstrip("?.!"))
                term = " ".join(re.findall(r"[\w][\w.'’/+%−-]*", raw)).strip(" ./-")
                if term:
                    alternatives.setdefault(_key(term), term)
            if alternatives:
                group = " OR ".join(alternatives.values())
                if group_each or len(alternatives) > 1:
                    group = f"({group})"
                groups.setdefault(frozenset(alternatives), group)
    return " AND ".join(groups.values())


def induced_outcome(question, outcome):
    """Return the stated agent and outcome for an explicit single-name induced effect."""
    if match := re.fullmatch(_INDUCING_AGENT + r"(?P<outcome>.+)", outcome, re.I):
        if re.search(r"(?<!\w)" + re.escape(outcome) + r"\b", question, re.I):
            return match["agent"], match["outcome"]
    if outcome and (match := re.search(_INDUCING_AGENT + re.escape(outcome) + r"\b", question, re.I)):
        return match["agent"], outcome
    return "", outcome
