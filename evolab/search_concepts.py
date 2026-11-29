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
_CONCEPT_BREAK = r"\s+AND\s+|;|(?<!\d),|,(?!\d)"
_ALTERNATIVE = r"\s+[oO][rR]\s+"
_COMPARATOR = r"(?:versus|vs\.?|compared with|compared to)"
_WORDS = re.compile(r"[^\W_]+(?:\.\d+)?")
_KEYWORD_EVENT = re.compile(
    r"\s+(?:within\s+\d+(?:\.\d+)?\s+(?:hours?|days?|weeks?|months?|years?)\s+of|after|following)\s+",
    re.I,
)
_GENERIC_EVENT = {"surgery", "the surgery", "treatment", "the treatment", "the procedure", "the intervention"}
_COHORT = r"(?:(?:older|young(?:er)?|elderly|adult)\s+)?(?:patients?|adults?|people|children|participants?)"
_COHORT_AGE = r"(?:\s+aged?\s+(?:at least\s+|under\s+|over\s+)?\d+(?:\s+(?:and|or)\s+(?:over|older|younger))?)?"
_COHORT_PREFIX = re.compile(rf"^{_COHORT}{_COHORT_AGE}\s+(?:with|having|undergoing|diagnosed with)\s+", re.I)
_ONLY_COHORT = re.compile(rf"{_COHORT}{_COHORT_AGE}", re.I)
_OUTCOME_WINDOW = re.compile(
    r"^(?:(?:low(?:er)?|high(?:er)?|reduced|increased)\s+)?\d+[- ‐‑–](?:hours?|days?|weeks?|months?|years?)\s+",
    re.I,
)
_SPELLING = re.compile(r"\b(\w+?)(isation|ization|isations|izations)\b", re.I)
_MOBILITY = re.compile(
    r"(?:(early)\s+(?:mobili[sz]ation|ambulation)(?: out of bed)?|mobili[sz]ation out of bed)", re.I,
)
_WORDING = {
    "exposure": r"^(?:exposure to|treatment with)\s+|\s+(?:exposure|treatment|administration)$",
    "outcomes": r"^(?:changes? in|severity of)\s+|\s+(?:severity|measurements?)$",
}
_QUALIFIERS = {
    "stress": r"oxidative|psychological|psychosocial|mechanical|physical|physiological|hemodynamic|"
              r"cellular|restraint|heat|endoplasmic reticulum|ER",
    "resistance": r"insulin|antimicrobial|antibiotic|vascular|electrical|muscular",
    "load": r"mechanical|cognitive|viral|training|hemodynamic",
}
_SPECIES = {name: group[0] for group in (
    ("mouse", "mice", "murine", "mus musculus"),
    ("rat", "rats", "rattus norvegicus"),
    ("human", "humans", "homo sapiens"),
) for name in group}


def _key(term):
    folded = term.casefold()
    return _SPECIES.get(folded, folded)


def _split(text, separator):
    """Split top-level operators while leaving quoted text, field tags and nested groups intact."""
    start = depth = 0
    for match in re.finditer(r'"[^"]*"|\[[^\]]+\]|[()]|' + separator, text):
        token = match.group()
        if token[0] in '"[':
            continue
        if token == "(":
            depth += 1
        elif token == ")":
            depth = max(0, depth - 1)
        elif depth == 0:
            yield text[start:match.start()]
            start = match.end()
    yield text[start:]


def _keyword_clauses(phrase):
    # Keep researcher-entered syntax and the scope of explicit alternatives.
    if re.search(r'["\[()]', phrase) or len(list(_split(phrase, _ALTERNATIVE))) > 1:
        return [phrase]
    clauses = _KEYWORD_EVENT.split(phrase, maxsplit=1)
    if len(clauses) == 2 and clauses[1].strip().casefold() in _GENERIC_EVENT:
        clauses.pop()
    return clauses


def _keyword_variants(term):
    if re.search(r'["\[()]', term):
        return [term]
    term = _COHORT_PREFIX.sub("", term)
    variants = [term, _SPELLING.sub(
        lambda match: match[1] + ("iz" if match[2].lower().startswith("is") else "is") + match[2][2:], term,
    )]
    if mobility := _MOBILITY.fullmatch(term):
        variants.append("early ambulation" if mobility[1] else "ambulation")
        if "ambulation" in term.casefold():
            variants.extend(("early mobilisation", "early mobilization"))
    endpoint = _OUTCOME_WINDOW.sub("", term)
    if endpoint.casefold() in {"mortality", "death"}:
        variants.extend(("mortality", "death"))
    if (match := re.fullmatch(r"(.+\bfractures?) surgery", term, re.I)):
        variants.append(match[1])
    return variants


def pubmed_query(values, *, group_each=False, question=False, keywords=False):
    """Compile searchable concept groups, optionally expanding Ask retrieval wording."""
    groups, demographics = {}, {}
    for value in values:
        text = _REVIEW_LEAD.sub("", value) if question else value
        scope = _REVIEW_SCOPE if text != value else _POPULATION_SCOPE
        if not re.search(r'["\[]', text):
            text = scope.sub(";", _INDUCED.sub(";", _RELATION.sub(";", text)))
        phrases = _split(text, _CONCEPT_BREAK)
        if keywords:
            phrases = (clause for phrase in phrases for clause in _keyword_clauses(phrase))
        for phrase in phrases:
            alternatives = {}
            for raw in _split(phrase, _ALTERNATIVE):
                raw = _QUESTION_LEAD.sub("", raw.strip().rstrip("?.!"))
                term = " ".join(re.sub(r'[^\w\s.,\'’/+%−‐‑–*"()[\]:-]', " ", raw).split()).strip(" ./-")
                if term:
                    for variant in _keyword_variants(term) if keywords else (term,):
                        alternatives.setdefault(_key(variant), variant)
            if alternatives:
                group = " OR ".join(alternatives.values())
                if group_each or len(alternatives) > 1:
                    group = f"({group})"
                target = demographics if keywords and all(_ONLY_COHORT.fullmatch(term)
                                                           for term in alternatives.values()) else groups
                target.setdefault(frozenset(alternatives), group)
    return " AND ".join((groups or demographics).values())


