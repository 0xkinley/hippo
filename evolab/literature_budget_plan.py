"""Plan a PubMed search with a four-query ceiling for the isolated HSRE trial."""

import re

from . import literature_adaptive as adaptive
from . import literature_search_plan as search


MAX_QUERIES = 4
_PASS_QUERIES = 2
_SUBJECTS = ("population", "exposure")
_FACETS = (*_SUBJECTS, "species", "outcomes", "comparison")
_LEAD = re.compile(
    r"^(?:(?:the |a |an )?(?:patients? (?:who )?(?:underwent|received)|"
    r"undergoing|receipt of|diagnosis of|presenting with)\s+)+",
    re.I,
)
_CONTEXT = re.compile(
    r"\s+(?:for (?:the )?(?:treatment|management|prevention) of|"
    r"among (?:patients|people|participants) with|with (?:a |the )?diagnosis of)\s+",
    re.I,
)
_JOINERS = frozenset("a an and as at by for from in into of on or the to under using via with".split())
_KEEP_PHRASE = re.compile(r"\b(?:without|no|not|only|excluding|except|in (?:vitro|vivo|situ))\b", re.I)
_DIRECTION = re.compile(r"^(?:(?:lower|higher|decreased|increased|reduced)\s+)?"
                        r"(?:rates?|risk|odds|incidence|prevalence) of\s+", re.I)


def _and(expressions):
    clauses = []
    for expression in expressions:
        if isinstance(expression, search._Group) and expression.operator == "AND":
            clauses.extend(expression.children)
        else:
            clauses.append(expression)
    return search._combine("AND", clauses)


def _rewrite(expression, transform):
    if expression is None:
        return None
    if isinstance(expression, search._Term):
        return transform(expression)
    children = tuple(_rewrite(child, transform) for child in expression.children)
    # Distinct alternatives stay distinct even if the cleanup would make them identical.
    if len(set(children)) != len(children):
        return expression
    return search._Group(expression.operator, children)


def _clean_term(term):
    text = _LEAD.sub("", term.text) or term.text
    if _KEEP_PHRASE.search(text):
        return search._Term(text)
    return _and(search._Term(clause) for clause in _CONTEXT.split(text) if clause)


def _word_term(term):
    if _KEEP_PHRASE.search(term.text):
        return term
    words = [word for word in term.text.split() if word.casefold() not in _JOINERS]
    if len(words) < 3:
        return term
    # Keep modifiers, identifiers and numeric measurements as supplied. Searching their
    # terms independently gives PubMed another route when a long phrase fails mapping.
    if any(adaptive._symbol(word) for word in words):
        return term
    return _and(search._Term(word) for word in words)


def _groups(fields, question, *, preserve_time=False):
    groups = search._groups(fields, question, preserve_time=preserve_time)
    if outcomes := fields.get("outcomes"):
        # Retain defining adjectives such as high, low or reduced within a clinical concept.
        groups["outcomes"] = search._field(outcomes, "outcome", preserve_time=preserve_time)
        groups["outcomes"] = _rewrite(groups["outcomes"], lambda term: search._Term(
            _DIRECTION.sub("", term.text) or term.text))
    return {field: _rewrite(expression, _clean_term) for field, expression in groups.items()}


def _core(groups):
    fields = tuple(field for field in (*_SUBJECTS, "species") if groups[field])
    if len(fields) < 2 and groups["outcomes"]:
        fields += ("outcomes",)
    return fields or (("comparison",) if groups["comparison"] else ())


def _with_species(groups, fields):
    if groups["species"] and "species" not in fields:
        return (*fields, "species")
    return fields


def _variant(name, family, groups, fields, rationale, *, mode="pubmed"):
    if not fields or not all(groups[field] for field in fields):
        return None
    fields = [field for field in _FACETS if field in fields]
    expression = _and(groups[field] for field in fields)
    return {"name": name, "family": family, "concepts": fields,
            "query": search._render(expression, mode), "europe_pmc_query": search._render(expression, "europe_pmc"),
            "rationale": rationale}


