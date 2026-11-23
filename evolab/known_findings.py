"""Select a traceable published observation for the project's evidence summary."""

import math
import re

from . import evidence, virtual_mouse


def _words(value):
    return {word for word in re.findall(r"[^\W_]+", value.casefold()) if len(word) > 2}


def _measurement(record, paper):
    return {"kind": "published_measurement", "pmid": record["pmid"], "title": paper["title"],
            "by": record["by"], "endpoint": record["endpoint"], "exposure": record["exposure"],
            "coexposure": record["coexposure"], "comparator": record["comparator"],
            "species": record["species"], "day": record["day"], "time_point": record.get("time_point", ""),
            "effect": record["effect"], "scale": record["scale"], "locator": record["locator"],
            "dose_mg_kg": record["dose_mg_kg"], "quote": record.get("quote", "")}


def _component(records, combined):
    """Find the same exposure alone measured against the identical reference group."""
    if not combined["coexposure"] or combined["record_type"] != "arms":
        return None
    shared = ("pmid", "cohort_id", "day", "dose_mg_kg", "dose_status", "species", "scale", "comparator",
              "strain", "sex", "control_mean", "control_sd", "control_n", "unit")
    matches = [r for r in records if r["record_type"] == "arms" and not r["coexposure"]
               and evidence._normal(r["exposure"]) == evidence._normal(combined["exposure"])
               and virtual_mouse._endpoint(r["endpoint"]) == virtual_mouse._endpoint(combined["endpoint"])
               and all(r.get(field) == combined.get(field) for field in shared)]
    return matches[0] if len(matches) == 1 else None


def summary(folder, rows, project, included_count):
    """Choose by relevance, never by the size or significance of the effect."""
    papers = evidence.eligible_publications(rows)
    fields = project.get("question_structured") or {}
    requested = fields.get("species") or ("human" if project.get("study_type") == "clinical_retrospective" else "")
    question = _words(project["question"])
    outcomes = _words(fields.get("outcomes", ""))
    observed = virtual_mouse.records(folder, rows, include_calibration=False)["quantitative"] if papers else []
    observed = [record for record in observed if record["pmid"] in papers and math.isfinite(record["effect"])]
    candidates = [(_measurement(record, papers[record["pmid"]]), record) for record in observed]
    for paper in papers.values():
        for finding in paper.get("findings", []):
            if (finding["direction"] == "unclear" or not finding["intervention"] or not finding["comparator"]
                    or evidence.bundled_endpoint(finding["endpoint"])):
                continue
            candidates.append(({**finding, "kind": "abstract_finding", "pmid": paper["pmid"],
                                "title": paper["title"], "by": paper["by"], "exposure": finding["intervention"],
                                "coexposure": "", "locator": "Title/abstract"}, None))

    def rank(candidate):
        finding, record = candidate
        terms = _words(" ".join(finding[key] for key in ("endpoint", "exposure", "coexposure", "comparator")))
        return (bool(requested) and finding["species"] != requested, -len(terms & question),
                -len(_words(finding["endpoint"]) & outcomes), record is None,
                papers[finding["pmid"]].get("confidence") not in {"high", "medium"},
                finding["pmid"], finding["endpoint"], finding.get("time_point", ""), finding["locator"])

    result = {"included_count": included_count, "publication_count": len(papers), "finding": None, "comparison": None}
    if candidates:
        finding, record = min(candidates, key=rank)
        result["finding"] = finding
        if record and (companion := _component(observed, record)):
            result["comparison"] = _measurement(companion, papers[companion["pmid"]])
    return result