def _question_words(text):
    return [(_key(match.group()), match.start(), match.end()) for match in _WORDS.finditer(text)]


def _mentions(source, term):
    tokens = [_key(match.group()) for match in _WORDS.finditer(term)]
    return [(source[i][1], source[i + len(tokens) - 1][2])
            for i in range(len(source) - len(tokens) + 1)
            if tokens and [word for word, _, _ in source[i:i + len(tokens)]] == tokens]


def qualified_concept(question, term):
    """Use a qualifier explicitly attached to the concept in the question, when it is unambiguous."""
    if term.casefold() in _QUALIFIERS:
        pattern = rf"\b(?:{_QUALIFIERS[term.casefold()]})\s+{re.escape(term)}\b"
        mentions = list(re.finditer(r"\b" + re.escape(term) + r"\b", question, re.I))
        qualified = list(re.finditer(pattern, question, re.I))
        if len(mentions) == len(qualified) and len({match.group().casefold() for match in qualified}) == 1:
            return qualified[0].group()
    return term


def _field_terms(text):
    return [term.strip() for group in _split(text, _CONCEPT_BREAK) for term in _split(group, _ALTERNATIVE) if term.strip()]


def _list_connector(question, source, left, right):
    between = [question[min(a_end, b_end):max(a_start, b_start)]
               for a_start, a_end in _mentions(source, left) for b_start, b_end in _mentions(source, right)
               if a_end < b_start or b_end < a_start]
    if any(re.fullmatch(r"\s*,?\s*or\s+(?:(?:lower|higher|reduced|reduce|improved|improve|increased|in)\s+){0,2}",
                        text, re.I) for text in between):
        return "OR"
    return "," if any(re.fullmatch(r"\s*,\s*", text) for text in between) else "AND"


def draft_fields(question, fields):
    """Anchor structured suggestions in the question and preserve the stated alternatives."""
    source = _question_words(question)
    checked = dict(fields)
    omitted = set()
    exposure = re.sub(rf"\s+(?:{_COMPARATOR}|together with)\s+", ", ", fields["exposure"], flags=re.I)
    if re.search(r"\s+together$", exposure, re.I):
        exposure = re.sub(r"\s+and\s+", ", ", re.sub(r"\s+together$", "", exposure, flags=re.I), flags=re.I)
    exposures = [qualified_concept(question, term) for term in _field_terms(exposure)]
    if any(not _mentions(source, term) for term in _field_terms(checked["comparison"])):
        omitted.add("comparison")
        checked["comparison"] = ""
    # A named comparator sometimes comes back as the second exposure.
    for term in exposures[:]:
        if any(re.search(rf"\b{_COMPARATOR}\s*$", question[:start], re.I)
               for start, _ in _mentions(source, term)):
            checked["comparison"] = checked["comparison"] or term
            if _key(term) in {_key(item) for item in _field_terms(checked["comparison"])}:
                exposures.remove(term)
    for field, value in fields.items():
        if field == "comparison":
            terms = _field_terms(checked[field])
        elif field == "exposure":
            terms = exposures
        else:
            terms = _field_terms(value)
        if field in _WORDING:
            terms = [term if _mentions(source, term) else re.sub(_WORDING[field], "", term, flags=re.I).strip()
                     for term in terms]
        if any(not _mentions(source, term) for term in terms):
            if field in _WORDING:
                raise ValueError("The AI suggestion added a detail that does not appear in your question.")
            omitted.add(field)
            checked[field] = ""
            continue
        if field in {"exposure", "outcomes", "species", "population"}:
            connectors = [_list_connector(question, source, left, right) for left, right in zip(terms, terms[1:])]
            # In a comma-delimited list ending in “or”, the earlier commas introduce alternatives too.
            for i in range(len(connectors) - 2, -1, -1):
                if connectors[i] == "," and connectors[i + 1] == "OR":
                    connectors[i] = "OR"
            joined = []
            for i, term in enumerate(terms):
                if i and connectors[i - 1] == "OR":
                    joined[-1].append(term)
                else:
                    joined.append([term])
            checked[field] = ", ".join(" OR ".join(group) for group in joined)
    if re.search(_ALTERNATIVE, question) and not any(re.search(_ALTERNATIVE, value) for value in checked.values()):
        raise ValueError("The AI suggestion missed an alternative in the question. Enter the alternatives or try again.")
    return checked, sorted(omitted)


def unresolved_concepts(fields):
    return list(dict.fromkeys(term for field in ("exposure", "outcomes") for term in _field_terms(fields[field])
                              if term.casefold() in _QUALIFIERS))


def induced_outcome(question, outcome):
    """Return the stated agent and outcome for an explicit single-name induced effect."""
    if match := re.fullmatch(_INDUCING_AGENT + r"(?P<outcome>.+)", outcome, re.I):
        if re.search(r"(?<!\w)" + re.escape(outcome) + r"\b", question, re.I):
            return qualified_concept(question, match["agent"]), match["outcome"]
    if outcome and (match := re.search(_INDUCING_AGENT + re.escape(outcome) + r"\b", question, re.I)):
        return qualified_concept(question, match["agent"]), outcome
    return "", outcome
