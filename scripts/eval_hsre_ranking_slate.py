"""Time a standalone staged scientific slate without sharing other arms' calls."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab import hsre_scientific_judging as judging, hsre_scientific_ranking as ranking
from scripts.eval_hsre_decoupled import _ModelPacer, _load_sealed, _seal
from scripts.eval_hsre_ranking import FRONTIER, _id, _key, _load_inputs, _model_call


def collect(args):
    freeze, metadata, inputs = _load_inputs(args)
    frozen_controls = _load_sealed(args.deterministic)
    if frozen_controls["inputs"] != inputs:
        raise ValueError("The standalone slate must use the same frozen metadata and pools.")
    if args.out.exists():
        raise ValueError("Choose a new standalone timing receipt path.")
    controls = {_id(row): row for row in frozen_controls["observations"]}
    originals = [row for row in freeze["cases"] if row["form"] == "original"]
    domains = sorted({row["domain"] for row in originals})
    sample = [row for domain in domains for row in
              sorted((item for item in originals if item["domain"] == domain),
                     key=lambda item: _key(item, "standalone", "timing-panel"))[:2 if domain == "surgery" else 1]]
    pace = _ModelPacer(args.workspace)
    observations = []
    with ThreadPoolExecutor(max_workers=2) as workers:
        for case in sample:
            priority = controls[_id(case)]["arms"]["staged_priority"]["ranked_ids"]
            head = priority[:FRONTIER]
            requested = sorted(head, key=lambda pid: _key(case, pid, "standalone-slate"))
            start = perf_counter()
            futures = [workers.submit(
                _model_call, case, "pointwise", requested[at:at + judging.BATCH_SIZE], metadata,
                pace, args.workspace, f"staged-standalone-{at}",
            ) for at in range(0, len(requested), judging.BATCH_SIZE)]
            receipts = [future.result() for future in futures]
            evaluations = {pid: item for receipt in receipts for pid, item in receipt["judgments"].items()}
            result = ranking.replace_prefix(priority, head, judging.pointwise_order(head, evaluations))
            elapsed = round(perf_counter() - start, 6)
            observations.append({"id": case["id"], "form": case["form"], "domain": case["domain"],
                                 "eligible": len(head), "assessed": len(evaluations), "calls": receipts,
                                 "delivered_ids": ranking.displayed_ids(result, metadata),
                                 "elapsed_with_admission_seconds": elapsed,
                                 "longest_observed_gateway_call_seconds": max(
                                     receipt["elapsed_seconds"] for receipt in receipts)})
            print(case["id"], len(evaluations), f"{elapsed:.2f}s", flush=True)
    _seal(args.out, {"inputs": inputs, "observations": observations,
                     "protocol": "Eight deterministic stratified originals, with independent concurrent pointwise batches."})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("freeze", "metadata", "deterministic", "workspace", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    collect(parser.parse_args())


if __name__ == "__main__":
    main()
