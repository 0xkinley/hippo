"""Run the isolated Europe PMC and adaptive search benchmark on public fixtures."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from statistics import mean
import sys
from threading import Lock
from time import perf_counter, sleep
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab import ai_gateway, egress, literature_discovery, literature_search_plan
from evolab.storage import write_json
from scripts.eval_literature_retrieval import load_cases, metrics, summarize


RANKED_LIMIT = 100
EUROPE_LIMIT = 20
EUROPE_QUERIES = 2
ADAPTIVE_LIMIT = 20
ADAPTIVE_QUERIES = 2
WEAK_CATEGORIES = {"public_health", "retrospective clinical", "surgery"}
_EUROPE_HOST = "www.ebi.ac.uk"
_EUROPE_PATH = "/europepmc/webservices/rest/search"
_FIXED_PARAMETERS = {"format": "json", "resultType": "lite", "pageSize": "10"}
_CURSOR = re.compile(r"\*|[A-Za-z0-9+/=_-]{1,2048}")
_MAX_RECEIPT_BYTES = 2 * 1024 * 1024
_LONG_PHRASE = re.compile(r'"([^"]+)"')
_CONNECTORS = {"a", "an", "and", "for", "from", "in", "of", "on", "the", "to", "using", "with"}
_EUROPE_START_LOCK = Lock()
_europe_last_start = 0.0


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise egress.EgressBlocked("The public benchmark transport rejected a redirect.")


def _pace_europe():
    global _europe_last_start
    with _EUROPE_START_LOCK:
        sleep(max(0.0, .4 - (perf_counter() - _europe_last_start)))
        _europe_last_start = perf_counter()


def europe_reader(expected_query):
    """Permit only one public fixture query and bounded cursor pages at EBI."""
    opener = build_opener(ProxyHandler({}), _NoRedirects())

    def read(url):
        parts = urlsplit(url)
        if (parts.scheme, parts.netloc, parts.path, parts.fragment) != ("https", _EUROPE_HOST, _EUROPE_PATH, ""):
            raise egress.EgressBlocked("The public benchmark transport rejected a destination.")
        pairs = parse_qsl(parts.query, strict_parsing=True, keep_blank_values=True, max_num_fields=6)
        params = dict(pairs)
        optional = {"synonym"} if "synonym" in params else set()
        if (len(pairs) != len(params) or set(params) != {*_FIXED_PARAMETERS, "query", "cursorMark", *optional}
                or any(params[k] != value for k, value in _FIXED_PARAMETERS.items())
                or params.get("synonym", "true") != "true"
                or params["query"] != expected_query
                or not _CURSOR.fullmatch(params["cursorMark"])):
            raise egress.EgressBlocked("The public benchmark transport rejected search parameters.")
        ai_gateway.check_search_term(expected_query)
        for attempt in range(2):
            _pace_europe()
            request = Request(url, headers={"User-Agent": "EvoLab literature review"}, method="GET")
            try:
                with opener.open(request, timeout=8) as response:
                    raw = response.read(_MAX_RECEIPT_BYTES + 1)
                break
            except HTTPError as error:
                if attempt or error.code not in {429, 500, 502, 503, 504}:
                    raise
                sleep(1)
        if len(raw) > _MAX_RECEIPT_BYTES:
            raise ValueError("Europe PMC exceeded the benchmark response size limit.")
        return raw

    return read


def forms(cases):
    for case in cases:
        yield case, "original", case["fields"], case["question"]
        for alt in case.get("paraphrases", ()):
            if isinstance(alt, dict) and "fields" in alt:
                yield case, alt["id"], alt["fields"], alt["question"]


def europe_plan(fields, question, exact):
    ordered = literature_search_plan.plan(fields, question, exact_query=exact)
    by_name = {variant["name"]: variant for variant in ordered}
    queries = {}
    for name in ("core", "outcome", "comparison", "focused", "text"):
        variant = by_name.get(name, {})
        query = variant.get("europe_pmc_query")
        if query:
            query = _LONG_PHRASE.sub(_europe_phrase, query)
            queries.setdefault(query, {"name": name, "query": query})
    return list(queries.values())[:EUROPE_QUERIES]


def _europe_phrase(match):
    words = match[1].split()
    content = [word for word in words if word.casefold() not in _CONNECTORS]
    if len(words) <= 2 or len(content) < 2:
        return match[0]
    token_match = " AND ".join(f'"{word}"' for word in content)
    return f"({match[0]} OR ({token_match}))"


def score(case, ids, *, seconds=0.0, api_calls=0, status=None):
    ranked = ids[:RANKED_LIMIT]
    return {"usable_ids": ranked, "pool_size": len(ids), "seconds": round(seconds, 4), "api_calls": api_calls,
            "status": status or ("complete" if ids else "zero"), "metrics": metrics(case, ranked),
            "pool_recall": metrics(case, ids)["recall"],
            "non_pmid_top_10": sum(not pmid.isdecimal() for pmid in ranked[:10])}


def checkpoint(root, case_id, form, stage, name=""):
    digest = hashlib.sha256(json.dumps([case_id, form, stage, name], ensure_ascii=False).encode()).hexdigest()
    return root / f"{digest}.json"


def _no_results_reason(receipts):
    if not receipts:
        return "skipped"
    state = Counter(receipt["status"] for receipt in receipts)
    if state["failed"] == len(receipts):
        return "failed"
    if state["failed"] or state["partial"]:
        return "undetermined"
    return "zero"


def run_europe(case, form, fields, question, pubmed_row, checkpoint_root, previous=None):
    from evolab import literature_europe_pmc, literature_federation

    queries = europe_plan(fields, question, case.get("exact_query"))
    prior = {receipt["name"]: receipt for receipt in previous["europe_queries"]} if previous else {}
    if previous and [(step["name"], step["query"]) for step in queries] != [
        (receipt["name"], receipt["query"]) for receipt in previous["europe_queries"]
    ]:
        raise ValueError("The retry must use the same Europe PMC queries.")
    received = []
    attempted = False
    start = perf_counter()
    with ai_gateway.scope(checkpoint_root):
        for step in queries:
            earlier = prior.get(step["name"])
            if earlier and not earlier["retryable"]:
                received.append(earlier)
                continue
            attempted = True
            receipt = literature_europe_pmc.search(
                step["query"], limit=EUROPE_LIMIT, synonyms=True, read=europe_reader(step["query"]),
                checkpoint=checkpoint(checkpoint_root, case["id"], form, "europe", step["name"]),
            )
            receipt["name"] = step["name"]
            if earlier:
                if receipt["pages"][:len(earlier["pages"])] != earlier["pages"]:
                    raise ValueError("The retry requires the original Europe PMC checkpoint directory.")
                receipt["retry"] = {"previous_error": earlier["error"], "previous_calls": earlier["api_calls"],
                                    "additional_calls": receipt["api_calls"]}
                receipt["api_calls"] += earlier["api_calls"]
            received.append(receipt)
    extra_seconds = perf_counter() - start if attempted else 0
    elapsed = (previous["europe"]["seconds"] if previous else 0) + extra_seconds
    calls = sum(receipt["api_calls"] for receipt in received)
    fusion = literature_federation.fuse(pubmed_row["candidate_queries"], received)
    old = pubmed_row["candidate"]
    if fusion["pubmed_ids"][:RANKED_LIMIT] != old["usable_ids"]:
        raise ValueError("The paired Phase 1 PubMed ranking changed.")
    europe = score(case, fusion["europe_ids"], seconds=elapsed, api_calls=calls,
                   status=None if fusion["europe_ids"] else _no_results_reason(received))
    merged = score(case, fusion["ids"], seconds=old["seconds"] + elapsed, api_calls=old["api_calls"] + calls,
                   status=None if fusion["ids"] else _no_results_reason([*pubmed_row["candidate_queries"], *received]))
    row = {"id": case["id"], "domain": case["domain"], "split": case["split"], "form": form,
           "pubmed": old, "europe": europe, "federated": merged, "europe_queries": received}
    if previous:
        row["europe_retry_seconds"] = round(extra_seconds, 4)
        row["europe_retry_calls"] = calls - previous["europe"]["api_calls"]
    return row


def run_adaptive(case, form, fields, question, pubmed_row, static, checkpoint_root):
    from evolab import literature_adaptive, literature_federation

    pubmed = pubmed_row["candidate_queries"]
    europe = static["europe_queries"]
    decision = literature_adaptive.adapt(
        fields, question, receipts=[*pubmed, *europe], exact_query=case.get("exact_query"), limit=ADAPTIVE_QUERIES,
    )
    variants = [variant for variant in decision["variants"] if variant.get("query")]
    if len(variants) > ADAPTIVE_QUERIES:
        raise ValueError("The adaptive search exceeded its request budget.")
    start = perf_counter()
    with ai_gateway.scope(checkpoint_root):
        outcome = literature_discovery.discover(
            variants, checkpoint=checkpoint(checkpoint_root, case["id"], form, "adaptive"), limit=ADAPTIVE_LIMIT,
        )
    elapsed = perf_counter() - start
    fusion = literature_federation.fuse(pubmed, europe, supplemental_pubmed=outcome["variants"])
    old = static["federated"]
    if not variants and fusion["ids"][:RANKED_LIMIT] != old["usable_ids"]:
        raise ValueError("A skipped adaptation changed the result ranks.")
    status = ("undetermined" if not fusion["ids"] and (outcome["retryable"] or old["status"] in {"failed", "undetermined"})
              else None if variants else old["status"])
    result = score(case, fusion["ids"], seconds=old["seconds"] + elapsed,
                   api_calls=old["api_calls"] + outcome["api_calls"], status=status)
    return {**static, "adaptive": result, "adaptive_decision": decision, "adaptive_queries": outcome["variants"],
            "adaptive_seconds": round(elapsed, 4), "adaptive_api_calls": outcome["api_calls"]}


def run_pubmed_adaptive(case, form, fields, question, pubmed_row, paired, checkpoint_root):
    from evolab import literature_adaptive, literature_federation

    prior = pubmed_row["candidate_queries"]
    decision = literature_adaptive.adapt(
        fields, question, receipts=prior, exact_query=case.get("exact_query"), limit=ADAPTIVE_QUERIES,
    )
    reusable = {receipt["query"]: receipt for receipt in paired["adaptive_queries"]
                if receipt["status"] == "complete"}
    missing = [variant for variant in decision["variants"] if variant["query"] not in reusable]
    start = perf_counter()
    with ai_gateway.scope(checkpoint_root):
        fetched = literature_discovery.discover(
            missing, checkpoint=checkpoint(checkpoint_root, case["id"], form, "pubmed_adaptive"), limit=ADAPTIVE_LIMIT,
        )
    elapsed = perf_counter() - start
    new = {receipt["query"]: receipt for receipt in fetched["variants"]}
    replies = reusable | new
    receipts = [{**replies[variant["query"]], **variant, "reused": variant["query"] in reusable}
                for variant in decision["variants"]]
    ranked = literature_federation.fuse(prior, [], supplemental_pubmed=receipts)["ids"]
    result = score(case, ranked, seconds=elapsed, api_calls=fetched["api_calls"],
                   status=None if ranked else _no_results_reason([*prior, *receipts]))
    return {**paired, "pubmed_adaptive": result, "pubmed_adaptive_decision": decision,
            "pubmed_adaptive_queries": receipts}


def report(rows, arms):
    selected = [r for r in rows if r["form"] == "original" and r["domain"] != "synthetic-control"]
    if not selected:
        return {}

    def grouped(examples):
        if not examples:
            return {}
        summaries = {}
        for arm in arms:
            comparable = [{"id": r["id"], "domain": r["domain"], "form": r["form"], **r[arm]} for r in examples]
            s = summarize(comparable)
            s["status_counts"] = Counter(r[arm]["status"] for r in examples)
            s["with_known_top_10"] = sum(bool(r[arm]["metrics"]["recall_at"].get("10")) for r in examples)
            s["with_known_top_100"] = sum(bool(r[arm]["metrics"]["recall_at"].get("100")) for r in examples)
            coverage = [p for r in examples if (p := r[arm]["pool_recall"]) is not None]
            s["mean_pool_recall"] = mean(coverage) if coverage else None
            summaries[arm] = s
        return summaries

    empty = [r for r in selected if r["pubmed"]["status"] == "zero" and r["pubmed"]["metrics"]["direct_references"]]
    return {"all": grouped(selected), "weak_categories": grouped([r for r in selected if r["domain"] in WEAK_CATEGORIES]),
            "validation": grouped([r for r in selected if r["split"] == "validation"]),
            "phase1_empty_questions": len(empty),
            "empty_recovered_at_100": {arm: sum(bool(r[arm]["metrics"]["recall_at"].get("100")) for r in empty)
                                      for arm in arms},
            "paraphrases": [{"id": r["id"], **{a: r[a]["metrics"]["recall_at"] for a in arms}}
                            for r in rows if r["form"] != "original"]}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("benchmarks", type=Path, nargs="+")
    cli.add_argument("--phase1", type=Path, required=True)
    stages = cli.add_mutually_exclusive_group()
    stages.add_argument("--federation", type=Path, help="Use saved Phase 2 federation receipts and run adaptation.")
    stages.add_argument("--retry-from", type=Path, help="Retry only failed pages from a completed federation run.")
    stages.add_argument("--control-from", type=Path, help="Test PubMed-only adaptation, reusing identical receipts.")
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--checkpoints", type=Path, required=True)
    cli.add_argument("--workers", choices=(1, 2, 3, 4), type=int, default=1)
    args = cli.parse_args()
    data = json.loads(args.phase1.read_text())
    benchmark_digests = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in args.benchmarks}
    if data["benchmarks"] != benchmark_digests:
        cli.error("The benchmark fixtures differ from the archived Phase 1 run.")
    pairs = {(row["id"], row["form"]): row for row in data["queries"]}
    parent_path = args.federation or args.retry_from or args.control_from
    parent = json.loads(parent_path.read_text()) if parent_path else None
    cases = list(forms(load_cases(args.benchmarks)))
    expected = {(case["id"], form) for case, form, _, _ in cases}
    if pairs.keys() != expected or (parent and (
            parent["benchmarks"] != benchmark_digests or parent.get("finished_at_utc") is None
            or parent["phase1_sha256"] != hashlib.sha256(args.phase1.read_bytes()).hexdigest())):
        cli.error("A complete matching comparison run is required.")
    static = {(r["id"], r["form"]): r for r in parent["queries"]} if parent else {}
    if parent and static.keys() != expected:
        cli.error("The saved federation run does not cover the whole benchmark.")
    args.checkpoints.mkdir(parents=True, exist_ok=True)
    sources = [Path(__file__).resolve(), ROOT / "evolab" / "literature_federation.py",
               ROOT / "evolab" / ("literature_adaptive.py" if args.federation or args.control_from
                                   else "literature_europe_pmc.py")]
    outputs = {"started_at_utc": datetime.now(timezone.utc).isoformat(), "benchmarks": benchmark_digests,
               "phase1_sha256": hashlib.sha256(args.phase1.read_bytes()).hexdigest(), "queries": [],
               "implementation": {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in sources},
               "budget": {"europe_records_per_query": EUROPE_LIMIT, "europe_queries": EUROPE_QUERIES,
                          "adaptive_records_per_query": ADAPTIVE_LIMIT, "adaptive_queries": ADAPTIVE_QUERIES,
                          "presented_candidates": RANKED_LIMIT}}
    if parent_path:
        outputs["source_run_sha256"] = hashlib.sha256(parent_path.read_bytes()).hexdigest()
    if args.control_from:
        outputs["pubmed_adaptive_timing"] = "Additional work only. Identical requests are replayed."
    def search(item):
        case, form, fields, question = item
        key = (case["id"], form)
        if args.control_from:
            return run_pubmed_adaptive(case, form, fields, question, pairs[key], static[key], args.checkpoints)
        if args.federation:
            return run_adaptive(case, form, fields, question, pairs[key], static[key], args.checkpoints)
        return run_europe(case, form, fields, question, pairs[key], args.checkpoints, previous=static.get(key))

    arm = "pubmed_adaptive" if args.control_from else "adaptive" if args.federation else "federated"
    completed = {}

    def record(row):
        completed[row["id"], row["form"]] = row
        outputs["queries"] = [completed[(case["id"], form)] for case, form, _, _ in cases
                              if (case["id"], form) in completed]
        write_json(args.out, outputs)
        print(f"{row['id']} / {row['form']}: {row[arm]['pool_size']} candidates", flush=True)

    if args.federation or args.control_from or args.workers == 1:
        for item in cases:
            record(search(item))
    else:
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            for future in as_completed(pool.submit(search, item) for item in cases):
                record(future.result())
    arms = ["pubmed", "europe", "federated"]
    if args.federation or args.control_from:
        arms.append("adaptive")
    if args.control_from:
        arms.append("pubmed_adaptive")
    outputs["summary"] = report(outputs["queries"], arms)
    outputs["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
    write_json(args.out, outputs)


if __name__ == "__main__":
    main()
