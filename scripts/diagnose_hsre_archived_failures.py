"""Localize failures from exposed HSRE query receipts without making network calls."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from evolab.literature_discovery import merge_ranked
from evolab.literature_federation import fuse


LITERATURE = ROOT / "evals/literature"
RUNS = ("baseline", "best-match", "phase1", "phase2", "qualification", "four-query")
HOLDOUTS = {"qualification": "qualification", "four-query": "four-query-holdout"}
PUBLIC_FIXTURES = ("clinical", "experimental", "population", "trec-precision-medicine-2019", "negative-controls")


def load(path):
    return json.loads(path.read_bytes())


def digest_text(value):
    return sha256(value.encode()).hexdigest()


def archive(name):
    return LITERATURE / "results" / f"{name}-2026-11-29.json"


def identity(row):
    return row["id"], row["form"]


def positions(ids):
    return {pmid: index for index, pmid in enumerate(ids, 1)}


def direct_ids(case):
    grades = case.get("judgments", {}) | {ref["pmid"]: ref["relevance"] for ref in case["references"]}
    return sorted(pmid for pmid, grade in grades.items() if grade == 3)


def fixture_rows(cases, labels):
    rows = {}
    for case in cases:
        for form in ({"id": "original", "question": case["question"], "fields": case["fields"]},
                     *case.get("paraphrases", ())):
            rows[case["id"], form["id"]] = {
                "question": form["question"], "reference_fields": form["fields"],
                "direct_reference_pmids": direct_ids(labels[case["id"]]),
                "exact_query_control": bool(case.get("exact_query")),
            }
    return rows


def replay_pool(pool, published):
    if len(pool) != published["pool_size"] or pool[:100] != published["usable_ids"]:
        raise ValueError("Replayed pool drifted from archived ranks or size.")
    return pool


def normalize(name, observed, phase1):
    """Yield an arm's published ranking and provider evidence, reconstructing only verifiable pools."""
    if name in HOLDOUTS:
        for arm, answer in observed["arms"].items():
            source = f"arms.{arm}.queries"
            yield arm, answer, answer["ranked_ids"], answer["pool_ids"], [(q, source) for q in answer["queries"]]
        return
    if name in {"baseline", "best-match"}:
        receipt = {
            "name": "confirmed", "provider": "PubMed", "query": observed["query"], "sort": observed["sort"],
            "total": observed.get("database_count"), "ids": observed["returned_ids"], "status": observed["status"],
            "translation": observed.get("translation"), "warnings": observed.get("warnings"),
        }
        yield "existing_know", observed, observed["usable_ids"], observed["usable_ids"], [(receipt, "queries")]
        return
    if name == "phase1":
        for arm in ("baseline", "candidate"):
            data = observed[arm]
            key = f"{arm}_queries"
            queries = observed[key]
            pool = replay_pool(merge_ranked(queries), data)
            yield arm, data, data["usable_ids"], pool, [(query, key) for query in queries]
        return

    pubmed = phase1[identity(observed)]["candidate_queries"]
    europe = observed["europe_queries"]
    for arm, pp, ep, supplement in (
        ("pubmed", pubmed, [], []), ("europe", [], europe, []), ("federated", pubmed, europe, []),
        ("adaptive", pubmed, europe, observed["adaptive_queries"]),
        ("pubmed_adaptive", pubmed, [], observed["pubmed_adaptive_queries"]),
    ):
        answer = observed[arm]
        pool = replay_pool(fuse(pp, ep, supplemental_pubmed=supplement)["ids"], answer)
        sources = [(q, "phase1:candidate_queries") for q in pp] + [(q, "europe_queries") for q in ep]
        sources.extend((q, f"{arm}_queries") for q in supplement)
        yield arm, answer, answer["usable_ids"], pool, sources