def _select(options, limit, *, used=()):
    selected = {}
    seen = {adaptive._canonical(query) for query in used}
    for variant in options:
        if len(selected) == limit:
            break
        if variant:
            key = adaptive._canonical(variant["query"])
            if key not in seen:
                seen.add(key)
                selected[key] = variant
    return list(selected.values())


def initial(fields, question="", *, exact_query=None, field_mode=None):
    """Return at most two starting strategies, or a single verbatim expert query."""
    if exact_query is not None:
        return search.plan(fields, question, exact_query=exact_query)
    groups = _groups(fields, question)
    focused = _groups(fields, question, preserve_time=True)
    core = _core(groups)
    specificity = (*core, "outcomes") if focused["outcomes"] and "outcomes" not in core else core
    comparison_subjects = ("population", "comparison") if groups["population"] else ("comparison",)
    comparison = _with_species(groups, comparison_subjects)
    primary = ("Search the primary subjects in the chosen citation fields." if field_mode else
               "Search the primary subjects using PubMed term mapping.")
    text = ("Match the primary concepts as phrases in the chosen citation fields." if field_mode else
            "Match the primary concepts as phrases in titles and abstracts.")
    return _select((
        _variant("core", "core", groups, core, primary, mode=field_mode or "pubmed"),
        _variant("focused", "focused", focused, specificity,
                 "Require the stated outcome and retain timing alongside the primary subjects.", mode=field_mode or "pubmed"),
        _variant("comparison", "focused", focused, comparison,
                 "Search for evidence using the stated comparator in the research context.", mode=field_mode or "pubmed"),
        _variant("text", "free_text", groups, core,
                 text, mode=field_mode or "pubmed_text"),
    ), _PASS_QUERIES)


def supplement(fields, question="", *, receipts=(), exact_query=None, field_mode=None):
    """Choose complementary strategies from the PubMed receipts and remaining budget."""
    receipts = tuple(receipts)
    signals = adaptive._signals(receipts)
    reason = "exact_query" if exact_query is not None else adaptive._decision(signals)
    result = {"reason": reason, "signals": signals, "variants": []}
    if reason in {"exact_query", "provider_unavailable", "sufficient"}:
        return result

    first = initial(fields, question, field_mode=field_mode)
    limit = min(_PASS_QUERIES, MAX_QUERIES - max(len(first), len(receipts)))
    if limit <= 0:
        return result
    groups = _groups(fields, question)
    split = {field: _rewrite(expression, _word_term) for field, expression in groups.items()}
    core = _core(groups)
    mode = field_mode or "pubmed"
    open_core = _variant("independent_terms", "adaptive", split, core,
                         "Search the primary concept words independently when phrase mapping limits coverage.", mode=mode)
    alternate = [
        _variant(f"{field}_outcome", "adaptive", groups, _with_species(groups, (field, "outcomes")),
                 "Use the stated outcome and one subject as a complementary point of entry.", mode=mode)
        for field in _SUBJECTS
    ]
    alternate.append(_variant("context_comparison", "adaptive", groups,
                              _with_species(groups, ("population", "comparison")),
                              "Look for papers grounded in the stated comparator and population.", mode=mode))
    if reason in {"empty", "sparse", "phrase_translation"}:
        alternate.insert(0, open_core)
    else:
        alternate.append(open_core)
    if signals["candidate_count"] < 5:
        alternate.extend(_variant(f"anchor_{field}", "adaptive", groups, _with_species(groups, (field,)),
                                  "Recover candidates using one stated subject anchor.", mode=mode)
                         for field in ("exposure", "population", "outcomes"))
    used = [variant["query"] for variant in first] + [receipt.get("query") for receipt in receipts]
    result["variants"] = _select(alternate, limit, used=used)
    return result
