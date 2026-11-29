"""Verify progressive ranked pages without changing frozen discovery or its timing."""

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab.hsre_ranked_delivery import search, search_staged
from scripts.eval_hsre_decoupled import JUDGMENT_FILES, _read, _seal
from scripts.eval_hsre_ranking import _id, _load_inputs
from scripts.eval_literature_qualification import digest, times


def run(args):
    freeze, records, inputs = _load_inputs(args)
    evidence = _read(args.results)
    if evidence["inputs"] != inputs or args.method not in evidence["methods"]:
        raise ValueError("Delivery needs a measured method on the same frozen pools.")
    cases = {_id(case): case for case in freeze["cases"]}
    ranked = {_id(row): row for row in evidence["observations"]}
    observations = []
    for identity, case in cases.items():
        answer = case["answer"]
        scored = ranked[identity]
        selected = scored["arms"][args.method]
        pages = []

        def archived_discover(text, *, on_first_page):
            if text != case["question"]:
                raise ValueError("The original discovery wording changed.")
            for page in case["pages"]:
                on_first_page(page)
            return answer

        options = {"discover": archived_discover, "publish": pages.append,
                   "hydrate": lambda pids: {pid: records[pid] for pid in pids if pid in records}}
        if args.method == "staged_replay":
            judgments = {pid: item for receipt in scored["pointwise_batches"]
                         for pid, item in receipt["judgments"].items()}
            result = search_staged(case["question"], **options,
                                   assess=lambda _, subset: {pid: judgments[pid] for pid in subset if pid in judgments})
        else:
            result = search(case["question"], **options,
                            rerank=lambda question, discovery, metadata: selected["ranked_ids"])
        final_ids = [paper["id"] for paper in result["ranked_page"]["papers"]]
        if (final_ids != selected["delivered_ids"] or result["ranking_status"] != "ready"
                or result["ranked_page"]["replace_visible_page"] or len(pages) > 2):
            raise ValueError(f"The experimental delivery path differs for {identity}.")
        initial = next((page for page in case["pages"] if page["first_page"]), None)
        observed_first = initial["elapsed_seconds"] if initial else None
        predicted_ready = case["elapsed_seconds"] + selected["ranking_seconds"]
        observations.append({"id": case["id"], "form": case["form"], "domain": case["domain"],
                             "first_screen": [paper["id"] for paper in initial["first_page"]] if initial else [],
                             "ranked_page": final_ids, "retained_from_first_screen": result["first_screen_papers_retained"],
                             "replaced_from_first_screen": result["first_screen_papers_replaced"],
                             "observed_cold_first_screen_seconds": observed_first,
                             "observed_cold_discovery_completion_seconds": case["elapsed_seconds"],
                             "measured_rank_seconds": selected["ranking_seconds"],
                             "projected_ranked_page_ready_seconds_preloaded_metadata": round(predicted_ready, 6),
                             "observed_local_delivery_replay_seconds": result["ranked_page"]["elapsed_seconds"]})
    if args.out.exists():
        raise ValueError("Choose a new delivery observation path.")
    _seal(args.out, {"inputs": inputs, "methods_sha256": digest(args.results),
                     "method": args.method, "observations": observations})


def score(path):
    from scripts.eval_hsre_decoupled import _load_sealed

    report = _load_sealed(path)
    known = {row["id"]: {paper["pmid"] for paper in row["references"] if paper["relevance"] == 3}
             for source in JUDGMENT_FILES for row in _read(source)}
    rows = [row for row in report["observations"] if row["form"] == "original"]
    initial = [row["observed_cold_first_screen_seconds"] for row in rows]
    relevant = []
    for row in rows:
        papers = known[row["id"]]
        relevant.append(row["observed_cold_first_screen_seconds"] if papers.intersection(row["first_screen"]) else
                        row["projected_ranked_page_ready_seconds_preloaded_metadata"]
                        if papers.intersection(row["ranked_page"]) else None)
    return {
        "originals": len(rows),
        "ranked_known_direct": sum(bool(known[row["id"]].intersection(row["ranked_page"])) for row in rows),
        "observed_original_first_populated": times(initial),
        "measured_ranking_in_isolation": times(row["measured_rank_seconds"] for row in rows),
        "observed_original_full_discovery": times(row["observed_cold_discovery_completion_seconds"] for row in rows),
        "projected_ranked_ready_with_preloaded_metadata": times(
            row["projected_ranked_page_ready_seconds_preloaded_metadata"] for row in rows),
        "first_known_direct_observed_or_projected": times(relevant),
        "first_screen_papers_retained": times(row["retained_from_first_screen"] for row in rows),
        "local_delivery_replay_overhead": times(row["observed_local_delivery_replay_seconds"] for row in rows),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("freeze", "metadata", "results", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--method", required=True)
    args = parser.parse_args()
    run(args)
    import json

    print(json.dumps(score(args.out), indent=2))


if __name__ == "__main__":
    main()
