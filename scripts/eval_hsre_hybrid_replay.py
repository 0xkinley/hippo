"""Replay fixed-depth PubMed and independent MedCPT fusion from sealed receipts."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
from statistics import mean
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab import literature_discovery, literature_first_page, literature_intent
from evolab.storage import write_json
from scripts.eval_hsre_decoupled import JUDGMENT_FILES, QUESTION_FILES, _load_sealed, questions
from scripts.eval_hsre_independent_dense import _check_panel
from scripts.eval_literature_qualification import digest
from scripts.eval_literature_retrieval import metrics


DENSE_ARMS = ("medcpt_question", "medcpt_reformulated")
CHANNEL_DEPTH = 100
PAGE_DEPTH = 10


def _read(path):
    return json.loads(path.read_bytes())


def _load_dense(path):
    report = _read(path)
    data = report["retrieval"]
    encoded = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    seal = hashlib.sha256(encoded.encode()).hexdigest()
    if seal != report["seals"]["retrieval"] or not data.get("finished_at_utc"):
        raise ValueError("Dense observations differ from the embedded retrieval seal.")
    _check_panel(data)
    return data, report["seals"]


def _dense_metadata(data, corpus=None):
    if corpus is None:
        return {}
    if digest(corpus) != data["inputs_sha256"]["corpus"]:
        raise ValueError("Dense metadata file differs from the sealed corpus.")
    crosswalk = data["pmid_crosswalk"]
    rows = {}
    with corpus.open(encoding="utf-8") as handle:
        for line in handle:
            paper = json.loads(line)
            doc = paper["_id"]
            identifier = crosswalk.get(doc, f"nfcorpus:{doc}")
            if paper["title"].strip():
                rows.setdefault(identifier, {"title": paper["title"], "abstract": [paper.get("text", "") or ""]})
    return rows


def _saved_metadata(row):
    settled = row["answer"].get("first_page", ())
    papers = [paper for page in row["pages"] for paper in page["first_page"]]
    return {paper["id"]: paper for paper in [*papers, *settled] if paper.get("title")}


def _channels(pubmed, raw_dense, crosswalk):
    dense = list(dict.fromkeys(crosswalk.get(item, f"nfcorpus:{item}") for item in raw_dense))
    hybrid = literature_discovery.merge_ranked([{"ids": pubmed[:CHANNEL_DEPTH]}, {"ids": dense[:CHANNEL_DEPTH]}],
                                               base_ids=[*pubmed, *dense])
    return dense, hybrid


def _rank_proxy(ranked, metadata, label, intent, receipts):
    head = ranked[:literature_first_page.RERANK_LIMIT]
    covered = sum(identifier in metadata for identifier in head)
    has_full_head = bool(head) and covered == len(head)
    # Reranking only the papers available on the old first page favors that
    # original ranking. Run it only where every eligible candidate is available.
    reranked = literature_first_page.rank(ranked, metadata, intent, receipts) if has_full_head else None
    first_ten = ranked[:PAGE_DEPTH]
    return {"ranked_ids": ranked, "ranked_scores": metrics(label, ranked), "rrf_first_ten_ids": first_ten,
            "rrf_first_ten_scores": metrics(label, first_ten),
            "available_record_ids_in_rrf_first_ten": [identifier for identifier in first_ten if identifier in metadata],
            "shortlist_size": len(head), "shortlist_metadata_available": covered,
            "complete_metadata_rerank_ids": reranked,
            "complete_metadata_rerank_first_ten_scores": metrics(label, reranked[:PAGE_DEPTH]) if reranked else None}


def _replay_case(row, dense, dense_arm, corpus, crosswalk, label):
    answer = row["answer"]
    final = answer.get("first_page", ())
    receipts = answer.get("pubmed_queries", ())
    pubmed = next((source["ids"] for source in answer.get("source_lists", ()) if source["provider"] == "PubMed"),
                  literature_discovery.merge_ranked(receipts))
    raw_dense = dense["arms"][dense_arm]["ranked"]
    dense_ids, hybrid = _channels(pubmed, raw_dense, crosswalk)
    metadata = {**corpus, **_saved_metadata(row)}
    intent = {**literature_intent.interpret(row["question"]), "question": row["question"]}
    proxies = {name: _rank_proxy(ids, metadata, label, intent, provider_receipts)
               for name, ids, provider_receipts in (("pubmed", pubmed, receipts), ("medcpt", dense_ids, []),
                                                    ("hybrid", hybrid, receipts))}
    observed_ids = [paper["id"] for paper in final]
    observed = {"first_page_ids": observed_ids, "first_page_scores": metrics(label, observed_ids),
                "ranked_ids": answer["ranked_ids"], "ranked_scores": metrics(label, answer["ranked_ids"])}
    lexical_pool = set(pubmed)
    new_dense = [identifier for identifier in dense_ids if identifier not in lexical_pool]
    direct_new_dense = [identifier for identifier, rank in metrics(label, new_dense)["reference_ranks"].items()
                        if rank is not None]
    held, changed = (proxies[name]["ranked_scores"]["reference_ranks"] for name in ("pubmed", "hybrid"))
    return {"id": row["id"], "domain": row["domain"], "form": row["form"], "observed_pubmed": observed,
            "proxies": proxies, "dense_ranked_native_ids": raw_dense,
            "dense_native_ids_without_pmid": [identifier for identifier in raw_dense if identifier not in crosswalk],
            "added_candidates": new_dense, "added_known_direct_candidates": direct_new_dense,
            "held_pubmed_candidates": len(lexical_pool.intersection(hybrid)),
            "displaced_pubmed_top_ten": sorted(set(pubmed[:PAGE_DEPTH]) - set(hybrid[:PAGE_DEPTH])),
            "entered_hybrid_top_ten": sorted(set(hybrid[:PAGE_DEPTH]) - set(pubmed[:PAGE_DEPTH])),
            "direct_rank_changes": {identifier: {"pubmed": rank, "hybrid": changed[identifier]}
                                    for identifier, rank in held.items() if rank != changed[identifier]}}


def _means(grades, field, depth=None):
    values = [grade[field] if depth is None else grade[field].get(str(depth)) for grade in grades]
    observed = [value for value in values if value is not None]
    return mean(observed) if observed else None


def _summary(rows):
    arms = {}
    for name in ("pubmed", "medcpt", "hybrid"):
        trials = [row["proxies"][name] for row in rows]
        grades = [trial["ranked_scores"] for trial in trials]
        reranked = [trial["complete_metadata_rerank_first_ten_scores"] for trial in trials
                    if trial["complete_metadata_rerank_first_ten_scores"] is not None]
        arms[name] = {"pool_hits": sum(bool(grade["recall"]) for grade in grades),
                      "pool_macro_recall": _means(grades, "recall"),
                      "recall_at": {str(k): _means(grades, "recall_at", k) for k in (10, 50, 100)},
                      "mrr": _means(grades, "reciprocal_rank"),
                      "rrf_first_ten_hits": sum(bool(trial["rrf_first_ten_scores"]["recall"]) for trial in trials),
                      "first_ten_known_metadata_records": sum(len(trial["available_record_ids_in_rrf_first_ten"])
                                                              for trial in trials),
                      "empty": sum(not trial["ranked_ids"] for trial in trials),
                      "metadata_rerank_eligible": len(reranked),
                      "metadata_rerank_first_ten_hits": sum(bool(grade["recall"]) for grade in reranked)}
    changes = Counter()
    for row in rows:
        before = bool(row["proxies"]["pubmed"]["rrf_first_ten_scores"]["recall"])
        after = bool(row["proxies"]["hybrid"]["rrf_first_ten_scores"]["recall"])
        changes["retained" if before and after else "lost" if before else "gained" if after else "neither"] += 1
    return {"questions": len(rows), "observed_pubmed_delivered_first_page_hits": sum(
                bool(row["observed_pubmed"]["first_page_scores"]["recall"]) for row in rows),
            "arms": arms, "pubmed_candidate_occurrences_retained": sum(row["held_pubmed_candidates"] for row in rows),
            "pubmed_top_ten_occurrences_displaced": sum(len(row["displaced_pubmed_top_ten"]) for row in rows),
            "hybrid_top_ten_occurrences_entered": sum(len(row["entered_hybrid_top_ten"]) for row in rows),
            "dense_additional_candidate_occurrences": sum(len(row["added_candidates"]) for row in rows),
            "dense_additional_known_direct_pmid_occurrences": sum(len(row["added_known_direct_candidates"]) for row in rows),
            "dense_additional_known_direct_pmids": sorted({pmid for row in rows for pmid in row["added_known_direct_candidates"]}),
            "pubmed_to_hybrid_rrf_hit_changes": dict(changes)}


def _paraphrases(rows):
    originals = {row["id"]: row for row in rows if row["form"] == "original"}
    pairs = []
    for row in rows:
        if row["form"] == "original":
            continue
        a, b = (set(item["proxies"]["hybrid"]["rrf_first_ten_ids"]) for item in (originals[row["id"]], row))
        pairs.append({"id": row["id"], "form": row["form"], "hybrid_rrf_top_ten_jaccard":
                      len(a & b) / len(a | b) if a or b else None})
    return pairs


def replay(args):
    start = perf_counter()
    if args.report.exists():
        raise ValueError("Choose a new report output path.")
    data, dense_seals = _load_dense(args.dense_report)
    crosswalk = data["pmid_crosswalk"]
    metadata = _dense_metadata(data, args.corpus)
    exposed = {row["id"]: row for row in data["observations"] if row["panel"] == "exposed"}
    expected = questions()
    question_hashes = {path.name: digest(path) for path in QUESTION_FILES}
    if data["inputs_sha256"]["questions"] != question_hashes:
        raise ValueError("Dense and PubMed experiments used different question fixtures.")
    profiles = {}
    for path in args.pubmed:
        pubmed = _load_sealed(path)
        profile = pubmed["profile"]
        if (profile in profiles or pubmed["question_sha256"] != question_hashes or
                [{key: row[key] for key in expected[0]} for row in pubmed["observations"]] != expected):
            raise ValueError("PubMed replay input has duplicate profiles, different fixtures, or missing observations.")
        profiles[profile] = (pubmed, digest(path))
    label_hashes = {path.name: digest(path) for path in JUDGMENT_FILES}
    if any(dense_seals["labels"][key] != value for key, value in label_hashes.items()):
        raise ValueError("Dense and PubMed experiments used different relevance labels.")
    labels = {row["id"]: row for path in JUDGMENT_FILES for row in _read(path)}
    references = {ref["pmid"] for label in labels.values() for ref in label["references"] if ref["relevance"] == 3}
    in_corpus = sorted(references.intersection(crosswalk.values()))
    results = {}
    for profile, (pubmed, seal) in profiles.items():
        rows = []
        for row in pubmed["observations"]:
            dense_id = row["id"] if row["form"] == "original" else row["form"]
            dense = exposed.get(dense_id)
            if (not dense or dense["family"] != row["id"] or dense["question"] != row["question"]
                    or dense["domain"] != row["domain"]):
                raise ValueError(f"Dense replay has a different question for {dense_id}.")
            rows.append(_replay_case(row, dense, args.dense_arm, metadata, crosswalk, labels[row["id"]]))
        originals = [row for row in rows if row["form"] == "original"]
        results[profile] = {"pubmed_receipts_sha256": seal, "overall": _summary(originals),
            "domains": {domain: _summary([row for row in originals if row["domain"] == domain])
                        for domain in sorted({row["domain"] for row in originals})},
            "paraphrases": _paraphrases(rows), "observations": rows}
    report = {"experiment": "Offline fusion replay of sealed PubMed and independent NFCorpus MedCPT",
              "interpretation": {"observed_pubmed": "Delivered page in the archived PubMed run.",
                "first_ten": "RRF ranked-ID proxy, never an observed hybrid delivery.",
                "metadata_reranking": "Existing ranker applied only where the entire rerank shortlist has metadata.",
                "pool": "All candidates in sealed source pools are retained after reciprocal rank fusion at equal depth."},
              "dense_arm": args.dense_arm, "dense_source_seal_sha256": dense_seals["retrieval"], "label_sha256": label_hashes,
              "channel_fusion_depth": CHANNEL_DEPTH, "first_ten_depth": PAGE_DEPTH,
              "rerank_shortlist_depth": literature_first_page.RERANK_LIMIT,
              "corpus_documents": data["corpus_documents"], "known_direct_pmids_total": len(references),
              "known_direct_pmids_verified_in_dense_corpus": in_corpus,
              "unlinked_corpus_documents": data["corpus_documents"] - len(crosswalk),
              "local_corpus_metadata_used": args.corpus is not None,
              "new_api_calls": 0, "new_api_cost_usd": 0.0, "hybrid_cold_latency_measured": False,
              "offline_elapsed_seconds": round(perf_counter() - start, 4), "profiles": results}
    write_json(args.report, report)
    print(json.dumps({name: item["overall"] for name, item in results.items()}, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pubmed", nargs="+", type=Path, required=True,
                        help="One or more raw PubMed observation files with adjacent SHA-256 seals.")
    parser.add_argument("--dense-report", type=Path, required=True)
    parser.add_argument("--dense-arm", choices=DENSE_ARMS, default="medcpt_question")
    parser.add_argument("--corpus", type=Path, help="Optional hashed local corpus metadata for ranker replay.")
    parser.add_argument("--report", type=Path, required=True)
    replay(parser.parse_args())


if __name__ == "__main__":
    main()
