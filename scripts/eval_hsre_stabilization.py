"""Compare abstract evidence and final HSRE ranking policies on sealed public pools."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab import ai_gateway, hsre_scientific_judging as judging, hsre_scientific_ranking as ranking
from evolab.hsre_ranked_delivery import reorder_assessed
from evolab.storage import write_json
from scripts.eval_hsre_decoupled import JUDGMENT_FILES, _ModelPacer, _load_sealed, _read, _seal, _utc
from scripts.eval_literature_qualification import digest, times
from scripts.eval_literature_retrieval import metrics


MODES = ("fixed", "full", "query_sentences", "query_context")
SLATE = 20
CROSS_DEPTH = 50
RANKING_RECEIPTS = ("freeze", "metadata-root", "deterministic", "scientific", "cross", "review")
ARMS = ("archived_staged", "cross_encoder_50", "cross_assisted", "deterministic_improved")
DEPTHS = ("5", "10", "20", "50", "100")


def _identity(row):
    return row["id"], row["form"]


def _hash(row, identifier, purpose):
    return sha256(f"hsre-stabilization-v1/{purpose}/{row['id']}/{row['form']}/{identifier}".encode()).hexdigest()


def _source(folder):
    paths = {name: folder / f"{name}.json" for name in RANKING_RECEIPTS}
    hashes = {name: digest(path) for name, path in paths.items()}
    archive = {name: _load_sealed(path) for name, path in paths.items()}
    forms = archive["freeze"]["cases"]
    profile = {"freeze": hashes["freeze"], "metadata": hashes["metadata-root"]}
    if archive["metadata-root"]["freeze_sha256"] != hashes["freeze"]:
        raise ValueError("Hydrated metadata and archived discovery do not match.")
    for name in ("deterministic", "scientific", "review"):
        if archive[name]["inputs"] != profile:
            raise ValueError(f"The archived {name} comparison used different fixed pools.")
    cross = archive["cross"]
    if cross["freeze_sha256"] != hashes["freeze"] or cross["metadata_sha256"] != hashes["metadata-root"]:
        raise ValueError("The approved Cross-Encoder used different fixed inputs.")
    if any(list(map(_identity, archive[name]["observations"])) != list(map(_identity, forms))
           for name in ("deterministic", "scientific", "cross")):
        raise ValueError("Archived ranking observations do not cover every question in order.")
    return archive, hashes


def _panel(forms):
    originals = [row for row in forms if row["form"] == "original"]
    domains = sorted({row["domain"] for row in originals})
    return [case for domain in domains for case in
            sorted((row for row in originals if row["domain"] == domain),
                   key=lambda row: _hash(row, "panel", "representation"))[
                       :2 if domain in {"surgery", "cell_molecular", "epidemiology"} else 1]]


def _collect(case, slates, representations, metadata, workspace, pacer, reused=None):
    observations = {}
    identifiers = sorted(set().union(*map(set, slates.values())),
                         key=lambda pid: _hash(case, pid, "masked-batch"))
    for name in sorted(representations, key=lambda mode: _hash(case, mode, "mode-order")):
        previous = reused or []
        judgments = {pid: grade for receipt in previous for pid, grade in receipt["judgments"].items()}
        to_assess = [pid for pid in identifiers if pid not in judgments]
        calls = []
        for start in range(0, len(to_assess), judging.BATCH_SIZE):
            batch = to_assess[start:start + judging.BATCH_SIZE]
            packet = judging.prepare_batch(
                case["question"], {pid: metadata[pid] for pid in batch},
                salt=f"stabilization-{case['id']}-{case['form']}-{start}",
                evidence_mode=name, excerpt_chars=850,
            )
            usage = {}
            with ai_gateway.scope(workspace / f"ablation-{case['id']}-{case['form']}",
                                  user="fixture", hosting_root=workspace,
                                  purposes={judging.PURPOSE}, literature_search=False), pacer.slot():
                result = judging.assess_batch(packet, mode="pointwise", usage=usage)
            calls.append({**result, "usage": usage, "requested_ids": batch,
                          "abstract_evidence": packet.get("abstract_evidence", {}),
                          "metadata_availability": packet["metadata_availability"]})
            judgments.update(result["judgments"])
        observations[name] = {"calls": calls, "judgments": judgments,
                              "previously_assessed": len(set(identifiers).intersection(
                                  pid for receipt in previous for pid in receipt["judgments"])),
                              "reused_receipts": len(previous)}
    return {"id": case["id"], "form": case["form"], "domain": case["domain"],
            "slates": slates, "representations": observations}


def _cross_order(case, scores):
    pool = case["answer"]["unreranked_ids"]
    prefix = pool[:CROSS_DEPTH]
    if not set(prefix) <= scores.keys():
        raise ValueError("The validated Cross-Encoder scores are missing results from the shared prefix.")
    return ranking.replace_prefix(pool, prefix, sorted(prefix, key=lambda pid: -scores[pid]))


def _slates(case, control, cross=None):
    priority = control["arms"]["staged_priority"]["ranked_ids"]
    result = {"deterministic": priority[:SLATE]}
    if cross is not None:
        result["cross"] = _cross_order(case, cross["scores"])[:SLATE]
    return result


def collect(args):
    if args.out.exists():
        raise ValueError("Choose a new stabilization observations path.")
    archive, sources = _source(args.ranking_root)
    profile = args.profile
    workspace = args.workspace
    workspace.mkdir(parents=True, exist_ok=True)
    pacer = _ModelPacer(workspace)
    if not ai_gateway.status()["available"]:
        raise ValueError("Hippo's existing governed OpenAI configuration is required for this benchmark.")
    metadata = archive["metadata-root"]["records"]
    all_forms = archive["freeze"]["cases"]
    forms = _panel(all_forms) if profile == "evidence" else all_forms
    methods = MODES if profile == "evidence" else (args.mode,)
    if any(name not in MODES for name in methods):
        raise ValueError("Select a measured evidence mode before running the final ablation.")
    controls = {_identity(row): row for row in archive["deterministic"]["observations"]}
    cross = {_identity(row): row for row in archive["cross"]["observations"]}
    initial = _load_sealed(args.evidence) if args.evidence else None
    if initial and (initial["sources"] != sources or initial["profile"] != "evidence"):
        raise ValueError("Evidence judgments were not collected on the exact frozen inputs.")
    reused = {_identity(row): row["representations"][args.mode]["calls"]
              for row in initial["observations"]} if initial else {}
    identities = [list(_identity(case)) for case in forms]
    interface = {"judging": digest(Path(judging.__file__)), "collector": digest(Path(__file__))}
    from evolab import hsre_abstract_evidence

    interface["evidence"] = digest(Path(hsre_abstract_evidence.__file__))
    header = {"profile": profile, "modes": list(methods), "sources": sources, "planned_cases": identities,
              "implementation_sha256": interface,
              "model_config": ai_gateway.status()["model"],
              "slate_depth": SLATE, "cross_depth": CROSS_DEPTH if profile != "evidence" else None}
    partial = args.out.with_suffix(".partial.json")
    data = {**header, "started_at_utc": _utc(), "observations": []}
    if partial.exists():
        data = _read(partial)
        if any(data[key] != value for key, value in header.items()):
            raise ValueError("The partial receipt belongs to a different protocol.")
    offset = len(data["observations"])
    if [list(_identity(row)) for row in data["observations"]] != identities[:offset]:
        raise ValueError("The partial receipt does not cover an ordered question prefix.")
    with ThreadPoolExecutor(max_workers=args.workers) as workers:
        tasks = [workers.submit(
            _collect, case, _slates(case, controls[_identity(case)],
                                     cross[_identity(case)] if profile != "evidence" else None),
            methods, metadata, workspace, pacer, reused.get(_identity(case)))
            for case in forms[offset:]]
        for task in tasks:
            result = task.result()
            data["observations"].append(result)
            write_json(partial, data)
            print(profile, result["id"], result["form"],
                  {name: len(value["judgments"]) for name, value in result["representations"].items()}, flush=True)
    _seal(args.out, data)
    partial.unlink(missing_ok=True)


def _labels(archive):
    official = {row["id"]: row for path in JUDGMENT_FILES for row in _read(path)}
    masked = {_identity(row): {pid: item["label"] for pid, item in row["judgments"].items()}
              for row in archive["review"]["observations"]}
    return official, masked


def _grade(case, ranked, previous, official, masked, model_judgments, metadata):
    pool = case["answer"]["unreranked_ids"]
    if len(ranked) != len(pool) or set(ranked) != set(pool):
        raise ValueError("A ranker changed the exact frozen candidate pool.")
    delivered = ranking.displayed_ids(ranked, metadata)
    gold = {item["pmid"] for item in official["references"] if item["relevance"] == 3}
    position = {pid: index for index, pid in enumerate(ranked, start=1)}
    prior_position = {pid: index for index, pid in enumerate(previous, start=1)}
    rated = {pid: label for pid, label in masked.items() if label != "uncertain"}
    rated.update({pid: "direct" for pid in gold})
    comparison = Counter()
    for pid in model_judgments.keys() & rated.keys():
        observed, expected = model_judgments[pid]["label"], rated[pid]
        comparison["judged"] += 1
        comparison["exact_grade"] += observed == expected
        comparison["direct_agreement"] += (observed == "direct") == (expected == "direct")
        comparison["judged_direct"] += expected == "direct"
        comparison["found_direct"] += expected == observed == "direct"
        comparison["direct_precision_denominator"] += observed == "direct"
    gained = gold.intersection(delivered) - set(previous[:10])
    lost = gold.intersection(previous[:10]) - set(delivered)
    return {
        "ranked_ids": ranked, "delivered_ids": delivered, "search_metrics": metrics(official, ranked),
        "known_direct_first_page": bool(gold.intersection(delivered)), "entered_first_page": sorted(gained),
        "left_first_page": sorted(lost),
        "promoted": sum(position[pid] < prior_position[pid] for pid in gold & position.keys()),
        "demoted": sum(position[pid] > prior_position[pid] for pid in gold & position.keys()),
        "agreement": comparison, "masked_page": Counter(masked[pid] for pid in delivered if pid in masked),
        "first_known_ranks": {pid: position.get(pid) for pid in sorted(gold)},
    }


def _mean(numbers):
    values = list(numbers)
    return sum(values) / len(values) if values else None


def _aggregate(rows):
    grade = [row["grade"] for row in rows]
    calls = [receipt for row in rows for receipt in row.get("calls", ())]
    agreement, masked = Counter(), Counter()
    for row in grade:
        agreement.update(row["agreement"])
        masked.update(row["masked_page"])
    return {
        "questions": len(rows), "known_page_hits": sum(row["known_direct_first_page"] for row in grade),
        "known_pool_hits": sum(bool(row["search_metrics"]["recall"]) for row in grade),
        "recall": {k: _mean(row["search_metrics"]["recall_at"][k] for row in grade) for k in DEPTHS},
        "mrr": _mean(row["search_metrics"]["reciprocal_rank"] for row in grade),
        "entered_page": sum(len(row["entered_first_page"]) for row in grade),
        "left_page": sum(len(row["left_first_page"]) for row in grade),
        "promoted": sum(row["promoted"] for row in grade), "demoted": sum(row["demoted"] for row in grade),
        "masked_page": masked, "agreement": agreement,
        "new_calls": len([receipt for receipt in calls if receipt["usage"].get("model")]),
        "call_status": Counter(receipt["status"] for receipt in calls),
        "new_input_tokens": sum(receipt["usage"].get("input_tokens", 0) for receipt in calls),
        "new_output_tokens": sum(receipt["usage"].get("output_tokens", 0) for receipt in calls),
        "new_cost_usd": round(sum(receipt["usage"].get("cost_usd", 0) for receipt in calls), 8),
        "new_batched_inference_seconds": times(sum(receipt["elapsed_seconds"] for receipt in row["calls"])
                                               for row in rows if row.get("calls")),
        "model_judgments": sum(row.get("judged_papers", 0) for row in rows),
        "abstract_availability": Counter(state for receipt in calls
                                         for state in receipt["metadata_availability"].values()),
    }


def score(args):
    archive, hashes = _source(args.ranking_root)
    observations = _load_sealed(args.observations)
    if observations["sources"] != hashes or observations["planned_cases"] != [
            list(_identity(row)) for row in observations["observations"]]:
        raise ValueError("Scoring requires the complete sealed development observations.")
    forms = {_identity(row): row for row in archive["freeze"]["cases"]}
    controls = {_identity(row): row for row in archive["deterministic"]["observations"]}
    previous = {_identity(row): row for row in archive["scientific"]["observations"]}
    cross = {_identity(row): row for row in archive["cross"]["observations"]}
    metadata = archive["metadata-root"]["records"]
    official, masked = _labels(archive)
    methods = {}
    profile = observations["profile"]
    for row in observations["observations"]:
        key = _identity(row)
        case = forms[key]
        deterministic = controls[key]["arms"]["staged_priority"]["ranked_ids"]
        archived_judgments = {pid: item for receipt in previous[key]["pointwise_batches"]
                             for pid, item in receipt["judgments"].items()}
        frozen = reorder_assessed(deterministic, archived_judgments)
        if profile == "evidence":
            prepared = {name: (deterministic, item["judgments"], item["calls"])
                        for name, item in row["representations"].items()}
        else:
            item = row["representations"][observations["modes"][0]]
            cross_order = _cross_order(case, cross[key]["scores"])
            prepared = {
                "archived_staged": (deterministic, archived_judgments, []),
                "cross_encoder_50": (cross_order, {}, []),
                "cross_assisted": (cross_order, item["judgments"], item["calls"]),
                "deterministic_improved": (deterministic, item["judgments"], item["calls"]),
            }
        for name, (order, judgments, calls) in prepared.items():
            head = order[:SLATE]
            relevant_judgments = {pid: judgments[pid] for pid in head if pid in judgments}
            ranked = reorder_assessed(order, relevant_judgments)
            result = {"id": case["id"], "form": case["form"], "domain": case["domain"],
                      "calls": calls, "judged_papers": len(relevant_judgments),
                      "grade": _grade(case, ranked, frozen, official[case["id"]], masked.get(key, {}),
                                      relevant_judgments, metadata)}
            methods.setdefault(name, []).append(result)
    summary = {}
    for name, rows in methods.items():
        originals = [row for row in rows if row["form"] == "original"]
        by_id = {row["id"]: row for row in originals}
        summary[name] = {
            "overall": _aggregate(originals),
            "domains": {domain: _aggregate([row for row in originals if row["domain"] == domain])
                        for domain in sorted({row["domain"] for row in originals})},
            "paraphrases": [{"id": row["id"], "form": row["form"], "both_hit":
                             row["grade"]["known_direct_first_page"] and
                             by_id[row["id"]]["grade"]["known_direct_first_page"]}
                            for row in rows if row["form"] != "original"],
        }
        print(name, json.dumps(summary[name]["overall"]), flush=True)
    report = {"profile": profile, "modes": observations["modes"], "slate_depth": SLATE,
              "cross_depth": CROSS_DEPTH if profile == "ablation" else None,
              "source_sha256": hashes, "observations_sha256": digest(args.observations),
              "methods": summary, "per_question": methods,
              "accounting": ("C and D share one actual union of assessments and must not have their costs added. "
                             "Selected evidence assessments from phase one are reused when available. "
                             "Only emitted calls are priced in the new-call figures. Archived baselines retain "
                             "the separately measured costs in the ranking milestone."),
              "labels": {"nominated": {path.name: digest(path) for path in JUDGMENT_FILES},
                         "matching_automated_masked": hashes["review"]}}
    write_json(args.out, report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    run = commands.add_parser("collect")
    run.add_argument("--profile", choices=("evidence", "ablation"), required=True)
    run.add_argument("--mode", choices=MODES)
    run.add_argument("--evidence", type=Path)
    run.add_argument("--workspace", type=Path, required=True)
    run.add_argument("--workers", type=int, default=4)
    run.set_defaults(action=collect)
    grade = commands.add_parser("score")
    grade.add_argument("--observations", type=Path, required=True)
    grade.set_defaults(action=score)
    for command in (run, grade):
        command.add_argument("--ranking-root", type=Path, required=True)
        command.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.action(args)


if __name__ == "__main__":
    main()
