"""Plan bounded lexical discovery from the grounded roles of an HSRE graph."""

from copy import deepcopy
from itertools import zip_longest
import re

from . import literature_adaptive as adaptive
from . import literature_search_plan as search


_MAX_ROUTES = 4
_MAX_QUERY_LENGTH = 850
_MAX_ALIAS_LENGTH = 180
_LOOKUP = re.compile(r"\b(?:pmids?|pmc\d+|\d{6,12}|pubmed\s+id|10\.\d{4,9}/\S+|doi\s*:)\b|"
                     r"\[\s*(?:uid|pmid)\s*\]", re.I)
_BOOLEAN = re.compile(r"\b(?:AND|OR|NOT)\b")
_POPULATION_OPENING = re.compile(
    r"^(?:(?:adult|older|younger|elderly|male|female|human)\s+)?"
    r"(?:patients?|people|adults?|persons?|participants?|children|subjects?|men|women)\s+"
    r"(?:whose\s+|who\s+(?:(?:have|had|has|experienced|developed)\s+)?|living with\s+)", re.I,
)
_RETRIEVAL_QUALIFIER = re.compile(
    r"\s+(?:that (?:is|was|were|are) |(?:(?:is|was|are|were) )?no longer (?:responds?|responding|controlled|controls?)\b|"
    r"(?:despite|previously treated with|after failure of|who were|whose symptoms)\b)", re.I,
)
_WORDY_OPENING = re.compile(
    r"^(?:(?:treatment plan (?:with|of|for)|management plan (?:with|of|for)|"
    r"methods? (?:for|of)|(?:operation|procedure|surgery) to|using|performing|undergoing|"
    r"(?:chance|frequency|occurrence|need|evidence) (?:of|for))\s+)+", re.I,
)
_ACTION = re.compile(r"^(remove|removing|repair|repairing|replace|replacing|implant|implanting|drain|draining|"
                     r"excise|excising|reconstruct|reconstructing|insert|inserting)\s+(?:the\s+|an?\s+)?(.+)$", re.I)
_POPULATION_MODIFIER = re.compile(r"^(?:(?:first|index|initial|recent|newly diagnosed)\s+)+|\s+(?:episodes?|cases?)$", re.I)
_HYPHENATED_WORDS = re.compile(r"(?<=[a-z])[-‐‑](?=[a-z])")
_NOMINAL = {
    "remove": "removal", "removing": "removal", "repair": "repair", "repairing": "repair",
    "replace": "replacement", "replacing": "replacement", "implant": "implantation", "implanting": "implantation",
    "drain": "drainage", "draining": "drainage", "excise": "excision", "excising": "excision",
    "reconstruct": "reconstruction", "reconstructing": "reconstruction", "insert": "insertion", "inserting": "insertion",
}
_VAGUE = frozenset({"adult", "adults", "children", "human", "humans", "men", "women", "medication", "medications", "medicine",
                    "medicines", "medical care", "surgery", "surgical treatment", "usual treatment", "usual management",
                    "newer operation", "the usual one", "operative treatment", "nonsurgical treatment", "condition"})
_TOPICAL_ROLES = frozenset({"population", "condition", "context", "species", "strain", "intervention", "exposure", "mediator",
                            "measurement_method", "comparator", "reference_standard", "outcome"})
_POPULATION_ROLES = frozenset({"population", "condition", "context"})
_PAIRABLE = frozenset({"compares_with", "affects", "associated_with", "uses_reference_standard", "evaluates", "measured_by",
                       "mediates", "occurs_in", "has_characteristic"})


def _plain(value, *, population=False):
    if not isinstance(value, str) or len(value) > _MAX_ALIAS_LENGTH or _LOOKUP.search(value):
        return ""
    # Graph and resolver strings are data, never PubMed operators or field tags.
    value = _BOOLEAN.sub(lambda match: match[0].lower(), value)
    value = search._compact(value, "population" if population else "entity")
    return value if value.casefold() not in _VAGUE else ""


