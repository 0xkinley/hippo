"""Plan a bounded second pass for the isolated literature search experiment."""

from itertools import combinations
from statistics import mean
import re

from . import literature_search_plan as search


_SPARSE = 20
_ANCHOR_ONLY = 5
_MAX_QUERIES = 2
_TOP_DEPTH = 10
_OVERLAP = .65
_PHRASE_WARNINGS = {"quotedphrasesnotfound", "phrasesnotfound", "unmapped_phrases"}
_BOUNDARY = re.compile(
    r"\s+(?:who (?:were |are )?|with (?:an? |the )?(?:history|diagnosis|evidence) of |"
    r"assessed (?:with|by|using) |measured (?:with|by|using) |reported (?:as|by) |"
    r"based on |admitted for |receiving |undergoing |exposed to |treated with |"
    r"in (?:patients|participants|subjects) |at the time of |following |during |before |after |using )",
    re.I,
)
_CONNECTORS = frozenset("a an the at and about among as between by for from in into of on or out that "
                        "through to under with without were was is are have has had who whose".split())
_GENERAL = frozenset("adult adults case cases clinical cohort comparison control controls data effect effects "
                     "group groups hospital hospitals human humans individual individuals intervention "
                     "interventions model models participant participants patient patients people "
                     "population populations procedure procedures research results routine sample samples "
                     "standard studies study subject subjects treatment treatments usual".split())


def _signals(receipts):
    successful = [receipt for receipt in receipts if receipt.get("status") in {"complete", "partial"}
                  and receipt.get("outcome") != "undetermined"]
    lists = [receipt.get("ids") or () for receipt in successful]
    top_sets = [set(ids[:_TOP_DEPTH]) for ids in lists if ids]
    overlap = mean(len(left & right) / len(left | right) for left, right in combinations(top_sets, 2)) \
        if len(top_sets) > 1 else 0
    return {
        "completed_queries": len(successful),
        "unsuccessful_queries": len(receipts) - len(successful),
        "candidate_count": len({item for ids in lists for item in ids}),
        "phrase_warning_queries": sum(
            bool({name.casefold() for name in (receipt.get("warnings") or {})} & _PHRASE_WARNINGS)
            for receipt in successful
        ),
        "capped": any(receipt.get("capped") for receipt in successful),
        "mean_top_overlap": round(overlap, 4),
    }


def _decision(signals):
    if not signals["completed_queries"]:
        return "provider_unavailable"
    if not signals["candidate_count"]:
        return "empty"
    if signals["candidate_count"] < _SPARSE:
        return "sparse"
    if signals["phrase_warning_queries"]:
        return "phrase_translation"
    if signals["capped"]:
        return "capped_overlap" if signals["mean_top_overlap"] >= _OVERLAP else "capped"
    if signals["mean_top_overlap"] >= _OVERLAP:
        return "overlap"
    return "sufficient"


def _symbol(token):
    letters = [char for char in token if char.isalpha()]
    return any(char.isdigit() for char in token) or bool(letters) and (
        any("α" <= char.lower() <= "ω" for char in token)
        or "+" in token or "/" in token or (len(letters) > 1 and all(char.isupper() for char in letters))
    )


def _informativeness(token):
    normalized = token.casefold()
    if normalized in _CONNECTORS or token.isdecimal():
        return 0
    if normalized in _GENERAL:
        return .25
    return 1 + min(len(token), 12) / 24 + _symbol(token)


def _short_term(term):
    words = term.text.split()
    if len(words) < 5:
        return term
    protected = {word for word in words if _symbol(word)}
    clauses = _BOUNDARY.split(term.text)
    windows = []
    for clause in clauses:
        terms = clause.split()
        for start, token in enumerate(terms):
            if token.casefold() in _CONNECTORS:
                continue
            for end in range(start + 1, min(len(terms), start + 4) + 1):
                span = terms[start:end]
                if span[-1].casefold() in _CONNECTORS or not protected.issubset(span):
                    continue
                score = sum(_informativeness(word) for word in span)
                if score >= 2:
                    windows.append((score, span))
    if not windows:
        return term
    _, span = max(windows, key=lambda window: window[0])
    return search._Term(" ".join(span))


def _shorten(expression):
    if not isinstance(expression, search._Group):
        return _short_term(expression) if expression is not None else None
    children = tuple(_shorten(child) for child in expression.children)
    # If two explicit branches shrink to the same phrase, keep their distinctions.
    if len(set(children)) != len(children):
        return expression
    return search._Group(expression.operator, children)


def _canonical(query):
    return " ".join((query or "").split()).casefold()


def adapt(fields, question="", *, receipts=(), exact_query=None, limit=_MAX_QUERIES):
    """Return additional query variants and the observed reason for the second pass."""
    if type(limit) is not int or not 0 <= limit <= _MAX_QUERIES:
        raise ValueError(f"Adaptive search accepts zero to {_MAX_QUERIES} additional queries.")
    receipts = list(receipts)
    signals = _signals(receipts)
    reason = "exact_query" if exact_query is not None else _decision(signals)
    response = {"reason": reason, "signals": signals, "variants": []}
    if not limit or reason in {"exact_query", "provider_unavailable", "sufficient"}:
        return response

    groups = search._groups(fields, question)
    compact = {field: _shorten(expression) for field, expression in groups.items()}
    first_plan = search.plan(fields, question)
    used_pubmed = {_canonical(item["query"]) for item in first_plan}
    used_europe = set()
    for receipt in receipts:
        provider = receipt.get("provider", "PubMed").casefold().replace(" ", "")
        seen = used_europe if provider == "europepmc" else used_pubmed
        seen.add(_canonical(receipt.get("query")))

    primary = tuple(field for field in ("population", "exposure", "outcomes", "species") if groups[field])[:2]
    alternate = ("exposure", "outcomes")
    choices = [
        ("compact", primary, compact, "Search shorter phrases from the primary concepts."),
        ("alternate", alternate, compact, "Combine the exposure and outcome to vary the facets searched."),
        ("comparator", ("population", "comparison"), compact, "Combine the population and the stated comparison."),
        ("model", ("exposure", "species"), compact, "Combine the exposure and the stated research model."),
    ]
    if reason not in {"empty", "sparse", "phrase_translation"}:
        choices[0], choices[1] = choices[1], choices[0]
    if signals["candidate_count"] < _ANCHOR_ONLY:
        choices.extend((f"anchor_{field}", (field,), compact, "Search one subject anchor directly.")
                       for field in ("population", "exposure"))

    for name, facets, expressions, rationale in choices:
        if not facets or not all(expressions[field] is not None for field in facets):
            continue
        expression = search._combine("AND", (expressions[field] for field in facets))
        pubmed = search._render(expression, "pubmed")
        europe = search._render(expression, "europe_pmc")
        pubmed_key, europe_key = _canonical(pubmed), _canonical(europe)
        if pubmed_key in used_pubmed:
            continue
        response["variants"].append({
            "name": f"adaptive_{name}",
            "family": "adaptive",
            "query": pubmed,
            "europe_pmc_query": None if europe_key in used_europe else europe,
            "concepts": list(facets),
            "rationale": rationale,
        })
        used_pubmed.add(pubmed_key)
        used_europe.add(europe_key)
        if len(response["variants"]) == limit:
            break
    return response