def receipt_summary(query, source, source_index, direct):
    ids = query["ids"]
    ranks = positions(ids)
    total = query.get("total")
    # Europe PMC can normalize duplicate results inside a page. Count provider
    # positions for censoring, then report the unique IDs available for scoring.
    returned = query.get("provider_returned", len(ids))
    translation = query.get("translation") or ""
    return {
        "source": source, "source_index": source_index, "provider": query["provider"], "route": query["name"],
        "family": query.get("family"), "concept_roles": query.get("concepts"), "query": query["query"],
        "sort": query.get("sort") or ("relevance" if query["provider"] == "PubMed" else "provider default"),
        "status": query["status"], "reported_matches": total, "provider_returned": returned, "usable_ids": len(ids),
        "depth_censored": bool(query.get("capped") or (total is not None and total > returned)),
        "page_receipts": len(query["pages"]) if "pages" in query else None,
        "translation_sha256": digest_text(translation) if translation else None,
        "warnings": query.get("warnings") or {},
        "known_direct_ranks": {pmid: ranks[pmid] for pmid in direct if pmid in ranks},
    }


def receipt_scope(receipts, status):
    if not receipts or status in {"denied", "failed", "undetermined"} or any(
        row["status"] in {"denied", "failed", "partial"} for row in receipts
    ):
        return "incomplete_execution"
    if any(row["depth_censored"] for row in receipts):
        return "depth_censored"
    if all(row["reported_matches"] == 0 for row in receipts):
        return "confirmed_query_set_zero"
    return "returned_candidates_without_known_citation"


def locate(pmid, pool, final, fused, receipts, page, evidence_scope, shortlist_size):
    provider_found = any(pmid in query["known_direct_ranks"] for query in receipts)
    presented, depth = final.get(pmid), pool.get(pmid)
    if presented and presented <= 10:
        return "first_page_metadata_missing" if page is not None and pmid not in page else "first_page_id"
    if not depth:
        return "provider_id_not_accepted" if provider_found else evidence_scope
    if not presented:
        return "presentation_cap"
    if fused is not None:
        initial = fused.get(pmid)
        if initial and initial <= 10:
            return "reranker_demoted"
        if initial and initial > shortlist_size:
            return "outside_metadata_shortlist"
        return "below_first_page_after_reranking"
    return "provider_or_fused_order_below_page"


def diagnose_arm(name, arm, answer, ranked_ids, pool_ids, sources, form, audit, study_reviews, shortlist_size):
    direct = form["direct_reference_pmids"]
    pool, final = positions(pool_ids), positions(ranked_ids)
    fused = positions(answer["unreranked_ids"]) if "unreranked_ids" in answer else None
    page = {paper["pmid"]: paper for paper in answer["first_page"]} if "first_page" in answer else None
    receipts, counters = [], Counter()
    for query, source in sources:
        receipts.append(receipt_summary(query, source, counters[source], direct))
        counters[source] += 1
    status = answer.get("outcome", answer.get("status"))
    scope = receipt_scope(receipts, status)
    stages = {pmid: locate(pmid, pool, final, fused, receipts, page, scope, shortlist_size) for pmid in direct}
    if not direct:
        first_page = "exact_control_without_positive_labels" if form["exact_query_control"] else "no_direct_reference_labels"
    elif "first_page_id" in stages.values():
        first_page = "known_direct_hit"
    elif "first_page_metadata_missing" in stages.values():
        first_page = "first_page_metadata_missing"
    elif any(pmid in pool for pmid in direct):
        first_page = "known_direct_in_pool_below_page"
    elif "provider_id_not_accepted" in stages.values():
        first_page = "provider_id_not_accepted"
    else:
        first_page = scope
    parsed = answer.get("interpretation")
    if parsed:
        present = parsed["fields"]
        reference = {role: value for role, value in form["reference_fields"].items() if value}
        parsed = {**parsed, "reference_roles_absent": sorted(role for role in reference if not present.get(role))}
        if arm.endswith("_structured"):
            parsed["supplied_values_changed"] = [role for role, value in reference.items() if present.get(role) != value]
    first_page_records = None
    if page is not None:
        first_page_records = []
        for paper in page.values():
            pmid = paper["pmid"]
            record = {"pmid": pmid, "title": paper["title"], "abstract_available": paper.get("abstract_available")}
            if review := study_reviews.get(pmid):
                record["masked_relevance_review"] = review
            first_page_records.append(record)
    if audit and audit["grade"] != "sound":
        earliest = "interpretation_role_or_relationship_defect_observed"
    else:
        earliest = first_page
    return {
        "arm": arm, "status": status, "outcome_at_rank_10": first_page, "receipt_scope": scope,
        "earliest_evidenced_issue": earliest,
        "search_calls": answer.get("search_calls", answer.get("api_calls")),
        "adaptive_trigger": (answer.get("adaptive_decision") or {}).get("reason"),
        "structured_input": (False if arm.endswith("question_only") else None if form["exact_query_control"] else True),
        "interpretation": parsed, "masked_interpretation_review": audit,
        "pool_rank_evidence": "replayed_verified" if name in {"phase1", "phase2"} else "archived",
        "pool_size": len(pool), "ranked_size": len(final), "metadata_status": answer.get("page_status"),
        "first_page_records": first_page_records,
        "receipt_rows": receipts,
        "direct_reference_trace": {pmid: {"localized_stage": stages[pmid], "pool_rank": pool.get(pmid),
                                          "ranked_position": final.get(pmid),
                                          "prefetch_fused_position": fused.get(pmid) if fused is not None else None}
                                   for pmid in direct},
    }