def _entity_terms(entity, roles, resolver):
    label = entity["label"]
    population = bool(roles & _POPULATION_ROLES)
    original = _plain(label, population=population)
    if not original:
        return []

    # Keep both the lifted scientific phrase and a less restrictive route.
    candidate = _POPULATION_OPENING.sub("", original) if population else original
    if population:
        candidate = _RETRIEVAL_QUALIFIER.split(candidate, maxsplit=1)[0]
    candidate = _plain(_WORDY_OPENING.sub("", candidate)) or original
    compact = adaptive._short_term(search._Term(candidate)).text
    options = []
    if match := _ACTION.fullmatch(candidate):
        verb, subject = match.groups()
        if len(subject.split()) <= 6:
            options.append((f"{subject} {_NOMINAL[verb.casefold()]}", "lexical_nominalization", "equivalent"))
    if population:
        core = _POPULATION_MODIFIER.sub("", candidate)
        if core != candidate and _plain(core):
            options.append((core, "population_eligibility_relaxed", "broader"))
    options.append((candidate, "grounded_clause" if candidate != original else "graph_label",
                    "broader" if candidate != original else "source"))
    # Preserve known symbols and qualifiers in the source phrase. A shorter
    # expression is a discoverability relaxation, even if it maps to the same MeSH term.
    if compact != candidate:
        options.append((compact, "grounded_phrase_window", "broader"))
    options.append((original, "graph_label", "source"))
    if not any(adaptive._symbol(word) for word in candidate.split()):
        options.append((_HYPHENATED_WORDS.sub(" ", candidate), "hyphenation_variant", "equivalent"))

    resolved = []
    if resolver:
        for alias in resolver(deepcopy(entity)) or ():
            if (isinstance(alias, dict) and alias.get("relation") == "equivalent"
                    and isinstance(alias.get("source"), str) and alias["source"].strip()):
                term = _plain(alias.get("term"))
                if term:
                    resolved.append((term, alias["source"].strip(), "equivalent"))
                if len(resolved) == 2:
                    break

    terms = {}
    for spelling, source, relation in [*resolved, *options]:
        term = _plain(spelling)
        if term and term.casefold() not in terms:
            terms[term.casefold()] = {"term": term, "source": source, "relation": relation}
        if len(terms) == 4:
            break
    return list(terms.values())


def _frame_options(frame, relations, terms):
    def role_ids(*roles):
        return tuple(dict.fromkeys(row["entity_id"] for role in roles for row in frame["role_bindings"]
                                   if row["role"] == role and row["entity_id"] in terms))

    context = role_ids("condition", "population", "context")[:1]
    mediator = role_ids("mediator")[:1]
    active = role_ids("intervention", "exposure", "measurement_method")[:2] or mediator
    comparator = role_ids("comparator", "reference_standard")[:2]
    outcomes = role_ids("outcome")[:1]
    model = role_ids("species", "strain")[:1]
    pairs = []
    if context and active:
        pairs.append(("context_primary", (context, active)))
    elif active and (outcomes or comparator):
        pairs.append(("primary_endpoint", (active, outcomes or comparator)))
    if context and (comparator or outcomes):
        pairs.append(("complement", (context, comparator or outcomes)))
    if active and outcomes:
        pairs.append(("primary_endpoint", (active, outcomes)))
    if mediator and mediator != active and outcomes:
        pairs.append(("mediator_endpoint", (mediator, outcomes)))
    if context and comparator and outcomes:
        pairs.append(("context_endpoint", (context, outcomes)))
    if active and comparator:
        pairs.append(("direct_comparison", (active, comparator)))
    for identifier in frame.get("relations", ()):
        relation = relations[identifier]
        left, right = relation["subject"], relation["object"]
        if (relation["status"] != "unresolved" and relation["predicate"] in _PAIRABLE
                and left in terms and right in terms and left != right):
            pairs.append(("scoped_relationship", ((left,), (right,))))
    if anchor := context or active or comparator or outcomes:
        pairs.append(("anchor_recovery", (anchor,)))

    for family, groups in pairs:
        # A named model is a separate AND facet, except when it is already the route's target.
        if model and not any(model[0] in group for group in groups):
            groups += (model,)
        yield family, tuple(dict.fromkeys(groups))
    if model and not pairs:
        yield "model_anchor", (model,)


