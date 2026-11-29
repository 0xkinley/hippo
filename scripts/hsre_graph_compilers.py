"""Compile one validated question graph for an isolated PubMed comparison."""

from collections import defaultdict
from itertools import product, zip_longest
import re
import unicodedata

from evolab import literature_search_plan as phase1


ARMS = ("flat_phase1", "typed_atm", "typed_tiab")
_MAX_QUERIES = 4
_MAX_QUERY_LENGTH = 850
_FIELDS = {
    "population": "population", "condition": "population", "context": "population",
    "species": "species", "strain": "species", "sex": "population",
    "intervention": "exposure", "exposure": "exposure", "mediator": "exposure",
    "measurement_method": "exposure", "outcome": "outcomes", "comparator": "comparison",
    "reference_standard": "comparison",
}
_DISCOVERY_RELATIONS = {
    "compares_with", "evaluates", "associated_with", "affects", "uses_reference_standard",
    "mediates", "measured_by", "has_characteristic", "occurs_in", "reported_by", "precedes", "includes",
}
_IDENTIFIER_LOOKUP = re.compile(
    r"\b(?:pmids?|pubmed\s+id|pmc\d+|\d{6,12}|10\.\d{4,9}/\S+|doi\s*:)\b|\[\s*(?:uid|pmid)\s*\]", re.I
)
_BOOLEAN = re.compile(r"\b(?:AND|OR|NOT)\b")
_TOKEN = re.compile(r'\((graphconcept\d+x)\)|"(graphconcept\d+x)"\[Title/Abstract\]')


def _lexicon(graph):
    scoped = {binding["entity_id"] for frame in graph["frames"] for binding in frame["role_bindings"]
              if binding["role"] in _FIELDS}
    bound = {binding["entity_id"] for frame in graph["frames"] for binding in frame["role_bindings"]}
    # An entity can be left unbound without becoming a default eligibility filter.
    lexical_ids = scoped if bound else {entity["id"] for entity in graph["entities"]}
    uncertain = {target for row in graph["uncertainties"] for target in row.get("targets", [])}
    terms = {}
    omissions = []
    for entity in graph["entities"]:
        identifier, label = entity["id"], unicodedata.normalize("NFKC", entity["label"])
        if entity["status"] == "unresolved" or identifier in uncertain:
            omissions.append({"entity_id": identifier, "reason": "unresolved"})
        elif identifier not in lexical_ids:
            omissions.append({"entity_id": identifier, "reason": "no_discovery_role"})
        elif _IDENTIFIER_LOOKUP.search(label):
            omissions.append({"entity_id": identifier, "reason": "reference_identifier"})
        else:
            compact = phase1._compact(_BOOLEAN.sub(lambda match: match[0].lower(), label), "entity", preserve_time=True)
            expression = phase1._term_variants(compact)
            if expression is None:
                omissions.append({"entity_id": identifier, "reason": "no_lexical_term"})
            else:
                terms[identifier] = expression
    return terms, omissions


def _strategy_metadata(entity_ids, terms, omissions, constraints):
    included = set(entity_ids)
    return {
        "entity_ids": list(entity_ids),
        "lexicon": {identifier: phase1._render(terms[identifier], "pubmed") for identifier in entity_ids},
        "relaxations": [*omissions,
                        *({"entity_id": identifier, "reason": "outside_this_route"}
                          for identifier in terms if identifier not in included),
                        *({"constraint_id": c["id"], "target": c["target"], "kind": c["kind"],
                           "reason": "omitted_from_broad_discovery"} for c in constraints)],
    }


def _flat_plans(graph, terms, omissions):
    by_field = defaultdict(dict)
    for frame in graph["frames"]:
        for binding in frame["role_bindings"]:
            identifier, field = binding["entity_id"], _FIELDS.get(binding["role"])
            if field and identifier in terms:
                by_field[field][identifier] = None
    if not by_field:
        by_field["exposure"] = dict.fromkeys(terms)

    # The reference planner chooses routes and groups using placeholders. Bind the
    # shared graph expressions afterward so its field-specific cleanup cannot give
    # one arm a different set of terms for the same entity.
    token_by_id = {identifier: f"graphconcept{index}x" for index, identifier in enumerate(terms)}
    term_by_token = {token_by_id[identifier]: expression for identifier, expression in terms.items()}
    fields = {field: " AND ".join(token_by_id[identifier] for identifier in ids) for field, ids in by_field.items()}

    def render_token(match):
        return (phase1._render(term_by_token[match[1]], "pubmed") if match[1]
                else phase1._render(term_by_token[match[2]], "pubmed_text"))

    seen = set()
    routes = []
    for route in phase1.plan(fields):
        query = _TOKEN.sub(render_token, route["query"])
        if len(query) > _MAX_QUERY_LENGTH or query.casefold() in seen:
            continue
        seen.add(query.casefold())
        identifiers = tuple(dict.fromkeys(identifier for field in route["concepts"] for identifier in by_field[field]))
        rationale = ("Combine the flattened discovery fields. Protocol constraints remain in the graph."
                     if route["name"] == "focused" else route["rationale"])
        routes.append({**route, "query": query, "rationale": rationale, "europe_pmc_query": None, "frame_ids": [], "relation_ids": [],
                       **_strategy_metadata(identifiers, terms, omissions, graph["constraints"])})
    return routes


