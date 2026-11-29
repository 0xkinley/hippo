"""Isolated deterministic ranking experiments on a fixed HSRE candidate pool."""

from collections import Counter
from math import log1p

from . import literature_discovery, literature_first_page, literature_intent


METHODS = ("source", "rrf", "legacy", "bm25", "staged_priority")


def _pool_ids(identifiers):
    ids = list(identifiers)
    if len(ids) != len(set(ids)):
        raise ValueError("The frozen candidate pool contains duplicate IDs.")
    return ids


def is_displayable(record):
    """Match the experiment's delivered-page requirement for a title."""
    return isinstance(record.get("title"), str) and bool(record["title"].strip())


def displayed_ids(identifiers, metadata, *, limit=10):
    """Display only hydrated records in the requested slots, as the live path does."""
    return [
        identifier for identifier in identifiers[:limit]
        if is_displayable(metadata.get(identifier, {}))
    ]


def shortlist(pool_ids, *, depth=None, prefix=None):
    """Select candidates for scoring without giving the ranker new candidate IDs."""
    pool = _pool_ids(pool_ids)
    prior = _pool_ids(prefix) if prefix is not None else pool
    if not set(prior) <= set(pool):
        raise ValueError("The ranking prefix contains candidates outside the frozen pool.")
    if depth is not None and (type(depth) is not int or depth < 1):
        raise ValueError("Ranking depth must be a positive integer or None.")
    return prior[:depth]


def replace_prefix(pool_ids, prefix, ranked_prefix):
    """Return reordered selected candidates followed by all other candidates."""
    pool = _pool_ids(pool_ids)
    before = _pool_ids(prefix)
    after = _pool_ids(ranked_prefix)
    selected = set(before)
    if set(after) != selected or not selected <= set(pool):
        raise ValueError("A reranker changed the candidate set it received.")
    return [*after, *(identifier for identifier in pool if identifier not in selected)]


def source_rank(pool_ids, receipts):
    """Use the best original PubMed position, then route order, then frozen order."""
    ordered = _pool_ids(pool_ids)
    best = {}
    for route, receipt in enumerate(receipts):
        for position, identifier in enumerate(receipt.get("ids", ()), start=1):
            rank = position, route
            if identifier not in best or rank < best[identifier]:
                best[identifier] = rank
    fallback = float("inf"), float("inf")
    return sorted(ordered, key=lambda identifier: best.get(identifier, fallback))


def _text(record):
    title = record.get("title") or ""
    abstract = record.get("abstract") or ()
    if isinstance(abstract, str):
        abstract = (abstract,)
    return " ".join((title, *abstract))


def bm25_scores(question, pool_ids, metadata):
    """Score title and abstract against the original question with pool-local IDF."""
    ids = _pool_ids(pool_ids)
    query = set(literature_first_page._tokens(question))
    documents = {
        identifier: literature_first_page._tokens(_text(metadata.get(identifier, {})))
        for identifier in ids
    }
    available = {identifier: words for identifier, words in documents.items() if words}
    if not available or not query:
        return dict.fromkeys(ids, 0.0)

    average_length = sum(map(len, available.values())) / len(available)
    counts = Counter(term for words in available.values() for term in set(words) & query)
    idf = {
        term: log1p((len(available) - count + 0.5) / (count + 0.5))
        for term, count in counts.items()
    }
    scores = {}
    for identifier, words in documents.items():
        lengths = len(words) / average_length
        denominator = 1.2 * (0.25 + 0.75 * lengths)
        terms = Counter(words)
        scores[identifier] = sum(
            idf[term] * (frequency * 2.2) / (frequency + denominator)
            for term, frequency in terms.items() if term in idf
        )
    return scores


def _legacy_record(record):
    """Accept archived strings as well as the PubMed parser's abstract sections."""
    abstract = record.get("abstract")
    return {**record, "abstract": [abstract]} if isinstance(abstract, str) else record


