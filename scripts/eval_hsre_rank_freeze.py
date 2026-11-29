"""Freeze the direct planner's candidate pools and fetch metadata without searching."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab import ai_gateway, literature_discovery, literature_four_query
from evolab.storage import write_json
from scripts.eval_hsre_decoupled import QUESTION_FILES, _Pacer, _identity, _load_sealed, _seal, _utc, questions
from scripts.eval_literature_qualification import digest


BATCH_SIZE = 100
WORKERS = 4
PUBMED_SPACING_SECONDS = .40
BASELINE_PROFILE = "direct"
PMID = re.compile(r"[1-9][0-9]{0,11}")
ARCHIVED_SOURCE_HASH = "271b19c09e55f635d27d5fa706c67b9cafbf697ad3bf9d8c1016bc185c0d3e4c"
DISCOVERY_SETTINGS = {"pubmed_search_budget": 4, "pubmed_results_per_query": 100,
                      "europe_pmc": False, "backward_citations": False, "dense": False,
                      "sort": "PubMed Best Match", "lexical_fallback": True}


def _read(path):
    return json.loads(path.read_bytes())


def _cases(data):
    expected = questions()
    rows = data["observations"]
    if (data.get("profile") != BASELINE_PROFILE or data["question_sha256"] !=
            {path.name: digest(path) for path in QUESTION_FILES}
            or [{key: row[key] for key in expected[0]} for row in rows] != expected):
        raise ValueError("The direct planner observations do not match the exposed development cohort.")
    for row in rows:
        answer = row["answer"]
        receipts = answer["pubmed_queries"]
        frozen = answer["unreranked_ids"]
        ranked = answer["ranked_ids"]
        source_lists = answer["source_lists"]
        if (not receipts or len(receipts) > DISCOVERY_SETTINGS["pubmed_search_budget"]
                or len(receipts) != len({receipt["query"] for receipt in receipts})
                or len(receipts) != answer["pubmed_search_calls"]
                or any(len(receipt["ids"]) > DISCOVERY_SETTINGS["pubmed_results_per_query"] for receipt in receipts)
                or any(source.get("ids") and source["provider"] != "PubMed" for source in source_lists)
                or literature_discovery.merge_ranked(receipts) != frozen
                or set(frozen) != set(ranked) or len(set(frozen)) != len(frozen) or len(frozen) != len(ranked)
                or set(answer["records"]) != set(frozen) or not all(PMID.fullmatch(pmid) for pmid in frozen)):
            raise ValueError(f"Frozen search invariants did not hold for {_identity(row)}.")
        for page in [*row["pages"], answer]:
            if any(paper["id"] not in answer["records"] for paper in page["first_page"]):
                raise ValueError("A delivered result is missing candidate provenance.")
    return rows


def _baseline(path):
    if path.with_suffix(".sha256").is_file():
        result = _load_sealed(path)
        if digest(path) != ARCHIVED_SOURCE_HASH:
            raise ValueError("The approved sealed direct run fingerprint has changed.")
        return result, ARCHIVED_SOURCE_HASH, "sealed_direct_receipt"
    archive = _read(path)
    direct = archive.get("observations", {}).get(BASELINE_PROFILE, {})
    if direct.get("observation_sha256") != ARCHIVED_SOURCE_HASH:
        raise ValueError("The proposed scored fallback does not identify the approved direct receipt.")
    # The workspace report retains candidate receipts but strips abstract text.
    data = direct["data"]
    return data, digest(path), "workspace_scored_archive"


def freeze(args):
    if args.out.exists():
        raise ValueError("Choose a new freeze artifact path.")
    data, archive_hash, source_kind = _baseline(args.direct)
    cases = _cases(data)
    implementations = {name: digest(ROOT / "evolab" / f"{name}.py")
                       for name in data["implementation_sha256"]}
    if implementations != data["implementation_sha256"]:
        raise ValueError("Current planner, search, or baseline ranking files differ from the discovery receipt.")
    record = {"started_at_utc": _utc(), "baseline": {
        "kind": source_kind, "source_artifact_sha256": archive_hash, "sealed_search_sha256": ARCHIVED_SOURCE_HASH,
        "profile": data["profile"], "configured_model": data["model"], "question_sha256": data["question_sha256"],
        "implementation_sha256": implementations, "search_finished_at_utc": data["finished_at_utc"],
        "settings": DISCOVERY_SETTINGS, "observed_models": sorted({step["usage"]["model"]
            for row in cases for step in row["model"].values() if step.get("usage", {}).get("model")})},
        "cases": cases}
    _seal(args.out, record)
    print(f"Froze {len(cases)} case forms with {len(_ids(cases))} distinct PubMed IDs", flush=True)


def _ids(cases):
    return sorted({pmid for case in cases for pmid in case["answer"]["ranked_ids"]}, key=int)


def _original_metadata(cases):
    by_case, archived = {}, {}
    for case in cases:
        observed = {}
        for page in [*case["pages"], case["answer"]]:
            observed.update({record["id"]: record for record in page["first_page"]})
        key = ":".join(_identity(case))
        by_case[key] = sorted(observed, key=int)
        for pmid, received in observed.items():
            if received.get("title"):
                archived[pmid] = received
    return by_case, archived


def _pack(ids, size):
    return [ids[start:start + size] for start in range(0, len(ids), size)]


def _fetch(ids, workspace, pacer):
    started = perf_counter()
    transport = {}

    def get(endpoint, **args):
        if endpoint != "efetch.fcgi":
            raise ValueError("Ranking enrichment allows PubMed EFetch only.")
        pacer.wait()
        raw = literature_four_query._get_once(endpoint, **args)
        transport["bytes"] = len(raw)
        return raw

    with ai_gateway.scope(workspace, user="fixture", literature_search=True):
        records, status, calls = literature_four_query._fetch(ids, get, pace=lambda _: None)
    return records, {"endpoint": "efetch.fcgi", "ids": ids, "status": status, "requests": calls,
                     "received_ids": sorted(records, key=int), "response_bytes": transport.get("bytes", 0),
                     "elapsed_seconds": round(perf_counter() - started, 4),
                     "recorded_at_utc": _utc()}


def hydrate(args):
    frozen = _load_sealed(args.freeze)
    if args.out.exists():
        raise ValueError("Choose a new metadata artifact path.")
    cases = frozen["cases"]
    ids = _ids(cases)
    original, archived = _original_metadata(cases)
    pacer = _Pacer(PUBMED_SPACING_SECONDS)
    records = {}
    observations = []
    started = perf_counter()
    started_at = _utc()
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for round_number in (1, 2):
            missing = [pmid for pmid in ids if pmid not in records]
            # The retry is for transport/partial responses, never an egress denial.
            if round_number == 2:
                denied = {pmid for item in observations if item["status"] == "denied" for pmid in item["ids"]}
                missing = [pmid for pmid in missing if pmid not in denied]
            futures = [pool.submit(_fetch, batch, args.workspace, pacer) for batch in _pack(missing, BATCH_SIZE)]
            for future in futures:
                metadata, observed = future.result()
                observed["round"] = round_number
                records.update(metadata)
                observations.append(observed)
                if len(observations) % 10 == 0 or observed["status"] != "ready":
                    print(f"Metadata batch {len(observations)} {observed['status']}, "
                          f"{len(records)}/{len(ids)} unique PubMed records", flush=True)
    absent = sorted(set(ids) - set(records), key=int)
    original_changes = {field: sum(pmid in records and value.get(field) != records[pmid].get(field)
                                  for pmid, value in archived.items() if field in value)
                        for field in ("title", "abstract", "journal", "date")}
    archived_fallback = [pmid for pmid in absent if pmid in archived]
    records.update({pmid: archived[pmid] for pmid in archived_fallback})
    unavailable = sorted(set(ids) - set(records), key=int)
    archive_abstracts = sum(bool(record.get("abstract")) for record in archived.values())
    summary = {"pool_ids": len(ids), "metadata_available": len(records),
               "abstracts_available": sum(bool(record.get("abstract")) for record in records.values()),
               "original_delivered_unique_metadata": len(archived), "original_delivered_unique_abstracts": archive_abstracts,
               "enriched_only_metadata": len(set(records) - set(archived)), "metadata_changes": original_changes,
               "requests": sum(item["requests"] for item in observations),
               "response_bytes": sum(item["response_bytes"] for item in observations),
               "batch_status": Counter(item["status"] for item in observations), "search_requests": 0,
               "elapsed_seconds": round(perf_counter() - started, 4)}
    result = {"started_at_utc": started_at, "freeze_sha256": digest(args.freeze), "summary": summary,
              "original_metadata_by_case": original, "records": records, "archived_fallback_ids": archived_fallback,
              "unavailable_ids": unavailable, "fetches": observations}
    _seal(args.out, result)
    print(json.dumps(summary, indent=2), flush=True)


def publish(args):
    frozen = _load_sealed(args.freeze)
    enriched = _load_sealed(args.metadata)
    if enriched["freeze_sha256"] != digest(args.freeze) or args.out.exists():
        raise ValueError("Provide a matching pair of sealed inputs and a new publication path.")
    records = {}
    for pmid, record in enriched["records"].items():
        records[pmid] = {key: record[key] for key in ("title", "date", "journal", "types") if key in record}
        records[pmid].update({"abstract_available": bool(record.get("abstract")),
                              "pubmed_record_digest": record.get("digest")})
    output = {"baseline": frozen["baseline"], "freeze_sha256": enriched["freeze_sha256"],
              "metadata_sha256": digest(args.metadata), "summary": enriched["summary"],
              "original_metadata_by_case": enriched["original_metadata_by_case"],
              "unavailable_ids": enriched["unavailable_ids"], "archived_fallback_ids": enriched["archived_fallback_ids"],
              "fetched_records": records, "fetches": enriched["fetches"],
              "preservation": "Candidate order, exact queries and source receipts are in the sealed direct planner run. "
                              "The metadata snapshot retains complete provider-parsed records in the isolated experiment."}
    write_json(args.out, output)
    print(f"Metadata provenance {args.out} {digest(args.out)}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    freeze_parser = commands.add_parser("freeze", help="Seal unchanged direct-run cases and discovery settings.")
    freeze_parser.add_argument("--direct", type=Path, required=True)
    freeze_parser.add_argument("--out", type=Path, required=True)
    freeze_parser.set_defaults(action=freeze)
    hydrate_parser = commands.add_parser("hydrate", help="Fetch metadata for only the frozen PubMed IDs.")
    hydrate_parser.add_argument("--freeze", type=Path, required=True)
    hydrate_parser.add_argument("--workspace", type=Path, required=True)
    hydrate_parser.add_argument("--out", type=Path, required=True)
    hydrate_parser.set_defaults(action=hydrate)
    publish_parser = commands.add_parser("publish", help="Publish provenance and metadata availability.")
    publish_parser.add_argument("--freeze", type=Path, required=True)
    publish_parser.add_argument("--metadata", type=Path, required=True)
    publish_parser.add_argument("--out", type=Path, required=True)
    publish_parser.set_defaults(action=publish)
    args = parser.parse_args()
    args.action(args)


if __name__ == "__main__":
    main()
