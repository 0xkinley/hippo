"""Run a saved review's PubMed search and attach screening decisions to verified records."""

import hashlib
import json
import re
import time
from urllib.parse import urlencode
import xml.etree.ElementTree as ET

from . import literature_http, openai_review, review_plan
from .screening import agreement, DEFAULT_CRITERIA, MANUAL, current_labels, is_decision, pending_reason, summary_fingerprint
from .storage import file_lock, read_json, utc_now, write_json


_PUBMED_ID = re.compile(r"[0-9]{1,12}")
_RETRIEVAL_LIMIT = 9999
_FETCH_BATCH = 100


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _get(endpoint, **params):
    url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/" + endpoint + "?" + urlencode(
        {"db": "pubmed", "tool": "EvoLab", **params})
    try:
        return literature_http.read(url)
    except OSError as error:
        raise ValueError(f"PubMed could not complete the request. Try the search again. ({error})") from error


def _text(node, path):
    element = node.find(path)
    return "" if element is None else " ".join("".join(element.itertext()).split())


def parse_records(raw):
    root = ET.fromstring(raw)
    if root.tag != "PubmedArticleSet":
        raise ValueError("PubMed did not return an article set.")
    records = {}
    for entry in root:
        article = entry.find("MedlineCitation/Article")
        if article is None:  # PubMed also indexes book chapters.
            article = entry.find("BookDocument")
        if article is None:
            raise ValueError("Unrecognized PubMed record.")
        pmid = _text(entry, ".//PMID")
        title = _text(article, "ArticleTitle") or _text(article, "Book/BookTitle")
        abstract = [" ".join("".join(n.itertext()).split()) for n in article.findall("Abstract/AbstractText")]
        record = {"pmid": pmid, "title": title, "journal": _text(article, "Journal/ISOAbbreviation") or _text(article, "Book/BookTitle"),
                  "date": _text(article, "Journal/JournalIssue/PubDate/Year") or _text(article, "Journal/JournalIssue/PubDate/MedlineDate") or _text(article, "Book/PubDate/Year"),
                  "author": _text(article, "AuthorList/Author/LastName") or _text(article, "AuthorList/Author/CollectiveName"),
                  "abstract": abstract, "types": [n.text for n in article.findall("PublicationTypeList/PublicationType")],
                  "indexing": [_text(n, "DescriptorName") for n in entry.findall(".//MeshHeading")],
                  "notices": [(n.get("RefType"), _text(n, "PMID")) for n in entry.findall(".//CommentsCorrections")]}
        if not pmid.isdecimal() or not title or pmid in records:
            raise ValueError("PubMed returned an incomplete or repeated record.")
        # The last author's first listed affiliation is a proxy for shared authorship,
        # not a unique lab identifier. Preserve old record digests when it is absent.
        lab = _text(article, "AuthorList/Author[last()]/AffiliationInfo/Affiliation")
        if lab:
            record["lab"] = lab
        record["digest"] = _digest(record)
        records[pmid] = record
    return records


def _paths(store, identifier):
    plan = review_plan.load(store, identifier)
    folder = store.root / "review-plans" / plan.get("protocol_id", identifier)
    path = folder / "screening.json"
    screening = read_json(path) if path.is_file() else {}
    return plan, folder, screening


def view(store, identifier):
    plan, folder, screening = _paths(store, identifier)
    query = screening.get("query", plan["terms"])
    base = {"id": identifier, "question": plan["question"], "query": query, "criteria": screening.get("criteria", DEFAULT_CRITERIA),
            "screening_notice": screening.get("screening_notice", "")}
    from . import trial_results
    trials = trial_results.saved(store, identifier)
    if trials:
        base["trial_results"] = trials
    source_path = folder / "sources.json"
    datasets = plan.get("datasets")
    if datasets is None and source_path.is_file():
        datasets = read_json(source_path)
    if datasets:
        from .source_fit import assess
        base["fit"] = assess(store, datasets, plan["question"])
    path = folder / "pubmed.json"
    if not path.exists():
        return {**base, "searched_at": None}
    search = read_json(path)
    if search.get("discovery_id"):
        base["discovery_id"] = search["discovery_id"]
    managed = review_plan.managed_by_know(store, plan)
    rows, counts = [], dict(included=0, excluded=0, uncertain=0, pending=0)
    for record in search["records"]:
        decision = current_labels(screening.get("decisions", {}).get(record["pmid"], {}))
        if decision.get("digest") != record["digest"] or search["query"] != query:
            decision = {"status": "pending", "reason": "This version of the record awaits screening."}
        elif managed and not is_decision(decision, openai_review.is_author):
            decision = {"status": "pending", "by": "unverified", "reason": "Awaiting current eligibility and provenance checks."}
        counts[decision["status"]] += 1
        if decision["status"] == "pending" or decision.get("producer") == MANUAL or decision.get("needs_adjudication"):
            decision = {**decision, "manual_screening": True, "digest": record["digest"],
                        "abstract": " ".join(record.get("abstract") or [])}
            if decision["status"] == "pending" and search["query"] == query:
                decision["reason"] = pending_reason(screening, record["pmid"], record["digest"]) or decision["reason"]
        rows.append({**{k: record[k] for k in ("pmid", "title", "journal", "date", "author")}, **{k: record[k] for k in ("source", "reference") if k in record}, **decision})
    fingerprint = screening.get("summary_fingerprint")
    complete = (not managed and (not fingerprint or fingerprint == summary_fingerprint(search, screening))
                and not counts["pending"] and len(rows) == len(screening.get("decisions", {}))
                and search["query"] == query and bool(screening.get("summary")))
    unrecorded = "not recorded: written outside hippo's screening step, so treat it as unverified"
    screened_by = sorted({row.get("by") or unrecorded for row in rows if row["status"] != "pending"})
    return {**base, "query": search["query"], "searched_at": search["searched_at"], "translation": search["translation"],
            "total": len(rows), "counts": counts, "agreement": agreement(rows), "rows": rows, "summary": screening["summary"] if complete else [],
            "gaps": screening.get("gaps", []) if complete else [], "method": screening.get("method", "") if complete else "",
            "screened_by": screened_by,
            "summary_by": (screening.get("summary_by") or "not recorded: written outside hippo's pipeline, so treat it as unverified")
                          if complete else ""}


