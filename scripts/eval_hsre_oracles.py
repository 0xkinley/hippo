"""Measure HSRE diagnostic oracles on exposed questions without loading references during retrieval."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from statistics import mean, median
import sys
import tempfile
from time import perf_counter, process_time, sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab import ai_gateway, data_policy, egress, literature_discovery
from evolab.literature_four_query import _fetch, _get_once
from evolab.storage import write_json
from scripts.eval_literature_qualification import digest, times
from scripts.eval_literature_retrieval import metrics


BUDGETS = (2, 4, 6, 8, 12)
ROLES = ("population", "exposure", "comparison", "outcome", "species")
_ID_LOOKUP = re.compile(r"\b\d{6,12}\b|\bPMID\b|\[\s*(?:uid|pmid)\s*\]", re.I)
_SAFE_TERM = re.compile(r"[\w\s./'’+%−‐–-]+")
_PMID = re.compile(r"[1-9]\d{0,11}", re.ASCII)
_CITATION_LIMIT = 25


def _checked(query):
    if not isinstance(query, str) or not query.strip() or len(query) > 850 or _ID_LOOKUP.search(query):
        raise ValueError("Diagnostic strategies must be compact and cannot contain identifier lookups.")
    return query.strip()


def _group(terms, field="", *, limit=3):
    if (not isinstance(terms, list) or any(not isinstance(term, str) or not _SAFE_TERM.fullmatch(term)
                                          or term.strip() in {"", "AND", "OR", "NOT"} for term in terms)):
        raise ValueError("A scientific concept needs plain, non-Boolean search terms.")
    items = list(dict.fromkeys(term.strip() for term in terms))[:limit]
    if not items:
        return ""
    if field:
        items = [f'"{term}"[{field}]' for term in items]
    return "(" + " OR ".join(items) + ")"


def _routes(concepts, *, links=(), field="", limit=3):
    groups = {role: _group(concepts.get(role, []), field, limit=limit) for role in ROLES}
    p, e, c, o, s = (groups[role] for role in ROLES)
    linked = [(groups[left], groups[right]) for left, _, right in links]
    pairs = [*linked, (p, e), (p, c or o), (e, o), (p, o), (e, c), (p, c), (e,)]
    items = []
    for parts in pairs:
        if all(parts):
            items.append(" AND ".join((*parts, s) if s else parts))
    return list(dict.fromkeys(items))


def _plan(row):
    concepts = row["concepts"]
    if not set(concepts) <= set(ROLES):
        raise ValueError("Unknown diagnostic search concept role.")
    links = row.get("links", [])
    if any(len(link) != 3 or link[0] not in ROLES or link[2] not in ROLES or link[0] == link[2] for link in links):
        raise ValueError("Search-concept links must join different known scientific roles.")
    c = [_checked(query) for query in _routes(concepts, links=links)[:4]]
    d = list(dict.fromkeys(_checked(query) for query in row["strategies"]))[:4]
    extensions = (*_routes(concepts, field="tiab"), *_routes(concepts, limit=1))
    frontier = list(dict.fromkeys((*d, *c, *map(_checked, extensions))))[:max(BUDGETS)]
    if not c or not d:
        raise ValueError("Each diagnostic topic requires concept-compiled and reviewed lexical strategies.")
    return c, d, frontier


def _adaptive_limit(receipts):
    """Retrospective stopping policy uses only provider states and candidate overlap."""
    for depth in BUDGETS[:-1]:
        if len(receipts) <= depth:
            break
        before = set(literature_discovery.interleave_ranked(receipts[:depth - 2])) if depth > 2 else set()
        prefix = receipts[:depth]
        current = set(literature_discovery.interleave_ranked(prefix))
        if len(current) >= 30 and depth >= 4 and len(current - before) <= max(5, .12 * len(current)):
            return depth
    return len(receipts)


class _RejectRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _citation_probe(seeds):
    """Read bounded public edges for identifiers selected from current lexical results."""
    opener = build_opener(ProxyHandler({}), _RejectRedirect())
    query = urlencode({"format": "json", "page": 1, "pageSize": _CITATION_LIMIT})
    routes = []
    for seed in seeds:
        if not isinstance(seed, str) or not _PMID.fullmatch(seed):
            raise ValueError("Citation seeds must be valid public PubMed IDs.")
        for direction, tag in (("references", "reference"), ("citations", "citation")):
            sleep(.36)
            start = perf_counter()
            receipt = {"seed": seed, "direction": direction, "provider": "Europe PMC", "ids": [], "edges": [],
                       "status": "failed", "total": None, "response_bytes": 0}
            url = f"https://www.ebi.ac.uk/europepmc/webservices/rest/MED/{seed}/{direction}?{query}"
            try:
                with opener.open(url, timeout=7) as response:
                    raw = response.read(512 * 1024 + 1)
                receipt["response_bytes"] = len(raw)
                if len(raw) > 512 * 1024:
                    raise ValueError("Oversize citation metadata.")
                payload = json.loads(raw)
                hits = int(payload["hitCount"])
                entries = (payload.get(f"{tag}List") or {}).get(tag, [])
                if hits < 0 or not isinstance(entries, list) or len(entries) > _CITATION_LIMIT:
                    raise ValueError("Invalid citation response.")
                edges = [{"rank": rank, "source": paper.get("source"), "id": str(paper.get("id") or ""),
                          "title": paper.get("title") or ""} for rank, paper in enumerate(entries, 1)]
                receipt.update(status="complete", total=hits, edges=edges,
                               ids=list(dict.fromkeys(paper["id"] for paper in edges
                                                      if paper["source"] == "MED" and _PMID.fullmatch(paper["id"]))))
            except HTTPError as error:
                receipt["http_status"] = error.code
            except (URLError, OSError, ValueError, KeyError, TypeError, AttributeError):
                pass
            receipt["seconds"] = round(perf_counter() - start + .36, 4)
            routes.append(receipt)
    return routes


def collect(args):
    prompts = json.loads(args.questions.read_bytes())
    annotations = json.loads(args.plans.read_bytes())
    plans = {row["id"]: _plan(row) for row in annotations}
    if {row["id"] for row in prompts} != plans.keys() or len(plans) != len(annotations):
        raise ValueError("Diagnostic topics and independently authored search plans must match exactly.")
    data = {"question_sha256": digest(args.questions), "plan_sha256": digest(args.plans),
            "started_at_utc": datetime.now(timezone.utc).isoformat(), "observations": []}
    if args.out.exists():
        raise ValueError("Write this diagnostic run to a new file.")
    with tempfile.TemporaryDirectory(prefix="hippo-hsre-diagnostics-") as restriction:
        for topic in prompts:
            tid = topic["id"]
            c, d, frontier = plans[tid]
            entries = []
            responses = {"bytes": 0}

            def get(endpoint, **params):
                raw = _get_once(endpoint, **params)
                responses["bytes"] += len(raw)
                return raw

            start = perf_counter()
            progressive = {}
            with ai_gateway.scope(restriction):
                for index, query in enumerate(frontier + [q for q in c if q not in frontier], 1):
                    sent_before, wall, cpu = responses["bytes"], perf_counter(), process_time()
                    route = {"name": f"route_{index}", "query": query}
                    try:
                        receipt = literature_discovery.discover([route], get=get, limit=100, sleeper=sleep)["variants"][0]
                    except (egress.EgressBlocked, data_policy.PolicyViolation):
                        receipt = {**route, "status": "denied", "ids": [], "total": None, "returned": 0,
                                   "translation": "", "warnings": {}, "capped": None, "provider": "PubMed"}
                    receipt.update(seconds=round(perf_counter() - wall, 4), cpu_seconds=round(process_time() - cpu, 5),
                                   response_bytes=responses["bytes"] - sent_before)
                    entries.append(receipt)
                    if index == 2:
                        ids = literature_discovery.interleave_ranked(entries)[:10]
                        prior_bytes = responses["bytes"]
                        records, status, calls = _fetch(ids, get, sleep)
                        progressive = {"first_page_seconds": round(perf_counter() - start, 4), "ids": ids,
                                       "hydrated_ids": [pmid for pmid in ids if pmid in records],
                                       "metadata_status": status, "metadata_calls": calls,
                                       "metadata_bytes": responses["bytes"] - prior_bytes,
                                       "page": [{"pmid": pmid, "title": records[pmid]["title"]} for pmid in ids if pmid in records]}
            observation = {"id": tid, "domain": topic["domain"], "concept_queries": c, "reviewed_queries": d,
                           "frontier_queries": frontier, "receipts": entries, "progressive": progressive,
                           "wall_seconds": round(perf_counter() - start, 4)}
            data["observations"].append(observation)
            if args.with_citations:
                observation["citation_receipts"] = _citation_probe(progressive.get("ids", [])[:2])
            write_json(args.out, data)
            print(tid, len(frontier), f"{perf_counter() - start:.2f}s", flush=True)
    if data["question_sha256"] != digest(args.questions) or data["plan_sha256"] != digest(args.plans):
        raise ValueError("Diagnostic input changed during collection.")
    data["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
    write_json(args.out, data)
    print("Sealed observations", digest(args.out), flush=True)


def _score_pool(label, receipts):
    pool = literature_discovery.interleave_ranked(receipts)
    consensus = literature_discovery.merge_ranked(receipts)
    section = metrics(label, pool)
    return {
        "queries": len(receipts), "union_size": len(pool), "sum_returned": sum(len(row["ids"]) for row in receipts),
        "query_failures": sum(row["status"] != "complete" for row in receipts),
        "search_seconds": sum(row["seconds"] for row in receipts), "cpu_seconds": sum(row["cpu_seconds"] for row in receipts),
        "response_bytes": sum(row["response_bytes"] for row in receipts), "direct_pmids": [pmid for pmid, rank in
            section["reference_ranks"].items() if rank is not None], "metrics": section,
        "rrf_metrics": metrics(label, consensus),
    }


def _summary(rows):
    return {"topics": len(rows), "hit_at_10": sum(bool(r["metrics"]["recall_at"]["10"]) for r in rows),
            "rrf_hit_at_10": sum(bool(r["rrf_metrics"]["recall_at"]["10"]) for r in rows),
            "hit_at_100": sum(bool(r["metrics"]["recall_at"]["100"]) for r in rows),
            "hit_in_pool": sum(bool(r["direct_pmids"]) for r in rows),
            "known_direct_papers": len({pmid for r in rows for pmid in r["direct_pmids"]}),
            "macro_recall_at_100": mean(r["metrics"]["recall_at"]["100"] for r in rows),
            "macro_pool_recall": mean(r["metrics"]["recall"] for r in rows),
            "query_count": sum(r["queries"] for r in rows), "failures": sum(r["query_failures"] for r in rows),
            "median_union_size": median(r["union_size"] for r in rows),
            "duplicate_id_rate": 1 - sum(r["union_size"] for r in rows) / max(1, sum(r["sum_returned"] for r in rows)),
            "search_latency": times(r["search_seconds"] for r in rows),
            "median_cpu_seconds": median(r["cpu_seconds"] for r in rows),
            "median_search_response_bytes": median(r["response_bytes"] for r in rows)}


def score(args):
    if digest(args.observations) != args.seal:
        raise ValueError("Observation seal does not match.")
    result = json.loads(args.observations.read_bytes())
    if "finished_at_utc" not in result:
        raise ValueError("Seal the live observations before grading.")
    historical = json.loads(args.historical.read_bytes())
    labels = historical["judgments"]
    earlier = {row["id"]: row["arms"] for row in historical["observations"] if row["form"] == "original"}
    for row in result["observations"]:
        by_query = {receipt["query"]: receipt for receipt in row["receipts"]}
        label = labels[row["id"]]
        frontier = [by_query[query] for query in row["frontier_queries"]]
        selections = {str(budget): frontier[:budget] for budget in BUDGETS}
        selections["adaptive"] = frontier[:_adaptive_limit(frontier)]
        selections["C_concepts"] = [by_query[q] for q in row["concept_queries"]]
        selections["D_reviewed_strategies"] = [by_query[q] for q in row["reviewed_queries"]]
        row["scores"] = {name: _score_pool(label, receipts) for name, receipts in selections.items()}
        if "citation_receipts" in row:
            lexical = literature_discovery.interleave_ranked(selections["4"])
            linked = literature_discovery.interleave_ranked(row["citation_receipts"])
            extras = [pmid for pmid in linked if pmid not in set(lexical)]
            relevant = metrics(label, extras)
            row["citation_increment"] = {"lexical_pool_size": len(lexical), "linked_pool_size": len(linked),
                                         "new_candidate_count": len(extras), "known_direct_added":
                                         [pmid for pmid, rank in relevant["reference_ranks"].items() if rank is not None]}
        row["historical_AB"] = {name: {key: earlier[row["id"]][arm][key]
                                     for key in ("metrics", "pool_recall", "search_calls", "end_to_end_seconds")}
                                for name, arm in {"A_raw": "four_query_question_only",
                                                  "B_structured": "four_query_structured"}.items()}
    rows = result["observations"]
    result["analysis"] = {
        "frontier": {name: _summary([row["scores"][name] for row in rows]) for name in rows[0]["scores"]},
        "surgery": {name: _summary([row["scores"][name] for row in rows if row["domain"] == "surgery"])
                    for name in rows[0]["scores"]},
        "progressive_first_screen": times(row["progressive"].get("first_page_seconds") for row in rows),
        "progressive_hydrated_first_screen": times(row["progressive"].get("first_page_seconds") for row in rows
                                                    if row["progressive"].get("metadata_status") == "ready"),
        "progressive_known_reference_hits": sum(bool(metrics(labels[row["id"]], row["progressive"].get("ids", []))
                                                       ["recall_at"]["10"]) for row in rows),
        "total_wall_including_hydration": times(row["wall_seconds"] for row in rows),
        "historical_AB": {name: {"first_page_hits": sum(bool(row["historical_AB"][name]["metrics"]["recall_at"]["10"]) for row in rows),
                                 "pool_hits": sum(bool(row["historical_AB"][name]["pool_recall"]) for row in rows)}
                           for name in rows[0]["historical_AB"]},
        "historical_sha256": digest(args.historical),
        "sealed_observations_sha256": args.seal,
    }
    if "citation_increment" in rows[0]:
        citation_receipts = [receipt for row in rows for receipt in row["citation_receipts"]]
        increments = [row["citation_increment"] for row in rows]
        result["analysis"]["citation"] = {
            "attempts": len(citation_receipts), "completed": sum(r["status"] == "complete" for r in citation_receipts),
            "new_candidate_occurrences": sum(r["new_candidate_count"] for r in increments),
            "known_new_direct_papers": len({pmid for row in increments for pmid in row["known_direct_added"]}),
            "topics_with_new_direct_papers": sum(bool(r["known_direct_added"]) for r in increments),
            "latency": times(sum(r["seconds"] for r in row["citation_receipts"]) for row in rows),
        }
    write_json(args.out, result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    stage = parser.add_subparsers(required=True)
    run = stage.add_parser("run")
    run.add_argument("--questions", required=True, type=Path)
    run.add_argument("--plans", required=True, type=Path)
    run.add_argument("--out", required=True, type=Path)
    run.add_argument("--with-citations", action="store_true")
    run.set_defaults(action=collect)
    grade = stage.add_parser("score")
    grade.add_argument("--observations", required=True, type=Path)
    grade.add_argument("--historical", required=True, type=Path)
    grade.add_argument("--seal", required=True)
    grade.add_argument("--out", required=True, type=Path)
    grade.set_defaults(action=score)
    args = parser.parse_args()
    args.action(args)


if __name__ == "__main__":
    main()
