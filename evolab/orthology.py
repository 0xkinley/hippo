"""Local mouse-to-human orthology and matching evidence already saved by Know."""

import csv
import gzip
import hashlib
import io
import math
import re
from pathlib import Path

from . import design_workflow, evidence, experiment_design, know_job, literature_http, trial_results, virtual_mouse
from .storage import file_lock, read_json, utc_now, write_json

DATA = Path(__file__).parent / "data"
SOURCE = "https://www.informatics.jax.org/downloads/reports/HOM_ProteinCoding.rpt"
LICENSE = "https://creativecommons.org/licenses/by/4.0/"
PRACTICE_DIRECTION = "Practice data cannot establish directional consistency with human studies."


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


def _arm_exposures(arm):
    return {virtual_mouse._norm(part) for part in (arm["intervention"], arm["coexposure"]) if part}


def _mouse_comparisons(outcome, design):
    visit = outcome["assessment_time"]
    if visit not in design["time_points"]:
        visit = design["time_points"][-1] if design["time_points"] else None
    means = {row["group"]: row["mean"] for row in outcome["group_summaries"]
             if row["time_point"] == visit and row["mean"] is not None and math.isfinite(row["mean"])}
    reference = design["arms"][0]
    control = reference["name"]
    if control not in means:
        return []
    return [{"terms": _arm_exposures(arm), "control_terms": _arm_exposures(reference),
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


def _human_papers(rows, terms, endpoint, mouse, *, observed):
    result = []
    for paper in rows:
        for finding in paper.get("findings", []):
            if finding.get("species") != "human" or not _matches(finding["endpoint"], terms):
                continue
            if not observed:
                consistency = PRACTICE_DIRECTION
            elif virtual_mouse._endpoint(finding["endpoint"]) == endpoint:
                consistency = _consistency(finding, mouse)
            else:
                consistency = "Direction needs a comparable group and outcome."
            result.append({"kind": "Paper", "id": paper["pmid"], "title": paper["title"], "by": paper["by"],
                           "url": f"https://pubmed.ncbi.nlm.nih.gov/{paper['pmid']}/",
                           "direction": finding["direction"], "consistency": consistency})
    return result


def _trial_units(unit):
    unit = virtual_mouse._norm(unit)
    return "%" if unit in {"pct", "percent", "percentage"} else unit


def _trial_value(measure):
    value = str(measure.get("value", ""))
    count = str(measure.get("participants", ""))
    if not count.isdecimal() or int(count) < 1 or not re.fullmatch(
        r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", value
    ):
        return None
    mean = float(value)
    return mean if math.isfinite(mean) else None


def _trial_exposures(arm):
    # Registry labels often prefix the intervention name with its indexed type.
    prefix = r"^(?:drug|biological|device|dietary supplement|procedure|behavioral|radiation|other):\s*"
    return {re.sub(prefix, "", virtual_mouse._norm(value)) for value in arm["interventions"]}


def _trial_contrast(trial, row, comparison):
    exposures = set(comparison["terms"])
    if not exposures or comparison["direction"] == "equal":
        return None
    arms = {"treated": [], "control": []}
    for label, measure in zip(trial["arms"], row["values"]):
        name = virtual_mouse._norm(label)
        protocol = trial.get("arm_protocols", {}).get(name)
        if not protocol or not measure.get("groupId"):
            continue
        terms = _trial_exposures(protocol)
        arm = (label, measure)
        if terms == exposures and protocol["type"] in {"EXPERIMENTAL", "ACTIVE_COMPARATOR"}:
            arms["treated"].append(arm)
        if name == comparison["control"]:
            expected = set(comparison["control_terms"])
            is_comparator = protocol["type"] in {"ACTIVE_COMPARATOR", "PLACEBO_COMPARATOR", "SHAM_COMPARATOR"}
            if (is_comparator and terms == (expected or {name})) or (
                not terms and not expected and protocol["type"] == "NO_INTERVENTION"
            ):
                arms["control"].append(arm)
    if len(arms["treated"]) != 1 or len(arms["control"]) != 1:
        return None
    (treated_label, treated), = arms["treated"]
    (control_label, control), = arms["control"]
    treated_mean, control_mean = _trial_value(treated), _trial_value(control)
    if (treated["groupId"] == control["groupId"] or treated_mean is None
            or control_mean is None or treated_mean == control_mean):
        return None
    if (_trial_units(row["unit"]) == "%" and virtual_mouse._scale(row["title"]) == "percentage_points"
            and not (0 <= treated_mean <= 100 and 0 <= control_mean <= 100)):
        return None
    direction = "increase" if treated_mean > control_mean else "decrease"
    agreement = "Same" if direction == comparison["direction"] else "Opposite"
    return {"direction": direction, "consistency": f"{agreement} direction in the reported group means.",
            "by": (f"{row['title']} at {row['time']} · {treated_label} {treated['value']} "
                   f"versus {control_label} {control['value']} {row['unit']}")}


def _trial_direction(trial, rows, endpoint, outcome, mouse):
    # Titles can match for discovery without identifying the same assessed quantity.
    day = virtual_mouse._day(outcome["assessment_time"])
    unit = _trial_units(outcome.get("plot_unit"))
    if not day or not unit or trial.get("intervention_model") != "PARALLEL":
        return None
    aligned = [row for row in rows if virtual_mouse._endpoint(row["title"]) == endpoint
               and virtual_mouse._day(row["time"]) == day]
    if len(aligned) != 1:
        return None
    row = aligned[0]
    if (row.get("category") or not row.get("distinct_arms") or virtual_mouse._norm(row["stat"]) != "mean"
            or _trial_units(row["unit"]) != unit):
        return None
    matches = [contrast for comparison in mouse if (contrast := _trial_contrast(trial, row, comparison))]
    return matches[0] if len(matches) == 1 else None


def _supporting_resources(resources, saved_trials, terms, endpoint, outcome, mouse, *, observed):
    result = []
    for item in resources["geo"]:
        organism = item.get("organism", "")
        if _mentions(" ".join(organism) if isinstance(organism, list) else organism, ("homo sapiens", "human")) and _mentions(item["title"], terms):
            result.append({**{key: item[key] for key in ("id", "title", "url")}, "kind": "GEO dataset",
                           "consistency": "Dataset metadata matches. Check the measured results for direction."})
    trials = {item["id"]: item for item in resources["trials"]}
    for item in saved_trials:
        trials[item["id"]] = {**trials.get(item["id"], {}), **item}
    for item in trials.values():
        rows = [row for row in item.get("rows", []) if _matches(row["title"], terms)]
        if not rows and not any(_matches(field, terms) for field in [item["title"], *item.get("conditions", [])]):
            continue
        trial = {key: item[key] for key in ("id", "title", "url")}
        if rows:
            direction = _trial_direction(item, rows, endpoint, outcome, mouse) if observed else None
            result.append({**trial, "kind": "Posted trial result", **(direction or {
                "consistency": "Direction needs a comparable outcome, visit, and groups." if observed else
                PRACTICE_DIRECTION,
            })})
        else:
            result.append({**trial, "kind": "Registered trial",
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
        endpoint = virtual_mouse._endpoint(endpoint)
        terms = {endpoint}
        if pair:
            symbol = pair["human"].casefold()
            endpoint = symbol + endpoint[len(pair["mouse"]):]
            terms.update((symbol, endpoint))
        observed = analysis["data_kind"] == "real"
        mouse = _mouse_comparisons(outcome, version["design"]) if observed and not outcome.get("issues") else []
        matches = _human_papers(papers, terms, endpoint, mouse, observed=observed)
        matches += _supporting_resources(resources, trials, terms, endpoint, outcome, mouse, observed=observed)
        result.append({"outcome": outcome["outcome"], "ortholog": pair, "evidence": matches})
    return {"metadata": metadata, "outcomes": result}
