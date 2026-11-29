"""Attribute ranking and discovery failures in the frozen direct-search receipts."""

import argparse
from collections import Counter
from pathlib import Path
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab import hsre_scientific_ranking as ranking
from evolab import literature_first_page, literature_intent
from evolab.storage import write_json
from scripts.eval_hsre_decoupled import JUDGMENT_FILES, _load_sealed, _read
from scripts.eval_literature_qualification import digest


def _positions(ids):
    return {identifier: rank for rank, identifier in enumerate(ids, start=1)}


def _page_records(row):
    pages = [*row.get("pages", ()), row["answer"]]
    return {paper["id"]: paper for page in pages for paper in page.get("first_page", ())}


def _routes(receipts, identifier):
    return [
        {"position": receipt["ids"].index(identifier) + 1, "name": receipt.get("name"),
         "source": receipt.get("strategy_source"), "provider": receipt.get("provider"),
         "query": receipt["query"], "translation": receipt.get("translation")}
        for receipt in receipts if identifier in receipt.get("ids", ())
    ]


def _paper(row, identifier, metadata, replay_positions, *, pre, post, archived, intent, support, fallback):
    receipts = row["answer"]["pubmed_queries"]
    source = _routes(receipts, identifier)
    old = archived.get(identifier)
    record = metadata.get(identifier, {})
    inside = pre[identifier] <= literature_first_page.RERANK_LIMIT
    title_observed = old is not None and ranking.is_displayable(old)
    if not title_observed and pre[identifier] != post[identifier]:
        title_record = "inferred_from_archived_rank_move"
    else:
        title_record = "observed_on_archived_screen" if title_observed else "unknown_in_archived_receipt"
    signals = (
        ranking.legacy_signals(row["question"], identifier, pre[identifier] - 1, record, receipts,
                               intent=intent, support=support)
        if inside and ranking.is_displayable(record) else None
    )
    return {
        "id": identifier,
        "title": record.get("title") or (old or {}).get("title") or None,
        "first_source_rank": min((entry["position"] for entry in source), default=None),
        "source_route_ranks": source,
        "rrf_rank": pre[identifier],
        "archived_metadata_rank": post[identifier],
        "replayed_metadata_rank": replay_positions[identifier],
        "archived_title_evidence": title_record,
        "archived_abstract_available": bool(old.get("abstract")) if old is not None else None,
        "replay_metadata_origin": ("archived_display_fallback" if identifier in fallback else "current_pubmed"
                                   if record else "unavailable"),
        "hydrated_title_available": ranking.is_displayable(record),
        "hydrated_abstract_available": bool(record.get("abstract")),
        "hydrated_indexing_available": bool(record.get("indexing")),
        "hydrated_publication_type_available": bool(record.get("types")),
        "in_archived_reranker_subset": inside,
        "replay_score_components": signals,
    }


def _failure(paper):
    if paper["archived_metadata_rank"] <= 10:
        return "delivery_metadata"
    if not paper["in_archived_reranker_subset"]:
        return "outside_candidate_shortlist"
    if not paper["hydrated_title_available"]:
        return "within_shortlist_metadata_unconfirmed"
    if paper["rrf_rank"] <= 10:
        return "demoted_by_metadata_reranking"
    return "not_promoted_by_shortlist_reranking"


def _signal_comparison(direct, competing):
    scored_direct = [paper for paper in direct if paper["replay_score_components"]]
    if not scored_direct:
        return None
    reference = min(scored_direct, key=lambda paper: paper["replayed_metadata_rank"])
    ref_signals = reference["replay_score_components"]
    deltas = []
    for paper in competing:
        signals = paper["replay_score_components"]
        if not signals or paper["replayed_metadata_rank"] >= reference["replayed_metadata_rank"]:
            continue
        contributions = {name: round(signals[name] - ref_signals[name], 6)
                         for name in ("relevance", "rrf_position_prior", "provider_support")}
        role_gaps = {role: round(values["weighted"] - ref_signals["roles"][role]["weighted"], 6)
                     for role, values in signals["roles"].items()}
        deltas.append({"displayed_id": paper["id"], "score_contributions": contributions,
                       "weighted_role_differences": role_gaps,
                       "largest_score_advantage": max(contributions, key=contributions.get)})
    return {"reference_id": reference["id"], "displayed_papers_still_ahead_on_replay": deltas}