def collect():
    documents = {name: load(archive(name)) for name in RUNS}
    phase1 = {identity(row): row for row in documents["phase1"]["queries"]}
    public = [record for name in PUBLIC_FIXTURES for record in load(LITERATURE / f"{name}.json")]
    public_fixtures = fixture_rows(public, {case["id"]: case for case in public})
    controls = load(LITERATURE / "negative-controls.json")
    result = []
    for name, doc in documents.items():
        audits = (doc.get("analysis", {}).get("surgery_question_interpretation_audit") or {}).get("judgments", ())
        reviews = {entry["token"]: entry for entry in audits}
        audits = (doc.get("analysis", {}).get("exploratory_surgery_first_three_audit") or {}).get("judgments", ())
        study_audits = {entry["token"]: entry for entry in audits} if name == "four-query" else {}
        if name in HOLDOUTS:
            folder = LITERATURE / HOLDOUTS[name]
            cases = load(folder / "surgery-questions.json") + load(folder / "general-questions.json") + controls
            fixtures = fixture_rows(cases, doc["judgments"] | {case["id"]: case for case in controls})
            observations = doc["observations"]
        else:
            fixtures = public_fixtures
            observations = doc["queries"]
        if set(fixtures) != {identity(row) for row in observations}:
            raise ValueError(f"Observed forms in {name} did not match its fixtures.")
        for index, observed in enumerate(observations):
            form = fixtures[identity(observed)]
            audit_key = "input-" + digest_text("four-query-interpretation-input:" + observed["id"])[:14]
            snapshot = {"archive": name, "observation_index": index, "case": observed["id"], "form": observed["form"],
                        "domain": observed["domain"], **form, "arms": {}}
            for arm, answer, ids, pool, receipts in normalize(name, observed, phase1):
                audit = reviews.get(audit_key) if observed["form"] == "original" and arm == "four_query_question_only" else None
                study_reviews = {}
                if study_audits and observed["form"] == "original":
                    for paper in answer["first_page"]:
                        pmid = paper["pmid"]
                        token = "study-" + digest_text(f"four-query-surgery-record:{observed['id']}:{pmid}")[:14]
                        if token in study_audits:
                            study_reviews[pmid] = study_audits[token]
                size = doc.get("configuration", {}).get("rerank_window")
                snapshot["arms"][arm] = diagnose_arm(name, arm, answer, ids, pool, receipts, form, audit, study_reviews, size)
            result.append(snapshot)
    return result