def _frame_routes(frame, terms, relations):
    by_role = defaultdict(list)
    for binding in frame["role_bindings"]:
        if binding["role"] in _FIELDS and binding["entity_id"] in terms:
            by_role[binding["role"]].append(binding["entity_id"])

    def members(*roles):
        return tuple(dict.fromkeys(identifier for role in roles for identifier in by_role[role]))

    scope = members("condition", "population", "context", "species", "strain")[:1]
    active = members("intervention", "exposure", "measurement_method")
    comparison = members("comparator", "reference_standard")
    endpoints = members("outcome")
    direct = [(relation["subject"], relation["object"]) for identifier in frame.get("relations", [])
              if (relation := relations.get(identifier)) is not None]
    candidates = [*product(scope, active[:1]), *product(scope, comparison[:1]), *direct,
                  *product(active, endpoints), *product(scope, endpoints), *product(active, comparison),
                  *product(scope, active[1:])]
    if not candidates:
        candidates = [tuple(dict.fromkeys(identifier for ids in by_role.values() for identifier in ids))[:2]]
    return [pair for pair in candidates if pair and len(set(pair)) == len(pair)]


def _typed_plans(graph, terms, omissions):
    uncertain = {target for row in graph["uncertainties"] for target in row.get("targets", [])}
    relations = {r["id"]: r for r in graph["relations"]
                 if r["id"] not in uncertain and r["status"] != "unresolved" and r["predicate"] in _DISCOVERY_RELATIONS
                 and r["subject"] in terms and r["object"] in terms and ("via" not in r or r["via"] in terms)}
    frame_routes = [[(frame["id"], pair) for pair in _frame_routes(frame, terms, relations)]
                    for frame in graph["frames"]]
    pairs = [item for group in zip_longest(*frame_routes) for item in group if item is not None]
    if not pairs and terms:
        pairs = [(None, tuple(terms)[:2])]

    plans = {"typed_atm": [], "typed_tiab": []}
    relations_by_frame = {frame["id"]: frame.get("relations", []) for frame in graph["frames"]}
    seen = set()
    for frame_id, identifiers in pairs:
        signal = frozenset(phase1._render(terms[identifier], "pubmed").casefold() for identifier in identifiers)
        if signal in seen:
            continue
        expr = phase1._combine("AND", (terms[identifier] for identifier in identifiers))
        queries = (phase1._render(expr, "pubmed"), phase1._render(expr, "pubmed_text"))
        if max(map(len, queries)) > _MAX_QUERY_LENGTH:
            continue
        seen.add(signal)
        selected = set(identifiers)
        relation_ids = [identifier for identifier in relations_by_frame.get(frame_id, [])
                        if (relation := relations.get(identifier)) is not None
                        and {relation["subject"], relation["object"]} <= selected]
        route = {
            "name": f"typed_{len(seen)}", "family": "typed", "concepts": list(identifiers),
            "europe_pmc_query": None, "frame_ids": [frame_id] if frame_id else [], "relation_ids": relation_ids,
            "rationale": "Search a complementary concept set from a validated question frame.",
            **_strategy_metadata(identifiers, terms, omissions, graph["constraints"]),
        }
        for arm, query in zip(plans, queries):
            plans[arm].append({**route, "query": query})
        if len(seen) == _MAX_QUERIES:
            break
    return plans


def compile_plans(graph):
    """Return three PubMed plans from one validated, unmodified question graph.

    Terms derive from the same grounded labels. The two typed arms differ only
    in the PubMed rendering of matched routes. Protocol constraints remain in the
    graph and are recorded as discovery relaxations.
    """
    terms, omissions = _lexicon(graph)
    return {"flat_phase1": _flat_plans(graph, terms, omissions), **_typed_plans(graph, terms, omissions)}