def _item(row, references, metadata, *, fallback=()):
    answer = row["answer"]
    pre = _positions(answer["unreranked_ids"])
    post = _positions(answer["ranked_ids"])
    if pre.keys() != post.keys():
        raise ValueError("The archived ranking changed the source pool.")
    ready_direct = [identifier for identifier in references if identifier in pre]
    if not ready_direct:
        return None
    delivered = {paper["id"] for paper in answer["first_page"]}
    if delivered.intersection(ready_direct):
        return None

    replay = ranking.deterministic_rank("legacy", row["question"], answer["unreranked_ids"],
                                       answer["pubmed_queries"], metadata)
    replay_positions = _positions(replay)
    archived = _page_records(row)
    intent = literature_intent.interpret(row["question"])
    support = literature_first_page._source_support(answer["pubmed_queries"])
    data = {"metadata": metadata, "replay_positions": replay_positions, "pre": pre, "post": post,
            "archived": archived, "intent": intent, "support": support, "fallback": fallback}
    direct = [_paper(row, identifier, **data) for identifier in sorted(ready_direct, key=pre.get)]
    for paper in direct:
        paper["failure"] = _failure(paper)
    competing = [_paper(row, paper["id"], **data) for paper in answer["first_page"]]
    if any(paper["failure"] == "delivery_metadata" for paper in direct):
        cause = "delivery_metadata"
    elif all(not paper["in_archived_reranker_subset"] for paper in direct):
        cause = "outside_candidate_shortlist"
    else:
        cause = "at_least_one_reference_inside_shortlist"
    return {"id": row["id"], "domain": row["domain"], "question": row["question"],
            "primary_case_category": cause, "intent_fields": intent.get("fields", {}),
            "candidate_count": len(pre), "archived_first_screen_size": len(delivered),
            "known_direct_candidates": direct, "displayed_competitors": competing,
            "replayed_competing_signal_comparison": _signal_comparison(direct, competing)}


def _discovery_miss(row, references):
    answer = row["answer"]
    if set(references).intersection(answer["ranked_ids"]):
        return None
    traces = []
    for receipt in answer["pubmed_queries"]:
        traces.append({
            "name": receipt["name"], "query": receipt["query"],
            "strategy_source": receipt.get("strategy_source"), "concept_groups": receipt.get("concepts", []),
            "translation": receipt.get("translation"), "provider_total": receipt.get("total"),
            "provider_returned": len(receipt.get("ids", ())), "capped": receipt.get("capped"),
            "status": receipt.get("status"), "warnings": receipt.get("warnings", {}),
        })
    flags = []
    if answer.get("used_lexical_fallback"):
        flags.append("planner_used_lexical_fallback")
    if any(route["capped"] for route in traces):
        flags.append("provider_candidate_depth_censored")
    if any(route["warnings"].get("unmapped_phrases") for route in traces):
        flags.append("provider_unmapped_phrase_warning")
    if any(route["status"] == "complete" and not route["provider_returned"] for route in traces):
        flags.append("at_least_one_empty_completed_route")
    if any(route["status"] != "complete" for route in traces):
        flags.append("at_least_one_incomplete_route")
    return {
        "id": row["id"], "domain": row["domain"], "question": row["question"],
        "candidate_count": len(answer["ranked_ids"]),
        "known_direct_references_outside_pool": sorted(references),
        "routes": traces, "observable_flags": flags,
        "attribution": "No nominated known direct paper entered the captured pool. "
                       "These receipts localize the failure before reranking.",
    }


def _budget_controls(path, archive_seal, disclosure):
    if path is None:
        return None
    experiment = _read(path)
    if experiment["selection"]["source_receipts_sha256"]["direct"] != archive_seal:
        raise ValueError("The prior larger-budget comparison used a different discovery baseline.")
    missed_ids = {row["id"] for row in disclosure}
    rows = []
    for observation in experiment["observations"]:
        identifier = observation["id"]
        if identifier not in missed_ids:
            continue
        observed, extended = (observation["views"][name] for name in ("base_observed", "up_to_six"))
        rows.append({"id": identifier,
                     "executed_supplemental_queries": len(observation["new_pubmed_receipts"]),
                     "base_known_direct_pool_hit": bool(observed["scores"]["recall"]),
                     "extended_known_direct_pool_hit": bool(extended["scores"]["recall"]),
                     "known_direct_papers_added": extended["new_known_direct_papers"]})
    return {"artifact_sha256": digest(path), "overlapping_cases": rows,
            "scope": "Prior targeted diagnostic only. Its separately scheduled supplemental routes "
                     "did not test systematic deeper pagination or independent corpus coverage."}


