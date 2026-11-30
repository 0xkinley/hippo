"""Plan complementary lexical searches without editing a confirmed research protocol."""

from dataclasses import dataclass
import re
import unicodedata

from . import search_concepts


_FIELDS = ("population", "exposure", "outcomes", "comparison", "species")
_OR = r"\s+OR\s+|\s+or\s+"
_AND = r"\s+AND\s+|;|(?<!\d),|,(?!\d)"
_WORDS = re.compile(r"[\w]+", re.UNICODE)
_DEMOGRAPHIC = re.compile(
    r"^(?:(?:\d+(?:\s*[-–]\s*\d+)?[ -](?:years?[ -]old|y/o)\s+(?:men|women|males?|females?|patients?|adults?)"
    r"|(?:older |younger |elderly |adult |adolescent )?(?:people|persons?|patients?|participants?|adults?|children|infants|"
    r"men|women|males?|females?|subjects?)(?:\s+(?:aged?|ages?)\s*(?:[<>≤≥=]+\s*|under |over |at least )?"
    r"\d+(?:(?:\s*[-–]\s*|\s+to\s+)\d+|\s+and\s+(?:over|older|younger|under))?(?:\s+years?(?:\s+old)?)?)?)"
    r"(?:\s*,?\s+(?:diagnosed|admitted|hospitali[sz]ed|living|presenting|treated|enrolled))?"
    r"\s+(?:with|for|in|undergoing|receiving)\s+)",
    re.I,
)
_INTRO = re.compile(
    r"^(?:(?:the|an?|effects? of|impact of|use of|risk of|rates? of|changes? in|incidence of|"
    r"prevalence of|probability of|likelihood of|accuracy of|history of|administration of|"
    r"exposure to|treatment with|assessment of|treatment using|therapy with|presence of|"
    r"risk for|receipt of)\s+)+",
    re.I,
)
_TIME = re.compile(
    r"(?<![\w.])(?P<scope>(?:within |at |after |during |over |for |before |by |between |up to |in the first |first |past |"
    r"previous |at least |no more than )(?:(?:a|an|the)\s+)?)?\d+(?:\.\d+)?"
    r"(?:(?:\s*[-–]\s*|\s+(?:to|and)\s+)\d+(?:\.\d+)?)?"
    r"(?P<separator>[ ‐‑–-]+)(?:minutes?|hours?|days?|weeks?|months?|years?)"
    r"(?:\s+(?:of follow[ -]?up|of age|postoperatively|later|afterwards|after treatment|before treatment|"
    r"period|interval|window))?\b",
    re.I,
)
_OUTCOME_LEAD = re.compile(
    r"^(?:low(?:er)?|high(?:er)?|increased|decreased|improved|reduced|new(?:ly diagnosed)?|subsequent)\s+",
    re.I,
)
_EMPTY = {
    "and", "not", "or", "people", "persons", "participants", "patients", "subjects",
    "study participants", "studies", "results", "outcome", "outcomes", "usual care",
    "standard care", "control", "controls", "comparison group", "no treatment", "none",
}
_ACRONYM = re.compile(r"^(.+?)\s*\(([A-Z][A-Z\d-]{1,11})\)$")
_SPELLING = re.compile(r"\b(\w+?)(isation|ization|isations|izations|ising|izing)\b", re.I)


@dataclass(frozen=True)
class _Term:
    text: str


@dataclass(frozen=True)
class _Group:
    operator: str
    children: tuple


def _combine(operator, children):
    terms = tuple(dict.fromkeys(child for child in children if child is not None))
    if not terms:
        return None
    if len(terms) == 1:
        return terms[0]
    return _Group(operator, terms)


def _compact(value, field, *, preserve_time=False):
    text = unicodedata.normalize("NFKC", value).replace("’", "'")
    text = " ".join(text.strip(" \"'?!,.;").split())
    text = _DEMOGRAPHIC.sub("", text) if field == "population" else text
    text = _INTRO.sub("", text)
    if field != "species" and not preserve_time:
        # Retain attached numeric modifiers that can name the measurement itself.
        # A preceding temporal connector identifies timing that broad searches can relax.
        text = _TIME.sub(lambda match: " " if match["scope"] or match["separator"].isspace()
                         else match[0], text)
        text = re.sub(r"\s+(?:after|before|during|following)\s+(?:the\s+)?(?:procedure|intervention|event|"
                      r"treatment|surgery)\s*$", "", text, flags=re.I)
    if field == "outcomes":
        text = _OUTCOME_LEAD.sub("", text.strip())
    text = re.sub(r"[^\w\s'./+%()=<>≤≥α-ωΑ-Ω−‐‑–-]", " ", text)
    text = " ".join(text.split()).strip(" ./,;:-")
    return text if _WORDS.search(text) and text.casefold() not in _EMPTY and not text.isdecimal() else ""


