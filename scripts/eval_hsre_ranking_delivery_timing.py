"""Measure cold metadata for frozen staged slates, with no discovery requests."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from scripts.eval_hsre_decoupled import _Pacer, _load_sealed, _seal
from scripts.eval_hsre_rank_freeze import BATCH_SIZE, PUBMED_SPACING_SECONDS, _fetch, _pack
from scripts.eval_hsre_ranking import _id
from scripts.eval_literature_qualification import digest, times


def run(args):
    if args.out.exists():
        raise ValueError("Choose a new cold metadata timing receipt.")
    freeze = _load_sealed(args.freeze)
    stages = _load_sealed(args.standalone)
    freeze_hash = digest(args.freeze)
    if stages["inputs"]["freeze"] != freeze_hash:
        raise ValueError("Standalone ranking timing must match the identical search freeze.")
    cases = {_id(case): case for case in freeze["cases"]}
    pace = _Pacer(PUBMED_SPACING_SECONDS)

    def measure(stage):
        case = cases[_id(stage)]
        delivered = {paper["id"] for paper in case["answer"]["first_page"] if paper.get("title")}
        identifiers = [pid for pid in case["answer"]["unreranked_ids"] if pid not in delivered]
        began = perf_counter()
        receipts = [_fetch(batch, args.workspace, pace)[1] for batch in _pack(identifiers, BATCH_SIZE)]
        hydrate_seconds = round(perf_counter() - began, 6)
        return {"id": case["id"], "form": case["form"], "domain": case["domain"],
                "first_screen_seconds": case["pages"][0]["elapsed_seconds"] if case["pages"] else None,
                "archived_discovery_completion_seconds": case["elapsed_seconds"],
                "actual_fetch_seconds": hydrate_seconds, "metadata_receipts": receipts,
                "actual_parallel_assessment_seconds": stage["elapsed_with_admission_seconds"],
                "projected_ranked_ready_seconds": (
                    case["elapsed_seconds"] + hydrate_seconds + stage["elapsed_with_admission_seconds"])}

    with ThreadPoolExecutor(max_workers=3) as workers:
        observations = list(workers.map(measure, stages["observations"]))
    receipts = [receipt for row in observations for receipt in row["metadata_receipts"]]
    summary = {"sample": len(observations), "metadata_requests": sum(row["requests"] for row in receipts),
               "metadata_bytes": sum(row["response_bytes"] for row in receipts),
               "metadata_failures": sum(row["status"] != "ready" for row in receipts),
               "esearch_requests": 0,
               "first_screen_original": times(row["first_screen_seconds"] for row in observations),
               "actual_metadata_fetch": times(row["actual_fetch_seconds"] for row in observations),
               "actual_standalone_ranking": times(row["actual_parallel_assessment_seconds"] for row in observations),
               "projected_ranked_ready": times(row["projected_ranked_ready_seconds"] for row in observations)}
    _seal(args.out, {"freeze_sha256": freeze_hash, "standalone_sha256": digest(args.standalone),
                     "summary": summary, "observations": observations,
                     "protocol": "Archived cold discoveries plus separate live metadata and parallel ranking "
                                 "measurements on the same eight cases. Combined timings are projections."})
    print(json.dumps(summary, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("freeze", "standalone", "workspace", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