def legacy_signals(question, identifier, position, record, receipts, *, intent=None, support=None):
    """Expose the same scores and subfeatures as the unmodified metadata reranker."""
    intent = intent if intent is not None else literature_intent.interpret(question)
    roles = literature_first_page._concepts(intent)
    named_comparison = bool(
        roles["exposure"] and roles["comparison"]
        and not literature_first_page._has_nested_arms(roles["exposure"], roles["comparison"])
    )
    review_question = bool(literature_first_page._REVIEW_QUESTION.search(question))
    support = support if support is not None else literature_first_page._source_support(receipts)
    record = _legacy_record(record)
    title = literature_first_page._passage(record.get("title") or "")
    abstract = tuple(
        literature_first_page._passage(sentence)
        for section in (record.get("abstract") or ())
        for sentence in literature_first_page._SENTENCES.split(section) if sentence
    )
    indexing = tuple(
        literature_first_page._passage(term) for term in (record.get("indexing") or ()) if term
    )
    by_role = {}
    for role, expression in roles.items():
        matches = {
            "title": 4 * literature_first_page._match(expression, title),
            "abstract": 2.65 * max(
                (literature_first_page._match(expression, piece) for piece in abstract), default=0.0
            ),
            "indexing": 1.2 * max(
                (literature_first_page._match(expression, entry) for entry in indexing), default=0.0
            ),
        }
        by_role[role] = {"requested": expression is not None, "weighted": max(matches.values()), **matches}
    anchors = [role for role in ("population", "exposure") if roles[role]]
    if not anchors:
        anchors = [role for role in ("outcomes", "comparison", "species") if roles[role]]
    joint = min((by_role[role]["weighted"] for role in anchors), default=0.0)
    shared = max((
        min(literature_first_page._match(roles["exposure"], piece),
            literature_first_page._match(roles["comparison"], piece))
        for piece in (title, *abstract)
    ), default=0.0) if named_comparison else 0.0
    relevance = literature_first_page._score(record, roles, named_comparison, review_question)
    prior = 0.85 * (1 - position / literature_first_page.RERANK_LIMIT)
    evidence = 0.25 * min(support.get(identifier, 0.0), 0.4) if relevance else 0.0
    return {
        "roles": by_role,
        "anchors": anchors,
        "joint_anchor_strength": joint,
        "explicit_comparison": named_comparison,
        "shared_comparator_passage": shared,
        "review_question": review_question,
        "publication_types": record.get("types") or [],
        "relevance": relevance,
        "rrf_position_prior": prior,
        "provider_support": evidence,
        "score": relevance + prior + evidence,
    }


def deterministic_rank(method, question, pool_ids, receipts, metadata, *, depth=None, prefix=None):
    """Rank the selected candidates and return a complete frozen-pool permutation.

    Use the archived RRF order as pool_ids to reproduce that ordering's ties.
    The legacy reranker keeps its original 32-slot cap and score implementation.
    A staged priority is a cheap union-ranking prior for a measured second stage.
    """
    if method not in METHODS:
        raise ValueError(f"Unrecognized deterministic ranking method {method!r}.")
    pool = _pool_ids(pool_ids)
    chosen = shortlist(pool, depth=depth, prefix=prefix)
    chosen_ids = set(chosen)
    if method == "source":
        ranked = source_rank(chosen, receipts)
    elif method == "rrf":
        ranked = [identifier for identifier in literature_discovery.merge_ranked(receipts, base_ids=chosen)
                  if identifier in chosen_ids]
    elif method == "legacy":
        intent = {**literature_intent.interpret(question), "question": question}
        ranked = literature_first_page.rank(
            chosen, {identifier: _legacy_record(metadata.get(identifier, {})) for identifier in chosen},
            intent, receipts,
        )
    else:
        scores = bm25_scores(question, pool, metadata)
        ranked = sorted(chosen, key=lambda identifier: -scores[identifier])
        if method == "staged_priority":
            fusion_prior = [identifier for identifier in literature_discovery.merge_ranked(receipts, base_ids=chosen)
                            if identifier in chosen_ids]
            ranked = literature_discovery.merge_ranked([{"ids": fusion_prior}, {"ids": ranked}])
    return replace_prefix(pool, chosen, ranked)
