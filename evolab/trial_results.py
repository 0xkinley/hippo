"""Find registered trials with posted results and import their arm-level outcomes.

Works for any ClinicalTrials.gov study. EvoLab contacts clinicaltrials.gov only when the user
asks it to search or import, and stores the raw registry record next to the review so the
comparison can be re-checked later.
"""

import json
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from . import review_plan
from .storage import file_lock, read_json, utc_now, write_json

API = "https://clinicaltrials.gov/api/v2/studies"
NCT = re.compile(r"NCT\d{8}")


def _download(nct):
    request = Request(f"{API}/{nct}", headers={"Accept": "application/json", "User-Agent": "EvoLab"})
    try:
        with urlopen(request, timeout=20) as response:
            return json.load(response)
    except (OSError, ValueError) as error:
        raise ValueError("Could not read the ClinicalTrials.gov record. Please try again.") from error


def _search(terms):
    query = urlencode({"query.term": terms, "aggFilters": "results:with", "pageSize": 8,
                       "fields": "NCTId,BriefTitle,OverallStatus,Phase,EnrollmentCount,Condition,InterventionName"})
    request = Request(f"{API}?{query}", headers={"Accept": "application/json", "User-Agent": "EvoLab"})
    try:
        with urlopen(request, timeout=20) as response:
            return json.load(response)
    except (OSError, ValueError) as error:
        raise ValueError("Could not search ClinicalTrials.gov. Please try again.") from error


def snapshot_name(nct):
    return f"{nct}.json"


def comparison(snapshot):
    """Turn a stored registry record into a table: one row per posted outcome, one column per arm."""
    try:
        record = snapshot["record"]
        protocol = record["protocolSection"]
        ident = protocol["identificationModule"]
        arms, rows = [], []
        for outcome in record["resultsSection"]["outcomeMeasuresModule"]["outcomeMeasures"]:
            if outcome.get("reportingStatus") != "POSTED":
                continue
            groups = [(g["id"], g["title"]) for g in outcome["groups"]]
            for _, title in groups:
                if title not in arms:
                    arms.append(title)
            counts = {c["groupId"]: c["value"] for d in outcome.get("denoms", [])
                      if d["units"].casefold() == "participants" for c in d["counts"]}
            by_title = {title: identifier for identifier, title in groups}
            for group in outcome.get("classes", []):
                for category in group["categories"]:
                    measurements = {m["groupId"]: m for m in category["measurements"]}
                    rows.append({"title": outcome["title"], "category": " · ".join(filter(None, (
                        group.get("title"), category.get("title")))), "type": outcome["type"],
                        "time": outcome["timeFrame"], "stat": outcome.get("paramType", ""),
                        "unit": outcome.get("unitOfMeasure", ""), "spread": outcome.get("dispersionType"), "groups": {
                            title: dict(measurements.get(identifier, {}), participants=counts.get(identifier))
                            for title, identifier in by_title.items()}})
        if not rows or not any(v.get("value") is not None for r in rows for v in r["groups"].values()):
            raise ValueError("The registry has no posted group results for this trial.")
        for row in rows:
            row["values"] = [row["groups"].get(arm, {}) for arm in arms]
            del row["groups"]
        nct = ident["nctId"]
        return {"id": nct, "title": ident["briefTitle"], "arms": arms, "rows": rows,
                "url": f"https://clinicaltrials.gov/study/{nct}?tab=results",
                "posted": protocol["statusModule"].get("resultsFirstPostDateStruct", {}).get("date", ""),
                "imported": snapshot["imported"]}
    except (TypeError, KeyError, AttributeError) as error:
        raise ValueError("The registry record lacks the expected trial groups or outcome fields.") from error


def find_trials(store, review_id, search=_search):
    """Registered trials with posted results that match the review's search terms."""
    plan = review_plan.load(store, review_id)
    words = re.findall(r"[A-Za-z0-9-]{3,}", plan["terms"].replace(" AND ", " ").replace(" OR ", " "))
    terms = " ".join(word for word in words if word.upper() not in ("AND", "NOT"))[:300]
    found = []
    for study in search(terms).get("studies", []):
        section = study.get("protocolSection", {})
        ident = section.get("identificationModule", {})
        if not NCT.fullmatch(ident.get("nctId", "")):
            continue
        found.append({"id": ident["nctId"], "title": ident.get("briefTitle", ""),
                      "status": section.get("statusModule", {}).get("overallStatus", ""),
                      "phase": ", ".join(section.get("designModule", {}).get("phases", []) or []),
                      "enrolled": section.get("designModule", {}).get("enrollmentInfo", {}).get("count"),
                      "conditions": section.get("conditionsModule", {}).get("conditions", [])[:3],
                      "url": f"https://clinicaltrials.gov/study/{ident['nctId']}"})
    return {"terms": terms, "trials": found}


def saved(store, review_id):
    folder = store.root / "review-plans" / review_id
    return [comparison(read_json(path)) for path in sorted(folder.glob("NCT*.json"))] if folder.is_dir() else []


def import_for_review(store, review_id, trial_id, download=_download):
    trial_id = str(trial_id).strip().upper()
    if not NCT.fullmatch(trial_id):
        raise ValueError("Enter a ClinicalTrials.gov ID such as NCT01234567.")
    review_plan.load(store, review_id)
    path = store.root / "review-plans" / review_id / snapshot_name(trial_id)
    with file_lock(path.with_suffix(".lock"), blocking=True):
        if path.is_file():
            return comparison(read_json(path))
        record = download(trial_id)
        if record.get("protocolSection", {}).get("identificationModule", {}).get("nctId") != trial_id:
            raise ValueError("ClinicalTrials.gov returned a different study.")
        snapshot = {"imported": utc_now(), "source": f"{API}/{trial_id}", "record": record}
        result = comparison(snapshot)
        write_json(path, snapshot)
        return result
