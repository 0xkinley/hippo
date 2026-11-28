"""Researcher-cited full-text evidence for comparisons in a saved Know search."""

from collections import defaultdict

from . import evidence, lifecycle
from .storage import file_lock, read_json, utc_now, write_json


def _identity(comparison, endpoint):
    labels = [evidence._normal(comparison.get(field, "")) for field in evidence.CONTEXT]
    return (*labels, evidence._normal(endpoint), bool(comparison.get("derived")))


def _load(folder):
    path = folder / "full-text-evidence.json"
    return read_json(path) if path.is_file() else []


def save(folder, report, rows, payload):
    """Save a citation to an eligible paper without changing its abstract extraction."""
    gap = payload.get("gap")
    if not isinstance(gap, dict) or gap not in report["untested"]:
        raise ValueError("Choose a comparison awaiting a source check in the current evidence map.")

    matrix = report["matrix"]
    outcome = gap["endpoint"]
    comparison = _identity(gap, outcome)
    column = matrix["columns"].index(outcome)
    review = next(row["cells"][column]["review"] for row in matrix["rows"] if _identity(row, outcome) == comparison)
    pmid = payload.get("pmid")
    if not isinstance(pmid, str) or pmid not in review["related_pmids"]:
        raise ValueError("Choose a related paper from the current review.")
    source = evidence.eligible_publications(rows).get(pmid)
    if source is None:
        raise ValueError("This paper is no longer eligible in the current review.")

    locator = lifecycle.text_field(payload.get("locator"), "Figure, table or page", 120, 2)
    timing = payload.get("timing")
    if timing not in ("confirmed", "unclear"):
        raise ValueError("Choose whether the measurement timing is confirmed or unclear.")
    time_point = lifecycle.text_field(payload.get("time_point", ""), "Reported time point", 200, int(timing == "confirmed"))
    if timing == "unclear" and time_point:
        raise ValueError("Describe ambiguous times in the note when timing is unclear.")
    note = lifecycle.text_field(payload.get("note", ""), "Full-text note", 1000)
    citation = {"comparison": gap, "pmid": pmid, "digest": source["digest"], "locator": locator,
                "timing": timing, "time_point": time_point, "note": note, "by": "Researcher full-text citation"}

    with file_lock(folder / "full-text-evidence.lock", blocking=True):
        records = _load(folder)
        for index, prior in enumerate(records):
            if (prior["pmid"] != pmid or prior["digest"] != source["digest"]
                    or _identity(prior["comparison"], prior["comparison"]["endpoint"]) != comparison):
                continue
            if all(prior.get(field) == value for field, value in citation.items()):
                return prior
            record = {**citation, "created": prior["created"], "updated": utc_now()}
            records[index] = record
            break
        else:
            created = utc_now()
            record = {**citation, "created": created, "updated": created}
            records.append(record)
        write_json(folder / "full-text-evidence.json", records)
        return record


def apply(report, folder, rows):
    """Attach current citations and remove resolved gaps while keeping abstract counts and directions."""
    return apply_records(report, _load(folder), rows)


def apply_records(report, records, rows):
    """Apply the supplied citation records to the evidence map."""
    if not records:
        return report

    sources = evidence.eligible_publications(rows)
    by_comparison = defaultdict(list)
    for record in records:
        source = sources.get(record["pmid"])
        if source and source["digest"] == record["digest"]:
            comparison = record["comparison"]
            by_comparison[_identity(comparison, comparison["endpoint"])].append(record)

    resolved = set()
    matrix = report["matrix"]
    for row in matrix["rows"]:
        visit = evidence._normal(row["time_point"])
        has_visit = evidence._specified(visit) and visit != "unreported"
        for endpoint, cell in zip(matrix["columns"], row["cells"], strict=True):
            key = _identity(row, endpoint)
            citations = by_comparison.get(key)
            if not citations:
                continue
            cell["full_text"] = citations
            if not has_visit or any(record["timing"] == "confirmed" and evidence._normal(record["time_point"]) == visit
                                    for record in citations):
                cell["gap_resolved"] = True
                cell["review"].pop("opportunity", None)
                resolved.add(key)

    report["untested"] = [gap for gap in report["untested"] if _identity(gap, gap["endpoint"]) not in resolved]
    return report