def _render_route(groups, terms, *, compact_only=False):
    def alternatives(group):
        normalized = (row["term"] for identifier in group for row in terms[identifier][:1 if compact_only else 4])
        return search._combine("OR", (search._term_variants(text) for text in dict.fromkeys(normalized)))

    return search._combine("AND", (alternatives(group) for group in groups))


def routes(graph, *, term_resolver=None, limit=4):
    """Return at most four distinct lexical routes from one reviewed, immutable graph.

    An optional resolver receives a copy of a grounded entity and may return records
    of the form ``{"term": label, "source": provenance, "relation": "equivalent"}``.
    Resolved entities remain searchable when uncertainty is about their role or scope.
    """
    if type(limit) is not int or not 0 <= limit <= _MAX_ROUTES:
        raise ValueError(f"Lexical discovery accepts zero to {_MAX_ROUTES} routes.")
    if not limit:
        return []
    bindings = {}
    for frame in graph["frames"]:
        for item in frame["role_bindings"]:
            bindings.setdefault(item["entity_id"], set()).add(item["role"])

    terms, omissions = {}, []
    for entity in graph["entities"]:
        identifier = entity["id"]
        roles = bindings.get(identifier, set())
        if entity["status"] == "unresolved":
            omissions.append({"entity_id": identifier, "reason": "unresolved_entity"})
        elif roles and not roles & _TOPICAL_ROLES:
            omissions.append({"entity_id": identifier, "reason": "outside_lexical_discovery"})
        elif alternatives := _entity_terms(entity, roles, term_resolver):
            terms[identifier] = alternatives
        else:
            omissions.append({"entity_id": identifier, "reason": "no_specific_safe_lexical_term"})

    relations = {row["id"]: row for row in graph["relations"]}
    options_by_frame = [[(frame["id"], family, groups) for family, groups in _frame_options(frame, relations, terms)]
                        for frame in graph["frames"]]
    options = [item for group in zip_longest(*options_by_frame) for item in group if item is not None]
    if not options and terms:
        options = [(None, "anchor_recovery", ((identifier,),)) for identifier in terms]

    results, seen = [], set()
    constraints = [{"constraint_id": row["id"], "target": row["target"], "kind": row["kind"],
                    "reason": "omitted_from_broad_discovery"} for row in graph["constraints"]]
    for frame_id, family, groups in options:
        expression = _render_route(groups, terms)
        query = search._render(expression, "pubmed")
        compact_only = len(query) > _MAX_QUERY_LENGTH
        if compact_only:
            expression = _render_route(groups, terms, compact_only=True)
            query = search._render(expression, "pubmed")
        canonical = adaptive._canonical(query)
        signature = frozenset(frozenset(group) for group in groups)
        if len(query) > _MAX_QUERY_LENGTH or canonical in seen or signature in seen:
            continue
        seen.update((canonical, signature))
        entities = tuple(dict.fromkeys(identifier for group in groups for identifier in group))
        used_terms = {identifier: terms[identifier][:1] if compact_only else terms[identifier]
                      for identifier in entities}
        results.append({
            "name": f"grounded_{len(results) + 1}_{family}", "family": family, "query": query,
            "europe_pmc_query": search._render(expression, "europe_pmc"), "concepts": list(entities),
            "entity_ids": list(entities), "frame_ids": [frame_id] if frame_id else [], "terms": used_terms,
            "relaxations": [*omissions, *constraints,
                            *({"entity_id": identifier, "reason": "outside_this_route"}
                              for identifier in terms if identifier not in used_terms)],
            "rationale": "Search independent combinations of grounded scientific terms and declared alternatives.",
        })
        if len(results) == limit:
            break
    return results