def merge_approved(folder, snapshot):
    """Keep investigator-approved agent candidates when the base PubMed search is fetched again."""
    path = folder / "approved-searches.json"
    if path.is_file():
        seen = {r["pmid"] for r in snapshot["records"]}
        snapshot["records"].extend(r for r in read_json(path)["records"] if r["pmid"] not in seen)


def _checkpoint(path):
    try:
        return read_json(path)
    except (FileNotFoundError, json.JSONDecodeError, UnicodeError):
        return None


def _valid_ids(ids):
    return (isinstance(ids, list) and len(ids) <= _RETRIEVAL_LIMIT
            and all(isinstance(pmid, str) and _PUBMED_ID.fullmatch(pmid) for pmid in ids)
            and len(set(ids)) == len(ids))


def _retrieval(path, query, get):
    saved = _checkpoint(path)
    if isinstance(saved, dict):
        manifest = saved.get("manifest")
        if (isinstance(manifest, dict) and manifest.get("query") == query and _valid_ids(manifest.get("ids"))
                and isinstance(manifest.get("translation"), str) and isinstance(manifest.get("searched_at"), str)
                and saved.get("digest") == _digest(manifest)):
            return saved

    result = json.loads(get("esearch.fcgi", term=query, retmode="json", retmax=_RETRIEVAL_LIMIT))["esearchresult"]
    count, ids = int(result["count"]), result["idlist"]
    if count > _RETRIEVAL_LIMIT:
        raise ValueError("This query exceeds PubMed’s 9,999-record retrieval limit. Narrow the search terms.")
    if result.get("errorlist") or not _valid_ids(ids) or len(ids) != count:
        raise ValueError("PubMed returned an invalid query or an incomplete list of identifiers.")
    manifest = {"query": query, "ids": ids, "searched_at": utc_now(), "translation": result.get("querytranslation") or ""}
    saved = {"manifest": manifest, "digest": _digest(manifest)}
    write_json(path, saved)
    return saved


def _fetch_batch(path, manifest_digest, batch, get):
    saved = _checkpoint(path)
    if isinstance(saved, dict) and saved.get("retrieval") == manifest_digest:
        rows = saved.get("records")
        if (isinstance(rows, list) and all(isinstance(row, dict) for row in rows)
                and [row.get("pmid") for row in rows] == batch
                and all(row.get("digest") == _digest({k: v for k, v in row.items() if k != "digest"}) for row in rows)):
            return rows

    time.sleep(.36)
    fetched = parse_records(get("efetch.fcgi", id=",".join(batch), retmode="xml"))
    if set(fetched) != set(batch):
        raise ValueError("PubMed did not return all requested citations. Please retry.")
    rows = [fetched[pmid] for pmid in batch]
    write_json(path, {"retrieval": manifest_digest, "records": rows})
    return rows


def run(store, identifier, get=_get, progress=None):
    plan, folder, screening = _paths(store, identifier)
    query = screening.get("query", plan["terms"])
    checkpoint = folder / "pubmed-retrieval"
    manifest_path = checkpoint / "manifest.json"
    with file_lock(folder / "pubmed.lock", blocking=True):
        try:
            retrieval = _retrieval(manifest_path, query, get)
            manifest = retrieval["manifest"]
            ids, records = manifest["ids"], []
            if progress:
                progress(0, len(ids))
            for start in range(0, len(ids), _FETCH_BATCH):
                batch = ids[start:start + _FETCH_BATCH]
                records.extend(_fetch_batch(checkpoint / f"{start}.json", retrieval["digest"], batch, get))
                if progress:
                    progress(len(records), len(ids))
            snapshot = {"searched_at": manifest["searched_at"], "query": query, "translation": manifest["translation"],
                        "records": records}
        except (KeyError, TypeError, ET.ParseError, json.JSONDecodeError) as error:
            raise ValueError("PubMed returned an unreadable response. Please retry.") from error
        merge_approved(folder, snapshot)
        write_json(folder / "pubmed.json", snapshot)
        manifest_path.unlink(missing_ok=True)
        for path in checkpoint.glob("*.json"):
            if path.stem.isdecimal():
                path.unlink(missing_ok=True)
        return view(store, identifier)
