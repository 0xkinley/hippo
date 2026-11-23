"""Find GEO series metadata in NCBI's GDS catalog, without fetching expression data."""

import json
import re
import time
from urllib.parse import urlencode

from . import literature_http

LIMIT = 20


def _get(endpoint, **params):
    url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/" + endpoint
    return json.loads(literature_http.read(url + "?" + urlencode(
        {"tool": "EvoLab", "db": "gds", "retmode": "json", **params})))


def parse_summary(result, ids):
    uids = result.get("uids") if isinstance(result, dict) else None
    if (not isinstance(uids, list) or len(uids) != len(ids)
            or not all(isinstance(uid, str) for uid in uids) or set(uids) != set(ids)):
        raise ValueError("GEO returned an incomplete list of dataset summaries.")
    rows = []
    for uid in ids:
        item = result.get(uid)
        if not isinstance(item, dict) or str(item.get("uid")) != uid:
            raise ValueError("GEO returned a mismatched dataset summary.")
        accession = item.get("accession", "")
        title = item.get("title", "")
        if (not isinstance(accession, str) or not re.fullmatch(r"GSE[0-9]+", accession)
                or not isinstance(title, str) or not title.strip()):
            raise ValueError("GEO returned a series without its accession or title.")
        sample_count = item.get("n_samples")
        platform = re.split(r"[;,\s]+", str(item.get("gpl") or "").strip())
        rows.append({"id": accession, "title": title, "organism": item.get("taxon") or "Not reported",
                     "sample_count": int(sample_count) if str(sample_count).isdecimal() else None,
                     "platform": ", ".join(f"GPL{p}" if p.isdecimal() else p for p in platform if p),
                     "url": "https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=" + accession})
    return rows


def search(terms, get=None):
    get = get or _get
    query = f"({terms}) AND gse[Entry Type]"
    try:
        result = get("esearch.fcgi", term=query, retmax=LIMIT, sort="relevance")["esearchresult"]
        if result.get("ERROR") or result.get("errorlist", {}).get("fieldsnotfound"):
            raise ValueError("NCBI could not interpret the GEO search fields.")
        count, ids = int(result["count"]), result["idlist"]
        if (count < 0 or not isinstance(ids, list) or len(ids) != min(count, LIMIT)
                or len(set(ids)) != len(ids) or not all(isinstance(i, str) and i.isdecimal() for i in ids)):
            raise ValueError("GEO returned invalid dataset identifiers.")
        rows = []
        if ids:
            time.sleep(.36)
            summary = get("esummary.fcgi", id=",".join(ids))["result"]
            rows = parse_summary(summary, ids)
        return {"terms": query, "total": count, "matches": rows}
    except (KeyError, TypeError, ValueError, OSError) as error:
        raise ValueError(f"Could not read GEO metadata. {error}") from error
