"""Local mouse-to-human orthology and matching evidence already saved by Know."""

import csv
import gzip
import hashlib
import io
import re
from pathlib import Path

from . import design_workflow, evidence, experiment_design, know_job, literature_http, trial_results, virtual_mouse
from .storage import file_lock, read_json, utc_now, write_json

DATA = Path(__file__).parent / "data"
SOURCE = "https://www.informatics.jax.org/downloads/reports/HOM_ProteinCoding.rpt"
LICENSE = "https://creativecommons.org/licenses/by/4.0/"


def _pairs(raw):
    fields = ("mgi", "mouse", "mouse_entrez", "hgnc", "human", "human_entrez")
    result = {}
    human_ids = {}
    try:
        rows = csv.reader(io.StringIO(raw.decode("utf-8")), delimiter="\t")
        for row in rows:
            if len(row) != len(fields) or not re.fullmatch("MGI:[0-9]+", row[0]) or not re.fullmatch("HGNC:[0-9]+", row[3]):
                raise ValueError("MGI returned a report with unexpected identifiers or columns.")
            if not row[1] or not row[4] or not row[2].isdecimal() or not row[5].isdecimal():
                raise ValueError("MGI returned a homology row without a gene symbol or identifier.")
            record = dict(zip(fields, row))
            key = record["mouse"].casefold()
            human = record["hgnc"]
            mouse_entrez = record.pop("mouse_entrez")
            previous = result.get(key)
            if ((previous and any(previous[field] != value for field, value in record.items()))
                    or (human in human_ids and human_ids[human] != key)):
                raise ValueError("MGI returned conflicting one-to-one homology assignments.")
            result.setdefault(key, {**record, "mouse_entrez": []})
            if mouse_entrez not in result[key]["mouse_entrez"]:
                result[key]["mouse_entrez"].append(mouse_entrez)
            human_ids[human] = key
    except (UnicodeError, csv.Error) as exc:
        raise ValueError("MGI returned an unreadable homology report.") from exc
    if not result:
        raise ValueError("MGI returned an empty homology report.")
    return result


def _metadata(raw, date, citation_date=None):
    return {"source": SOURCE, "publisher": "Mouse Genome Informatics, The Jackson Laboratory",
            "scope": "One-to-one protein-coding orthologs with MGI and HGNC identifiers",
            "license": LICENSE, "retrieved": date, "source_last_modified": citation_date,
            "sha256": hashlib.sha256(raw).hexdigest()}


def _load(store):
    path = store.root / "orthology" / "mgi.json"
    if path.is_file():
        record = read_json(path)
        return record["metadata"], record["pairs"]
    raw = gzip.decompress((DATA / "mgi-mouse-human.tsv.gz").read_bytes())
    metadata = read_json(DATA / "mgi-mouse-human.json")
    if _metadata(raw, metadata["retrieved"], metadata.get("source_last_modified"))["sha256"] != metadata["sha256"]:
        raise ValueError("The bundled MGI report failed its checksum.")
    return metadata, _pairs(raw)


def refresh(store, read=None):
    path = store.root / "orthology" / "mgi.json"
    raw = (read or literature_http.read)(SOURCE)
    pairs = _pairs(raw)
    metadata = _metadata(raw, utc_now())
    with file_lock(path.with_suffix(".lock"), blocking=True):
        write_json(path, {"metadata": metadata, "pairs": pairs})
    return {"metadata": metadata, "pairs": len(pairs)}


def _ortholog(endpoint, pairs):
    token = re.fullmatch(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)(?:\s+(?:(?:mRNA|protein|gene|transcript)\s+)?"
                         r"(?:expression|abundance|levels?|content|quantity))?\s*", endpoint, re.I)
    return pairs.get(token[1].casefold()) if token else None


def _mentions(text, terms):
    text = virtual_mouse._norm(text)
    return any(re.search(r"(?<![\w.-])" + re.escape(term) + r"(?![\w.-])", text) for term in terms if term)


def _matches(endpoint, terms):
    return (virtual_mouse._endpoint(endpoint) in terms or _mentions(endpoint, terms))