def paired_receipt_evidence(observations):
    # Compare only the same archived question/form and same provider and sort.
    found = defaultdict(list)
    for obs in observations:
        for arm in obs["arms"].values():
            for receipt in arm["receipt_rows"]:
                for pmid, rank in receipt["known_direct_ranks"].items():
                    found[obs["case"], obs["form"], pmid].append((obs["archive"], arm["arm"], receipt, rank))
    for obs in observations:
        for arm in obs["arms"].values():
            own = {(row["provider"], row["sort"], row["query"]): row for row in arm["receipt_rows"]}
            providers = {key[0] for key in own}
            for pmid, trace in arm["direct_reference_trace"].items():
                if trace["pool_rank"] is not None or trace["localized_stage"] == "provider_id_not_accepted":
                    continue
                deeper, alternate, disagreement = {}, {}, {}
                for other_run, other_arm, receipt, rank in found[obs["case"], obs["form"], pmid]:
                    key = receipt["provider"], receipt["sort"], receipt["query"]
                    evidence = {"archive": other_run, "arm": other_arm, "route": receipt["route"], "provider": key[0],
                                "receipt_source": receipt["source"], "receipt_index": receipt["source_index"], "provider_rank": rank}
                    if key in own and own[key]["depth_censored"] and rank > own[key]["provider_returned"]:
                        deeper.setdefault(key, evidence)
                    elif (key in own and rank <= own[key]["provider_returned"]
                          and pmid not in own[key]["known_direct_ranks"]):
                        disagreement.setdefault(key, evidence)
                    elif key not in own and key[0] in providers:
                        alternate.setdefault(key, evidence)
                if deeper:
                    trace["observed_same_query_beyond_returned_depth"] = list(deeper.values())
                if disagreement:
                    trace["observed_same_query_within_depth_disagreement"] = list(disagreement.values())
                if alternate:
                    trace["observed_other_queries_same_provider"] = list(alternate.values())


def summarize(observations):
    grouped = defaultdict(lambda: defaultdict(list))
    for obs in observations:
        for arm, row in obs["arms"].items():
            grouped[obs["archive"]][arm].append(row)
    return {run: {arm: {
        "attempts": len(rows), "outcomes_at_10": Counter(row["outcome_at_rank_10"] for row in rows),
        "per_reference_stages": Counter(item["localized_stage"] for row in rows for item in row["direct_reference_trace"].values()),
        "attempts_with_documented_deeper_hit": sum(any("observed_same_query_beyond_returned_depth" in item
                                                      for item in row["direct_reference_trace"].values()) for row in rows),
        "attempts_with_same_query_receipt_disagreement": sum(any("observed_same_query_within_depth_disagreement" in item
                                                                 for item in row["direct_reference_trace"].values()) for row in rows),
        "attempts_with_observed_alternate_query_hit": sum(any("observed_other_queries_same_provider" in item
                                                            for item in row["direct_reference_trace"].values()) for row in rows),
        "attempts_with_unmapped_phrase_warning": sum(any(
            isinstance(receipt["warnings"], dict) and (receipt["warnings"].get("quotedphrasesnotfound")
                                                      or receipt["warnings"].get("unmapped_phrases"))
            for receipt in row["receipt_rows"]) for row in rows),
    } for arm, rows in arms.items()} for run, arms in grouped.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    observations = collect()
    paired_receipt_evidence(observations)
    summary = summarize(observations)
    result = {"purpose": "retrospective diagnostic analysis of exposed fixtures, not qualification",
              "input_sha256": {str(archive(run).relative_to(ROOT)): sha256(archive(run).read_bytes()).hexdigest() for run in RUNS},
              "observation_count": len(observations), "arm_attempt_count": sum(len(row["arms"]) for row in observations),
              "summary_all_forms": summary,
              "summary_originals": summarize(row for row in observations if row["form"] == "original" and not row["exact_query_control"]),
              "summary_surgery_originals": summarize(row for row in observations if row["form"] == "original" and row["domain"] == "surgery"),
              "observations": observations}
    args.out.write_text(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8")
    print(f"{result['observation_count']} archived forms, {result['arm_attempt_count']} arm attempts")


if __name__ == "__main__":
    main()
