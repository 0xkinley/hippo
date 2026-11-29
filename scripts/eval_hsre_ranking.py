"""Run and score same-pool ranking on the frozen public HSRE development receipts."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import statistics
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab import ai_gateway, hsre_scientific_judging as judging, hsre_scientific_ranking as ranking
from evolab.hsre_ranked_delivery import reorder_assessed
from evolab.literature_discovery import merge_ranked
from evolab.storage import write_json
from scripts.eval_hsre_decoupled import JUDGMENT_FILES, _ModelPacer, _load_sealed, _read, _seal
from scripts.eval_literature_qualification import digest, times


DEPTHS = (20, 50, 100, 200, None)
FRONTIER = 20
DETERMINISTIC = ("source", "rrf", "legacy", "bm25", "staged_priority")
LABELS = {"direct": 3, "near_direct": 2, "related": 1, "background": 0, "off_topic": 0, "uncertain": None}


def _id(case):
    return case["id"], case["form"]


def _key(case, identifier, purpose):
    return sha256(f"hsre-rank-v1/{purpose}/{case['id']}/{case['form']}/{identifier}".encode()).hexdigest()


def _profile(method, depth=None):
    return f"{method}@{depth}" if depth else method


def _load_inputs(args):
    freeze = _load_sealed(args.freeze)
    metadata = _load_sealed(args.metadata)
    inputs = {"freeze": digest(args.freeze), "metadata": digest(args.metadata)}
    if metadata["freeze_sha256"] != inputs["freeze"]:
        raise ValueError("Candidate metadata was not fetched from this frozen discovery receipt.")
    if len({_id(case) for case in freeze["cases"]}) != len(freeze["cases"]):
        raise ValueError("Frozen forms must have unique identities.")
    pool_ids = {pid for case in freeze["cases"] for pid in case["answer"]["unreranked_ids"]}
    if set(metadata["records"]) - pool_ids:
        raise ValueError("Metadata contains IDs outside the frozen discovery pools.")
    return freeze, metadata["records"], inputs


def _entry(case, pool, order, metadata, seconds, eligible):
    if len(order) != len(pool) or set(order) != set(pool):
        raise ValueError(f"Ranking changed the discovery pool for {_id(case)}.")
    return {"ranked_ids": order, "delivered_ids": ranking.displayed_ids(order, metadata),
            "ranking_seconds": round(seconds, 6), "candidates_considered": eligible}


def _deterministic(case, records):
    answer = case["answer"]
    pool = answer["unreranked_ids"]
    receipts = answer["pubmed_queries"]
    question = case["question"]
    arms = {}
    for method in DETERMINISTIC:
        depths = DEPTHS if method in {"legacy", "bm25", "staged_priority"} else (None,)
        for depth in depths:
            start = perf_counter()
            order = ranking.deterministic_rank(method, question, pool, receipts, records, depth=depth)
            seconds = perf_counter() - start
            eligible = min(depth or len(pool), len(pool), 32 if method == "legacy" else len(pool))
            arms[_profile(method, depth)] = _entry(case, pool, order, records, seconds, eligible)
    if arms["rrf"]["ranked_ids"] != pool:
        raise ValueError(f"Archived fusion differs for {_id(case)}.")
    observed_early = [paper["id"] for paper in case["pages"][0]["first_page"]] if case["pages"] else []
    arms["observed_baseline"] = {
        "ranked_ids": answer["ranked_ids"], "delivered_ids": [paper["id"] for paper in answer["first_page"]],
        "first_screen": observed_early, "original_completion_seconds": case["elapsed_seconds"],
    }
    return {"id": case["id"], "form": case["form"], "domain": case["domain"], "arms": arms}


def _model_call(case, mode, identifiers, records, pace, scope_path, salt):
    packet = judging.prepare_batch(case["question"], {pid: records.get(pid) or {} for pid in identifiers},
                                   salt=salt)
    usage = {}
    with ai_gateway.scope(scope_path / f"{case['id']}-{case['form']}", user="fixture",
                          hosting_root=scope_path, purposes={judging.PURPOSE}, literature_search=False):
        with pace.slot():
            result = judging.assess_batch(packet, mode=mode, usage=usage)
    return {**result, "usage": usage, "requested_ids": list(identifiers)}


def _scientific(case, records, deterministic, pace, workspace):
    pool = case["answer"]["unreranked_ids"]
    initial = deterministic["arms"]["rrf"]["ranked_ids"]
    priority = deterministic["arms"]["staged_priority"]["ranked_ids"]
    common_head = initial[:FRONTIER]
    staged_head = priority[:FRONTIER]
    union = sorted(set(common_head) | set(staged_head), key=lambda pid: _key(case, pid, "pointwise-union"))
    points = [_model_call(case, "pointwise", union[offset:offset + judging.BATCH_SIZE], records, pace, workspace,
                          f"pointwise-{case['id']}-{case['form']}-{offset}")
              for offset in range(0, len(union), judging.BATCH_SIZE)]
    grouped = {pid: score for receipt in points for pid, score in receipt.get("judgments", {}).items()}
    common_scores = {pid: grouped[pid] for pid in common_head if pid in grouped}
    staged_scores = {pid: grouped[pid] for pid in staged_head if pid in grouped}
    point_seconds = sum(item.get("elapsed_seconds", 0) for item in points)
    comparison = _model_call(case, "listwise", common_head, records, pace, workspace, "listwise-matched-slate")
    lists = {
        "pointwise_ordinal": (initial, common_head, judging.pointwise_order(common_head, common_scores, mode="ordinal"),
                              point_seconds),
        "pointwise_numeric": (initial, common_head, judging.pointwise_order(common_head, common_scores, mode="numeric"),
                              point_seconds),
        "listwise": (initial, common_head, judging.augment_order(common_head, comparison.get("ranking", [])),
                     comparison.get("elapsed_seconds", 0)),
        "staged_hybrid": (priority, staged_head, judging.pointwise_order(staged_head, staged_scores, mode="ordinal"),
                          point_seconds + deterministic["arms"]["staged_priority"]["ranking_seconds"]),
    }
    arms = {}
    for name, (base, head, new_head, seconds) in lists.items():
        order = ranking.replace_prefix(base, head, new_head)
        arms[name] = _entry(case, pool, order, records, seconds, len(head))
        arms[name]["scored_in_slate"] = len(comparison.get("ranking", [])) if name == "listwise" else len(
            set(head).intersection(grouped))
    return {"id": case["id"], "form": case["form"], "domain": case["domain"], "arms": arms,
            "pointwise_batches": points, "listwise_call": comparison, "pointwise_union_size": len(union)}


def collect(args):
    freeze, records, inputs = _load_inputs(args)
    sources = {"deterministic": Path(ranking.__file__), "judging": Path(judging.__file__), "collector": Path(__file__)}
    hashes = {key: digest(path) for key, path in sources.items()}
    if args.out.exists():
        raise ValueError("Choose a new ranked observations path.")
    partial = args.out.with_suffix(".partial.json")
    profile = args.profile
    observations = []
    identity = {"inputs": inputs, "profile": profile, "implementation_sha256": hashes}
    document = {**identity, "started_at_utc": datetime.now(timezone.utc).isoformat(), "observations": observations,
                "scientific_slate": FRONTIER}
    if partial.exists():
        document = _read(partial)
        if any(document[key] != value for key, value in identity.items()):
            raise ValueError("Ranking inputs or implementation changed. Start a new run.")
        observations = document["observations"]
    planned = freeze["cases"]
    if list(map(_id, observations)) != list(map(_id, planned[:len(observations)])):
        raise ValueError("The cached ranking receipt is not an ordered prefix.")
    controls, pace = {}, None
    if profile == "scientific":
        control = _load_sealed(args.deterministic)
        if control["inputs"] != inputs or list(map(_id, control["observations"])) != list(map(_id, planned)):
            raise ValueError("Scientific rankers require the complete matched deterministic receipt.")
        controls = {_id(row): row for row in control["observations"]}
        if not ai_gateway.status()["available"]:
            raise ValueError("The scientific ranking benchmark needs Hippo's configured OpenAI gateway.")
        pace = _ModelPacer(args.workspace)
        document["deterministic_sha256"] = digest(args.deterministic)
    start = perf_counter()
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        remaining = planned[len(observations):]
        tasks = [executor.submit(_deterministic, row, records) if profile == "deterministic" else
                 executor.submit(_scientific, row, records, controls[_id(row)], pace, args.workspace)
                 for row in remaining]
        for future in tasks:
            result = future.result()
            observations.append(result)
            write_json(partial, document)
            print(profile, result["id"], result["form"],
                  {name: value.get("scored_in_slate") for name, value in result["arms"].items()
                   if "scored_in_slate" in value}, flush=True)
    document["invocation_wall_seconds"] = round(perf_counter() - start, 4)
    _seal(args.out, document)
    partial.unlink(missing_ok=True)


def _nDCG(ids, grades, ideal):
    def dcg(values):
        return sum((2 ** grade - 1) / math.log2(index + 2) for index, grade in enumerate(values))

    denominator = dcg(ideal[:10])
    return dcg([grades.get(pid, 0) for pid in ids[:10]]) / denominator if denominator else None


def _case_metrics(arm, baseline, gold, review):
    direct = {pid for pid, grade in gold.items() if grade == 3}
    positions = {pid: index for index, pid in enumerate(arm["ranked_ids"], 1)}
    original = {pid: index for index, pid in enumerate(baseline["ranked_ids"], 1)}
    direct_ranks = {pid: positions.get(pid) for pid in sorted(direct)}
    delivered = arm["delivered_ids"]
    before = set(baseline["delivered_ids"])
    labels = [review[pid] for pid in delivered if pid in review]
    graded = {**{pid: LABELS[value] for pid, value in review.items() if LABELS[value] is not None}, **gold}
    grades_known = sorted(gold.values(), reverse=True)
    known_ranks = [position for position in direct_ranks.values() if position is not None]
    return {"known_direct_page": bool(direct.intersection(delivered)),
            "direct_ranks": direct_ranks,
            "known_direct_in_pool": bool(known_ranks),
            "recall": {str(k): sum(rank <= k for rank in known_ranks) / len(direct)
                       for k in (5, 10, 20, 50, 100)},
            "rr": 1 / min(known_ranks) if known_ranks else 0.0,
            "nDCG10_nominated": _nDCG(delivered, gold, grades_known),
            "nDCG10_with_sampled_grades": _nDCG(delivered, graded, sorted(graded.values(), reverse=True)),
            "precision10_fully_judged": (sum(graded[pid] == 3 for pid in delivered) / 10
                                          if len(delivered) == 10 and all(pid in graded for pid in delivered) else None),
            "graded_candidates_on_page": sum(pid in graded for pid in delivered),
            "masked_on_page": dict(Counter(labels)),
            "new_page_papers": len(set(delivered) - before),
            "page_jaccard": len(set(delivered) & before) / len(set(delivered) | before)
                            if delivered or before else None,
            "entered_page": sorted(direct.intersection(delivered) - before),
            "left_page": sorted(direct.intersection(before) - set(delivered)),
            "rank_promoted": sum(positions[pid] < original[pid] for pid in direct if pid in positions and pid in original),
            "rank_demoted": sum(positions[pid] > original[pid] for pid in direct if pid in positions and pid in original)}


def _means(values):
    numbers = [value for value in values if value is not None]
    return statistics.mean(numbers) if numbers else None


def _aggregate(rows, name):
    cases = [row["arms"][name] for row in rows if name in row["arms"]]
    values = [row["metrics"] for row in cases]
    masked = Counter()
    for value in values:
        masked.update(value["masked_on_page"])
    return {"n": len(values), "known_direct_first_page": sum(value["known_direct_page"] for value in values),
            "known_direct_in_pool": sum(value["known_direct_in_pool"] for value in values),
            "recall": {str(k): _means(value["recall"][str(k)] for value in values) for k in (5, 10, 20, 50, 100)},
            "MRR": _means(value["rr"] for value in values),
            "nDCG10_nominated": _means(value["nDCG10_nominated"] for value in values),
            "nDCG10_with_sampled_grades": _means(value["nDCG10_with_sampled_grades"] for value in values),
            "precision10_fully_judged": _means(value["precision10_fully_judged"] for value in values),
            "fully_judged_pages": sum(value["precision10_fully_judged"] is not None for value in values),
            "graded_candidates_on_page": sum(value["graded_candidates_on_page"] for value in values),
            "masked_on_page": masked,
            "masked_off_topic_fraction": masked["off_topic"] / masked.total() if masked.total() else None,
            "rank_promoted": sum(value["rank_promoted"] for value in values),
            "rank_demoted": sum(value["rank_demoted"] for value in values),
            "entered_page": sum(len(value["entered_page"]) for value in values),
            "left_page": sum(len(value["left_page"]) for value in values),
            "page_jaccard": _means(value["page_jaccard"] for value in values),
            "ranking_latency": times(arm.get("ranking_seconds") for arm in cases),
            "actually_assessed": sum(arm.get("scored_in_slate", 0) for arm in cases)}


def _paraphrases(rows, name):
    originals = {row["id"]: row for row in rows if row["form"] == "original"}
    results = []
    for row in rows:
        if row["form"] == "original" or name not in row["arms"] or name not in originals[row["id"]]["arms"]:
            continue
        first, second = (item["arms"][name] for item in (originals[row["id"]], row))
        left, right = set(first["delivered_ids"]), set(second["delivered_ids"])
        results.append({"id": row["id"], "form": row["form"],
                        "first_page_hit_in_both": all(item["metrics"]["known_direct_page"] for item in (first, second)),
                        "first_page_overlap": len(left & right) / len(left | right) if left or right else None})
    return results


def _cross_arms(cases, records, cross):
    if list(map(_id, cross["observations"])) != list(cases):
        raise ValueError("Cross-Encoder observations differ from the canonical question order.")
    results = {}
    for row in cross["observations"]:
        case = cases[_id(row)]
        pool = case["answer"]["unreranked_ids"]
        scores = row["scores"]
        if set(scores) - set(pool) or any(not math.isfinite(value) for value in scores.values()):
            raise ValueError("Cross-Encoder scores refer to an invalid candidate or value.")
        result = {}
        for depth in DEPTHS:
            head = pool[:depth]
            present = [pid for pid in head if pid in scores]
            elapsed = row["elapsed_seconds"]
            if depth is not None and len(present) < len(scores):
                elapsed, processed = 0.0, 0
                for batch in row["batches"]:
                    if processed >= len(present):
                        break
                    elapsed += batch["elapsed_seconds"]
                    processed += batch["count"]
            semantic = ranking.replace_prefix(pool, present, sorted(present, key=lambda pid: -scores[pid]))
            result[_profile("cross_encoder", depth)] = _entry(
                case, pool, semantic, records, elapsed, len(present))
            before = perf_counter()
            lexical = ranking.deterministic_rank("bm25", case["question"], pool,
                                                case["answer"]["pubmed_queries"], records, depth=depth)
            blended = merge_ranked([{"ids": semantic[:depth]}, {"ids": lexical[:depth]}], base_ids=pool)
            result[_profile("cross_bm25", depth)] = _entry(
                case, pool, blended, records, elapsed + perf_counter() - before, len(present))
        results[_id(row)] = result
    return results


def _staged_replay(case, row, records):
    """Keep unassessed positions and resolve categorical ties with the reported score."""
    base = row["arms"]["staged_priority"]["ranked_ids"]
    start = perf_counter()
    scores = {pid: value for receipt in row["pointwise_batches"] for pid, value in receipt["judgments"].items()}
    ordered = reorder_assessed(base, scores)
    result = _entry(case, case["answer"]["unreranked_ids"], ordered, records,
                    row["arms"]["staged_hybrid"]["ranking_seconds"] + perf_counter() - start, len(base[:FRONTIER]))
    result.update(scored_in_slate=len(set(base[:FRONTIER]).intersection(scores)),
                  evidence="Same pointwise judgments. No new inference.")
    return result


def score(args):
    freeze, records, inputs = _load_inputs(args)
    cases = {_id(case): case for case in freeze["cases"]}
    copied = {}
    for path in (args.deterministic, args.scientific):
        if path is None:
            continue
        result = _load_sealed(path)
        if result["inputs"] != inputs or list(map(_id, result["observations"])) != list(cases):
            raise ValueError("Ranked observations do not match the full frozen cases.")
        for row in result["observations"]:
            current = copied.setdefault(_id(row), {"id": row["id"], "form": row["form"],
                                                     "domain": row["domain"], "arms": {}})
            current["arms"].update(row["arms"])
            for field in ("pointwise_batches", "listwise_call", "pointwise_union_size"):
                if field in row:
                    current[field] = row[field]
    cross = _load_sealed(args.cross) if args.cross else None
    if cross:
        if {"freeze": cross["freeze_sha256"], "metadata": cross["metadata_sha256"]} != inputs:
            raise ValueError("Cross-Encoder inputs differ from the ranking freeze.")
        for identifier, arms in _cross_arms(cases, records, cross).items():
            copied[identifier]["arms"].update(arms)
    golds = {entry["id"]: {**entry.get("judgments", {}),
                         **{paper["pmid"]: paper["relevance"] for paper in entry["references"]}}
             for path in JUDGMENT_FILES for entry in _read(path)}
    review = _load_sealed(args.review) if args.review else None
    if review and review["inputs"] != inputs:
        raise ValueError("Masked relevance review differs from the ranking freeze.")
    blind = {(row["id"], row["form"]): {pid: info["label"] for pid, info in row["judgments"].items()}
             for row in review["observations"]} if review else {}
    rows = list(copied.values())
    for row in rows:
        case = cases[_id(row)]
        original_pool = set(case["answer"]["unreranked_ids"])
        if "pointwise_batches" in row:
            row["arms"]["staged_replay"] = _staged_replay(case, row, records)
        original = row["arms"]["observed_baseline"]
        for arm in row["arms"].values():
            order = arm["ranked_ids"]
            if len(order) != len(original_pool) or set(order) != original_pool:
                raise ValueError("A sealed ranking does not retain exactly the frozen candidates.")
            if not set(arm["delivered_ids"]) <= set(order[:10]):
                raise ValueError("A delivered paper is outside the recorded first page.")
            arm["metrics"] = _case_metrics(arm, original, golds[row["id"]], blind.get(_id(row), {}))
    originals = [row for row in rows if row["form"] == "original"]
    domains = sorted({row["domain"] for row in originals})
    names = sorted({name for row in rows for name in row["arms"]})
    summary = {name: {"overall": _aggregate(originals, name),
                      "domains": {domain: _aggregate([row for row in originals if row["domain"] == domain], name)
                                  for domain in domains}, "paraphrases": _paraphrases(rows, name)} for name in names}
    spend = [step.get("usage", {}).get("cost_usd") for row in rows
             for step in [*row.get("pointwise_batches", []), row.get("listwise_call", {})]]
    model_runs = {"pointwise_shared": [step for row in rows for step in row.get("pointwise_batches", [])],
                  "listwise": [row["listwise_call"] for row in rows if "listwise_call" in row]}
    reach = {}
    for depth in DEPTHS:
        cuts = [cases[_id(row)]["answer"]["unreranked_ids"][:depth] for row in originals]
        reach[str(depth) if depth else "full"] = sum(
            any(golds[row["id"]].get(pid) == 3 for pid in candidates) for row, candidates in zip(originals, cuts))
    report = {"inputs": inputs, "methods": summary, "observations": rows, "masked_review": review,
              "originals_with_known_direct_in_fusion_window": reach,
              "metadata_resources": _load_sealed(args.metadata).get("summary"),
              "cross_encoder_resources": {key: value for key, value in cross.items() if key != "observations"}
              if cross else None,
              "measured_model_calls": sum(amount is not None for amount in spend),
              "estimated_ranking_model_cost_usd": round(sum(amount for amount in spend if amount is not None), 8),
              "ranking_model_resources": {
                  method: {"statuses": Counter(receipt["status"] for receipt in receipts),
                           "estimated_cost_usd": sum(receipt["usage"].get("cost_usd", 0) for receipt in receipts),
                           "latency": times(receipt["elapsed_seconds"] for receipt in receipts)}
                  for method, receipts in model_runs.items()
              },
              "judgments_sha256": {path.name: digest(path) for path in JUDGMENT_FILES}}
    write_json(args.out, report)
    for name, data in summary.items():
        result = data["overall"]
        print(name, result["known_direct_first_page"], "/", result["n"], "MRR", result["MRR"], flush=True)


def _common(parser):
    parser.add_argument("--freeze", type=Path, required=True)
    parser.add_argument("--metadata", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(required=True)
    run = modes.add_parser("collect")
    _common(run)
    run.add_argument("--profile", choices=("deterministic", "scientific"), required=True)
    run.add_argument("--deterministic", type=Path)
    run.add_argument("--workspace", type=Path, required=True)
    run.add_argument("--workers", type=int, default=3)
    run.set_defaults(action=collect)
    grade = modes.add_parser("score")
    _common(grade)
    grade.add_argument("--deterministic", type=Path, required=True)
    grade.add_argument("--scientific", type=Path)
    grade.add_argument("--cross", type=Path)
    grade.add_argument("--review", type=Path)
    grade.set_defaults(action=score)
    args = parser.parse_args()
    args.action(args)


if __name__ == "__main__":
    main()