def _mouse_comparisons(outcome, design):
    visit = outcome["assessment_time"]
    if visit not in design["time_points"]:
        visit = design["time_points"][-1] if design["time_points"] else None
    means = {row["group"]: row["mean"] for row in outcome["group_summaries"]
             if row["time_point"] == visit and row["mean"] is not None}
    control = design["arms"][0]["name"]
    if control not in means:
        return []
    return [{"terms": [virtual_mouse._norm(part) for part in (arm["intervention"], arm["coexposure"]) if part],
             "control": virtual_mouse._norm(control), "direction": "increase" if means[arm["name"]] > means[control] else
             "decrease" if means[arm["name"]] < means[control] else "equal"}
            for arm in design["arms"][1:] if arm["name"] in means]


def _consistency(finding, mouse):
    intervention = virtual_mouse._norm(finding["intervention"])
    exposures = set(re.split(r"\s+(?:and|plus|with)\s+|\s*\+\s*", intervention))
    comparator = virtual_mouse._norm(finding["comparator"])
    matching = [row for row in mouse if row["terms"] and row["control"] == comparator and
                (set(row["terms"]) == {intervention} or set(row["terms"]) == exposures)]
    direction = finding.get("direction")
    if len(matching) != 1 or direction not in ("increase", "decrease") or matching[0]["direction"] == "equal":
        return "Direction needs a comparable group and outcome."
    return "Same observed direction." if matching[0]["direction"] == direction else "Opposite observed direction."


def _human_papers(rows, terms, mouse, *, observed):
    result = []
    for paper in rows:
        for finding in paper.get("findings", []):
            if finding.get("species") != "human" or not _matches(finding["endpoint"], terms):
                continue
            result.append({"kind": "Paper", "id": paper["pmid"], "title": paper["title"], "by": paper["by"],
                           "url": f"https://pubmed.ncbi.nlm.nih.gov/{paper['pmid']}/",
                           "direction": finding["direction"], "consistency": _consistency(finding, mouse) if observed else
                           "Practice data cannot establish directional consistency with human studies."})
    return result


def _matching_metadata(resources, saved_trials, terms):
    result = []
    for item in resources["geo"]:
        organism = item.get("organism", "")
        if _mentions(" ".join(organism) if isinstance(organism, list) else organism, ("homo sapiens", "human")) and _mentions(item["title"], terms):
            result.append({**{key: item[key] for key in ("id", "title", "url")}, "kind": "GEO dataset",
                           "consistency": "Dataset metadata matches. Check the measured results for direction."})
    outcomes = {item["id"]: [row["title"] for row in item.get("rows", [])] for item in saved_trials}
    for item in resources["trials"]:
        fields = [item["title"], *item.get("conditions", []), *outcomes.get(item["id"], [])]
        if any(_matches(field, terms) for field in fields):
            result.append({**{key: item[key] for key in ("id", "title", "url")}, "kind": "Registered trial",
                           "consistency": "Trial metadata matches. Check the comparison and result for direction."})
    return result


def translate(store, project, analysis):
    versions = experiment_design.state(store, project["id"])["versions"]
    version = next((item for item in versions if item["fingerprint"] == analysis["design_fingerprint"]), None)
    if not version or virtual_mouse._norm(version["design"]["species"]) not in ("mouse", "mice", "mus musculus"):
        return None
    metadata, pairs = _load(store)
    _, extracted = design_workflow.current_evidence(store, project)
    papers = list(evidence.eligible_publications(extracted).values())
    resources = know_job.resources(store, project["id"], project=project)
    trials = trial_results.saved(store, project["review_id"]) if project.get("review_id") else []
    result = []
    for outcome in analysis["outcomes"]:
        endpoint = outcome["outcome"]
        pair = _ortholog(endpoint, pairs) if outcome["assay"] in ("qpcr", "western") else None
        terms = {virtual_mouse._endpoint(endpoint)}
        if pair:
            terms.add(pair["human"].casefold())
        observed = analysis["data_kind"] == "real"
        matches = _human_papers(papers, terms, _mouse_comparisons(outcome, version["design"]) if observed else [], observed=observed)
        matches += _matching_metadata(resources, trials, terms)
        result.append({"outcome": endpoint, "ortholog": pair, "evidence": matches})
    return {"metadata": metadata, "outcomes": result}
