"""Measure live, isolated HSRE search from planning to both delivered pages."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab import ai_gateway, hsre_direct_planning, hsre_scientific_judging, hsre_stabilized_search as stage
from evolab.storage import write_json
from scripts.eval_hsre_decoupled import JUDGMENT_FILES, _ModelPacer, _identity, _load_sealed, _read, _seal, questions
from scripts.eval_hsre_pipeline import _without_abstracts
from scripts.eval_literature_qualification import digest, times


EVIDENCE_MODES = ("legacy", "fixed", "full", "query_sentences", "query_context")


def _sample(frozen, count):
    public = {_identity(row): row for row in questions()}
    rows = frozen["cases"]
    for row in rows:
        if public.get(_identity(row)) != {key: row[key] for key in ("id", "form", "domain", "question")}:
            raise ValueError("Live timing accepts only the authorized exposed public questions.")
    domains = {}
    for row in rows:
        if row["form"] == "original":
            domains.setdefault(row["domain"], []).append(row)
    for grouped in domains.values():
        grouped.sort(key=lambda row: sha256(f"hsre-integrated-v1|{row['id']}".encode()).hexdigest())
    order = sorted(domains, key=lambda domain: (domain != "surgery", domain))
    sequenced = [domains[domain][index] for index in range(max(map(len, domains.values())))
                 for domain in order if index < len(domains[domain])]
    if not 1 <= count <= len(sequenced):
        raise ValueError("Sample size is outside the available exposed originals.")
    return sequenced[:count]


def _cross_runtime(assets):
    # This standalone collector runs cases sequentially and waits for PubMed workers to
    # finish before local scoring. The offline runtime guard is scoped to model work.
    import os
    import socket
    from unittest.mock import patch
    from scripts.eval_hsre_cross_cpu import OFFLINE, _no_network, load_model, score_pairs

    start = perf_counter()
    with patch.dict(os.environ, OFFLINE), patch.object(socket.socket, "connect", _no_network):
        runtime = load_model(assets, 6)
    load_seconds = round(perf_counter() - start, 6)

    def score(question, records):
        identifiers = list(records)
        rankings = {}
        with patch.dict(os.environ, OFFLINE), patch.object(socket.socket, "connect", _no_network):
            for offset in range(0, len(identifiers), 12):
                batch = identifiers[offset:offset + 12]
                logits, _ = score_pairs(runtime, question, [records[pid] for pid in batch])
                rankings.update(zip(batch, logits, strict=True))
        return rankings

    return score, load_seconds


def _case(row, name, workspace, metadata, plan, args, cross, pubmed_pace, model_pace):
    scope = workspace / f"{name}-{row['id']}"
    callbacks = []

    def observe(page):
        callbacks.append({"kind": page["kind"], "ids": [paper["id"] for paper in page["papers"]],
                          "elapsed_seconds": round(perf_counter() - started, 6)})

    with ai_gateway.scope(
        scope, user="fixture", hosting_root=workspace, literature_search=True,
        purposes={hsre_direct_planning.PURPOSE, hsre_scientific_judging.PURPOSE},
    ):
        started = perf_counter()
        result = stage.search(
            row["question"], evidence_mode=None if args.evidence_mode == "legacy" else args.evidence_mode,
            priority=args.priority, cross_scores=cross, metadata_cache=metadata, plan_receipt=plan,
            pacer=pubmed_pace, model_slot=model_pace.slot, publish=observe,
        )
        result["timings"]["completion_seconds"] = round(perf_counter() - started, 6)
    if [(event["kind"], event["ids"]) for event in callbacks] != [
        (event["kind"], event["ids"]) for event in result["events"]
    ]:
        raise ValueError("The consumer did not receive the advertised page.")
    observed = {event["kind"]: event["elapsed_seconds"] for event in callbacks}
    result["timings"].update(first_screen_seconds=observed.get("first_page"),
                             ranked_page_seconds=observed.get("ranked_page_ready"))
    result["delivery_callbacks"] = callbacks
    return result


def _comparability(cold, warm):
    baseline = set(cold["discovery"]["unreranked_ids"])
    repeated = set(warm["discovery"]["unreranked_ids"])
    left = [row["query"] for row in cold["discovery"]["pubmed_queries"]]
    right = [row["query"] for row in warm["discovery"]["pubmed_queries"]]
    return {"same_queries": left == right, "same_pool": baseline == repeated,
            "same_pool_order": cold["discovery"]["unreranked_ids"] == warm["discovery"]["unreranked_ids"],
            "pool_overlap": len(baseline & repeated) / len(baseline | repeated) if baseline or repeated else 1.0,
            "cold_pool_count": len(baseline), "warm_pool_count": len(repeated)}


def collect(args):
    if args.out.exists():
        raise ValueError("Choose a new live timing receipt.")
    gateway = ai_gateway.status()
    if not gateway.get("available") or gateway.get("provider") != "openai":
        raise ValueError("Configure the existing OpenAI gateway before live measurement.")
    if args.expected_model and args.expected_model != gateway["model"]:
        raise ValueError("The configured OpenAI model differs from the requested timing policy.")
    freeze = _load_sealed(args.freeze)
    rows = _sample(freeze, args.sample)
    if (args.priority == "medcpt") != bool(args.cross_assets):
        raise ValueError("MedCPT priority requires the approved local Cross-Encoder asset directory.")
    cross, startup = _cross_runtime(args.cross_assets) if args.cross_assets else (None, None)
    args.workspace.mkdir(parents=True, exist_ok=True)
    pubmed_pace, model_pace = stage.PubMedPacer(), _ModelPacer(args.workspace)
    records = []
    policy = {"priority": args.priority, "evidence_mode": args.evidence_mode,
              "configured_model": gateway["model"], "reuse_plan_in_warm": args.reuse_plan,
              "cold_only": args.cold_only, "cross_startup_seconds": startup,
              "cross_asset_manifest_sha256": digest(args.cross_assets / "prepared.json") if startup else None,
              "max_esearch": 4, "efetch_batch": stage.EFETCH_BATCH, "efetch_workers": stage.EFETCH_WORKERS,
              "assessment_workers": stage.ASSESSMENT_WORKERS, "scientific_slate": 20}
    files = ("hsre_stabilized_search.py", "hsre_independent_discovery.py", "hsre_direct_planning.py",
             "hsre_scientific_ranking.py", "hsre_scientific_judging.py", "hsre_ranked_delivery.py")
    files += ("hsre_abstract_evidence.py",) if (ROOT / "evolab" / "hsre_abstract_evidence.py").exists() else ()
    run = {"freeze_sha256": digest(args.freeze), "source_sha256": {
        name: digest(ROOT / "evolab" / name) for name in files
    }, "policy": policy, "observations": records}
    partial = args.out.with_suffix(".partial.json")
    for row in rows:
        metadata = stage.MetadataCache()
        cold = _case(row, "cold", args.workspace, metadata, None, args, cross, pubmed_pace, model_pace)
        output = {"id": row["id"], "domain": row["domain"], "form": row["form"],
                  "cold": _without_abstracts(cold)}
        print(row["id"], "cold", cold["timings"], flush=True)
        if not args.cold_only:
            plan = cold["discovery"]["planning"] if args.reuse_plan else None
            warm = _case(row, "warm", args.workspace, metadata, plan, args, cross, pubmed_pace, model_pace)
            output.update(warm=_without_abstracts(warm), comparison=_comparability(cold, warm))
            print(row["id"], "warm", warm["timings"], output["comparison"], flush=True)
        records.append(output)
        write_json(partial, run)
    if run["source_sha256"] != {name: digest(ROOT / "evolab" / name) for name in files}:
        raise ValueError("Candidate sources changed during live measurement.")
    _seal(args.out, run)
    partial.unlink(missing_ok=True)


def _direct(rows, known):
    "Report the first actual event containing a known directly relevant paper."
    return next((event["elapsed_seconds"] for event in rows if known.intersection(event["ids"])), None)


def _summarize(rows, arm, labels):
    if not rows:
        raise ValueError("Empty live timing observation.")
    observed = [row[arm] for row in rows]
    keys = observed[0]["timings"]
    stage_times = {key: times(run["timings"][key] for run in observed) for key in keys}
    stage_times["first_screen_seconds"] = times(
        next((event["elapsed_seconds"] for event in run["delivery_callbacks"]
              if event["kind"] == "first_page" and event["ids"]), None)
        for run in observed
    )
    relevant = [_direct(row[arm]["delivery_callbacks"], labels[row["id"]]) for row in rows]
    first = sum(any(event["kind"] == "first_page" and labels[row["id"]].intersection(event["ids"])
                    for event in row[arm]["events"]) for row in rows)
    ranked = sum(any(event["kind"] == "ranked_page_ready" and labels[row["id"]].intersection(event["ids"])
                     for event in row[arm]["events"]) for row in rows)
    provider = [call for run in observed for call in run["provider_requests"]]
    models = [call for run in observed for call in run["model_calls"]]
    usage = [call["usage"] for call in models if call["usage"]]
    per_case_cost = [sum(call["usage"].get("cost_usd", 0) for call in run["model_calls"] if call["usage"])
                     for run in observed]
    return {"cases": len(rows), "timings": stage_times,
            "first_known_direct_seconds": times(relevant), "known_first_screen_cases": first,
            "known_ranked_page_cases": ranked,
            "known_pool_cases": sum(bool(labels[row["id"]].intersection(row[arm]["ranked_ids"])) for row in rows),
            "candidate_preservation_cases": sum(
                sorted(run["ranked_ids"]) == sorted(run["discovery"]["unreranked_ids"]) for run in observed
            ),
            "provider_calls": Counter(call["endpoint"] for call in provider),
            "provider_transport_failures": sum(call["status"] != "completed" for call in provider),
            "provider_bytes": sum(call.get("bytes", 0) for call in provider),
            "metadata_id_reuses": sum(run["metadata"]["efetch_reused_ids"] for run in observed),
            "metadata_available": sum(run["metadata"]["available"] for run in observed),
            "model_attempts": Counter(call["stage"] for call in models),
            "model_usage_receipts": len(usage),
            "model_names": sorted({call.get("model") for call in usage if call.get("model")}),
            "model_admission_seconds": times(call["admission_seconds"] for call in models),
            "max_esearch_per_case": max(run["discovery"]["pubmed_search_calls"] for run in observed),
            "max_model_attempts_per_case": max(len(run["model_calls"]) for run in observed),
            "model_input_tokens": sum(call.get("input_tokens", 0) for call in usage),
            "model_output_tokens": sum(call.get("output_tokens", 0) for call in usage),
            "estimated_model_cost_usd": sum(per_case_cost),
            "estimated_model_cost_per_case_usd": times(per_case_cost)}


def score(args):
    if args.out.exists():
        raise ValueError("Choose a new scored timing artifact.")
    run = _load_sealed(args.observations)
    labels = {row["id"]: {paper["pmid"] for paper in row["references"] if paper["relevance"] >= 3}
              for source in JUDGMENT_FILES for row in _read(source)}
    rows = run["observations"]
    if not rows or not all(row["id"] in labels for row in rows):
        raise ValueError("The observation receipt does not match the exposed expert reference pool.")
    frozen = {"policy": run["policy"], "observations_sha256": digest(args.observations),
              "freeze_sha256": run["freeze_sha256"], "source_sha256": run["source_sha256"],
              "cold": _summarize(rows, "cold", labels)}
    if not run["policy"]["cold_only"]:
        frozen["warm"] = _summarize(rows, "warm", labels)
        pairs = [row["comparison"] for row in rows]
        frozen["comparability"] = {"same_queries": sum(row["same_queries"] for row in pairs),
                                   "same_pool": sum(row["same_pool"] for row in pairs),
                                   "same_pool_order": sum(row["same_pool_order"] for row in pairs),
                                   "pool_overlap": times(row["pool_overlap"] for row in pairs)}
        same_pool = [row for row in rows if row["comparison"]["same_queries"] and row["comparison"]["same_pool"]]
        if same_pool:
            frozen["matching_query_and_pool_subset"] = {
                arm: _summarize(same_pool, arm, labels) for arm in ("cold", "warm")
            }
    _seal(args.out, {**frozen, "observations": rows})
    print(json.dumps(frozen, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    run = commands.add_parser("collect")
    for name in ("freeze", "workspace", "out"):
        run.add_argument(f"--{name}", type=Path, required=True)
    run.add_argument("--sample", type=int, default=8)
    run.add_argument("--evidence-mode", choices=EVIDENCE_MODES, default="legacy")
    run.add_argument("--priority", choices=stage.PRIORITIES, default="deterministic")
    run.add_argument("--cross-assets", type=Path)
    run.add_argument("--expected-model")
    run.add_argument("--reuse-plan", action="store_true")
    run.add_argument("--cold-only", action="store_true")
    run.set_defaults(action=collect)
    grade = commands.add_parser("score")
    grade.add_argument("--observations", type=Path, required=True)
    grade.add_argument("--out", type=Path, required=True)
    grade.set_defaults(action=score)
    args = parser.parse_args()
    args.action(args)


if __name__ == "__main__":
    main()