def run(args):
    frozen = _load_sealed(args.freeze)
    hydrated = _load_sealed(args.metadata)
    freeze_hash = digest(args.freeze)
    if hydrated["freeze_sha256"] != freeze_hash:
        raise ValueError("The metadata snapshot belongs to a different frozen candidate pool.")
    rows = frozen["cases"]
    scoped_ids = {
        identifier for row in rows for identifier in row["answer"]["ranked_ids"]
    }
    records = hydrated["records"]
    fallback = set(hydrated.get("archived_fallback_ids", ()))
    if not set(records) <= scoped_ids:
        raise ValueError("Metadata includes papers outside the frozen candidate pool.")
    labels = {
        row["id"]: {ref["pmid"] for ref in row["references"] if ref["relevance"] == 3}
        for path in args.judgments for row in _read(path)
    }
    began = perf_counter()
    diagnostic_rows, discovery = [], []
    for row in rows:
        if row["form"] != "original":
            continue
        refs = labels[row["id"]]
        if result := _item(row, refs, records, fallback=fallback):
            diagnostic_rows.append(result)
        if result := _discovery_miss(row, refs):
            discovery.append(result)
    result = {
        "freeze_sha256": freeze_hash,
        "metadata_sha256": digest(args.metadata),
        "ranking_implementation_sha256": digest(Path(ranking.__file__)),
        "judgment_sha256": {path.name: digest(path) for path in args.judgments},
        "attribution_limits": [
            "Original live receipts preserve displayed metadata. Non-displayed original title or abstract "
            "availability is unknown unless the title is implied by a changed rank. "
            "Current metadata availability is reported separately.",
            "The replay scores reuse the unchanged legacy reranker on present-day metadata. "
            "They expose comparative signals but cannot recreate unrecorded inputs to the historical run.",
            "Source rank reports the best original rank in any executed route. Provider candidate caps and "
            "translation warnings are observed; terminology causality, missing scientific concepts, indexing "
            "coverage, and the position of an unseen candidate below a provider cap cannot be established by "
            "the fixed receipts.",
        ],
        "ranking_opportunities": len(diagnostic_rows),
        "known_direct_papers_below_first_page": sum(len(case["known_direct_candidates"]) for case in diagnostic_rows),
        "case_categories": dict(Counter(case["primary_case_category"] for case in diagnostic_rows)),
        "paper_categories": dict(Counter(paper["failure"] for case in diagnostic_rows
                                        for paper in case["known_direct_candidates"])),
        "competing_replay_advantages": dict(Counter(
            paper["largest_score_advantage"] for case in diagnostic_rows
            for paper in (case["replayed_competing_signal_comparison"] or {}).get(
                "displayed_papers_still_ahead_on_replay", ())
        )),
        "discovery_misses": len(discovery),
        "discovery_flags": dict(Counter(flag for case in discovery for flag in case["observable_flags"])),
        "existing_budget_controls": _budget_controls(args.budget, frozen["baseline"]["sealed_search_sha256"], discovery),
        "elapsed_seconds": round(perf_counter() - began, 5),
        "ranking_cases": diagnostic_rows,
        "separate_discovery_cases": discovery,
    }
    if args.out.exists():
        raise ValueError("Choose a new diagnostic output path.")
    write_json(args.out, result)
    print("Ranking opportunities:", result["ranking_opportunities"], result["case_categories"])
    print("Discovery misses:", result["discovery_misses"], result["discovery_flags"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze", type=Path, required=True)
    parser.add_argument("--metadata", type=Path, required=True)
    parser.add_argument("--judgments", nargs="+", type=Path, default=JUDGMENT_FILES)
    parser.add_argument("--budget", type=Path, help="Prior, paired larger-budget diagnostic artifact")
    parser.add_argument("--out", type=Path, required=True)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