def _term_variants(value):
    if match := _ACRONYM.fullmatch(value):
        phrase, short = match.groups()
        initials = "".join(word[0] for word in _WORDS.findall(phrase) if word.casefold() not in {"and", "for", "of", "the"})
        if initials.casefold() == short.replace("-", "").casefold():
            return _combine("OR", (_Term(phrase), _Term(short)))
    # Retain variant names and molecular notation, but keep prose parentheses out of the query grammar.
    text = " ".join(value.replace("(", " ").replace(")", " ").split())
    if not text:
        return None
    spelling = _SPELLING.sub(lambda m: m[1] + ("iz" if m[2].lower().startswith("is") else "is") + m[2][2:], text)
    return _combine("OR", (_Term(text), _Term(spelling)))


def _field(value, field, *, preserve_time=False):
    """Group researcher-supplied alternatives before assembling provider syntax."""
    value = value.strip()
    if value.startswith("(") and value.endswith(")"):
        # Parentheses around an entire field can be unwrapped. Inner ones may carry assay or variant text.
        depth = 0
        for position, char in enumerate(value):
            depth += (char == "(") - (char == ")")
            if depth == 0:
                if position == len(value) - 1:
                    return _field(value[1:-1], field, preserve_time=preserve_time)
                break
    for operator, separator in (("OR", _OR), ("AND", _AND)):
        parts = tuple(search_concepts._split(value, separator))
        if len(parts) > 1:
            return _combine(operator, (_field(part, field, preserve_time=preserve_time) for part in parts))
    return _term_variants(_compact(value, field, preserve_time=preserve_time))


def _render(expression, provider):
    if isinstance(expression, _Group):
        return "(" + (" " + expression.operator + " ").join(_render(child, provider) for child in expression.children) + ")"
    text = expression.text
    if provider == "europe_pmc":
        return f'"{text}"'
    if provider == "pubmed_text":
        return f'"{text}"[Title/Abstract]'
    if provider == "pubmed_title":
        return f'"{text}"[Title]'
    # Keep terms untagged for PubMed's automatic subject and MeSH mappings.
    return "(" + text + ")"


def _groups(fields, question, *, preserve_time=False):
    groups = {name: _field(fields.get(name) or "", name, preserve_time=preserve_time) for name in _FIELDS}
    # A question without supplied fields can still yield useful clauses, without inventing terms.
    if not any(groups.values()) and question.strip():
        question = search_concepts._QUESTION_LEAD.sub("", search_concepts._REVIEW_LEAD.sub("", question))
        clauses = search_concepts._RELATION.split(question)
        groups["exposure"] = _field(clauses[0], "exposure", preserve_time=preserve_time)
        if len(clauses) > 1:
            groups["outcomes"] = _field(" ".join(clauses[1:]), "outcomes", preserve_time=preserve_time)
    return groups


def plan(fields, question="", *, exact_query=None):
    """Return up to four strategies. Explicit PubMed expressions run verbatim."""
    if exact_query is not None:
        if not isinstance(exact_query, str) or not exact_query.strip():
            raise ValueError("Enter a PubMed query.")
        return [{
            "name": "exact", "family": "explicit", "query": exact_query, "europe_pmc_query": None,
            "concepts": [], "rationale": "Run the researcher-provided PubMed expression verbatim.",
        }]

    groups = _groups(fields, question)
    focused_groups = _groups(fields, question, preserve_time=True)
    active = [name for name in ("population", "exposure", "outcomes", "species") if groups[name] is not None]
    if not active and groups["comparison"] is not None:
        active = ["comparison"]
    core = [name for name in ("population", "exposure", "species") if name in active]
    if len(core) < 2 and "outcomes" in active:
        core.append("outcomes")
    outcome_context = next((name for name in ("population", "exposure", "species") if name in active), None)
    outcome = [outcome_context, "outcomes"] if outcome_context and "outcomes" in active else []
    if not outcome and len(core) > 2:
        outcome = [name for name in core if name != "species"]
    complement = ("outcome", "focused", outcome, "pubmed", "Search the outcome with a population or intervention anchor.")
    if not outcome and "comparison" not in active and groups["comparison"] and outcome_context:
        complement = ("comparison", "focused", [outcome_context, "comparison"], "pubmed",
                      "Search the stated comparator with a population or intervention anchor.")

    definitions = (
        ("core", "core", core, "pubmed", "Search the primary intervention and population concepts with PubMed term mapping."),
        ("focused", "focused", active, "pubmed", "Combine the reported concepts and keep their numeric timing qualifiers."),
        complement,
        ("text", "free_text", core or active, "pubmed_text", "Search the primary concepts directly in titles and abstracts."),
    )
    variants = []
    seen = set()
    for name, family, concepts, mode, rationale in definitions:
        strategy_groups = focused_groups if name == "focused" else groups
        expression = _combine("AND", (strategy_groups[concept] for concept in concepts))
        if expression is None:
            continue
        query = _render(expression, mode)
        if query.casefold() not in seen:
            seen.add(query.casefold())
            variants.append({"name": name, "family": family, "query": query, "concepts": concepts,
                             "europe_pmc_query": _render(expression, "europe_pmc"), "rationale": rationale})
    return variants
