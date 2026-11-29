"""Experimental progressive delivery over the existing independent HSRE search."""

from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from time import perf_counter

from . import hsre_independent_discovery, hsre_scientific_judging, hsre_scientific_ranking


SCIENTIFIC_SLATE = 20


def _page(order, metadata):
    return [{"id": identifier, **{key: value for key, value in metadata[identifier].items() if key != "id"}}
            for identifier in hsre_scientific_ranking.displayed_ids(order, metadata)]


def _paper_map(papers):
    return {paper["id"]: paper for paper in papers if paper.get("title")}


def reorder_assessed(order, judgments):
    """Keep unassessed slots and resolve relevance-category ties using the numeric score."""
    original = list(order)
    positions = [index for index, pid in enumerate(original[:SCIENTIFIC_SLATE]) if pid in judgments]
    assessed = sorted((original[index] for index in positions),
                      key=lambda pid: (hsre_scientific_judging.ORDINAL_WEIGHTS[judgments[pid]["label"]],
                                       judgments[pid]["score"]),
                      reverse=True)
    for index, pid in zip(positions, assessed):
        original[index] = pid
    return original


def assess_slate(question, records):
    """Run the staged experiment's independent batches inside the caller's governed scope."""
    items = list(records)
    size = hsre_scientific_judging.BATCH_SIZE
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = []
        for offset in range(0, len(items), size):
            packet = hsre_scientific_judging.prepare_batch(
                question, {pid: records[pid] for pid in items[offset:offset + size]},
                salt=f"staged-standalone-{offset}",
            )
            futures.append(executor.submit(copy_context().run, hsre_scientific_judging.assess_batch, packet))
        return {pid: item for future in futures for pid, item in future.result()["judgments"].items()}


def staged_rank(question, answer, metadata, assess=assess_slate):
    """Compute the measured fusion–BM25 priority, then apply bounded scientific assessment."""
    order = hsre_scientific_ranking.deterministic_rank(
        "staged_priority", question, answer["unreranked_ids"], answer["pubmed_queries"], metadata)
    judgments = assess(question, {pid: metadata.get(pid, {}) for pid in order[:SCIENTIFIC_SLATE]})
    return reorder_assessed(order, judgments)


def search_staged(question, *, hydrate, publish=None, discover=hsre_independent_discovery.search_question,
                  assess=assess_slate):
    """Run the isolated selected candidate with an unchanged discovery entry point."""
    evidence = {"requested": 0, "assessed": 0}

    def observe(text, records):
        labels = assess(text, records)
        evidence.update(requested=len(records), assessed=sum(pid in labels for pid in records))
        return labels

    def notify(page):
        if page["kind"] == "ranked_page_ready":
            page["scientific_assessment"] = dict(evidence)
        if publish is not None:
            publish(page)

    result = search(question, hydrate=hydrate, publish=notify, discover=discover,
                    rerank=lambda text, answer, metadata: staged_rank(text, answer, metadata, observe))
    result["scientific_assessment"] = evidence
    return result


def search(question, *, hydrate, rerank, publish=None, discover=hsre_independent_discovery.search_question):
    """Keep the first page visible while preparing a separate ranked page for the caller."""
    start = perf_counter()
    first = None

    def preview(page):
        nonlocal first
        if first is not None or not page.get("first_page"):
            return
        first = {"kind": "first_page", "papers": page["first_page"],
                 "elapsed_seconds": round(perf_counter() - start, 6)}
        if publish is not None:
            publish(first)

    answer = discover(question, on_first_page=preview)
    original_page = answer.get("first_page", [])
    preview({"first_page": original_page})
    discovery_seconds = round(perf_counter() - start, 6)
    pool = list(answer["ranked_ids"])
    available = _paper_map(original_page)
    order = pool
    status = "ready"
    ranking_start = perf_counter()
    if pool:
        try:
            metadata = hydrate(tuple(pool))
            if not isinstance(metadata, dict) or not set(metadata) <= set(pool):
                raise ValueError("Metadata includes records outside the frozen candidate set.")
            available.update(metadata)
            order = list(rerank(question, answer, available))
            if len(order) != len(pool) or set(order) != set(pool):
                raise ValueError("Scientific reranking changed the candidate set.")
        except (ValueError, OSError, RuntimeError, KeyError, TypeError):
            status = "fallback"
            order = pool
            available = _paper_map(original_page)
    ranking_seconds = round(perf_counter() - ranking_start, 6)
    ranked_page = _page(order, available)
    ranked = {"kind": "ranked_page_ready", "papers": ranked_page,
              "elapsed_seconds": round(perf_counter() - start, 6), "replace_visible_page": False}
    if ranked_page and publish is not None:
        publish(ranked)
    first_ids = {paper["id"] for paper in (first["papers"] if first else ())}
    ranked_ids = {paper["id"] for paper in ranked_page}
    return {"question": question, "ranked_ids": order, "first_screen": first, "ranked_page": ranked,
            "ranking_status": status, "discovery_seconds": discovery_seconds, "ranking_seconds": ranking_seconds,
            "first_screen_papers_retained": len(first_ids & ranked_ids),
            "first_screen_papers_replaced": len(first_ids - ranked_ids), "discovery": answer}
