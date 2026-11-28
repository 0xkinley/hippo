"""Find registered trials with posted results and import their arm-level outcomes.

Works for any ClinicalTrials.gov study. hippo contacts clinicaltrials.gov only when the user
asks it to search or import, and stores the raw registry record next to the review so the
comparison can be re-checked later.
"""

import json
import re
from urllib.parse import urlencode

from . import literature_http, review_plan
from .storage import file_lock, read_json, utc_now, write_json

API = "https://clinicaltrials.gov/api/v2/studies"
NCT = re.compile(r"NCT\d{8}")


def _download(nct):
    try:
        return json.loads(literature_http.read(f"{API}/{nct}", timeout=20))
    except (OSError, ValueError) as error:
        raise ValueError("Could not read the ClinicalTrials.gov record. Please try again.") from error


def _search(terms, *, posted_only=True):
    params = {"query.term": terms, "pageSize": 8,
              "fields": "NCTId,BriefTitle,OverallStatus,Phase,EnrollmentCount,Condition,InterventionName"}
    if posted_only:
        params["aggFilters"] = "results:with"
    query = urlencode(params)
    try:
        return json.loads(literature_http.read(f"{API}?{query}", timeout=20))
    except (OSError, ValueError) as error:
        raise ValueError("Could not search ClinicalTrials.gov. Please try again.") from error


def snapshot_name(nct):
    return f"{nct}.json"


def _arm_protocols(protocol):
    by_label = {}
    for arm in (protocol.get("armsInterventionsModule") or {}).get("armGroups", []) or []:
        label = " ".join((arm.get("label") or "").casefold().split())
        interventions = arm.get("interventionNames", [])
        if label:
            # A repeated label cannot reliably identify the results arm.
            valid = isinstance(interventions, list) and all(isinstance(name, str) and name.strip()
                                                            for name in interventions)
            by_label[label] = ({"type": arm.get("type"), "interventions": interventions}
                               if valid and label not in by_label else None)
    return by_label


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
            participant_counts = [(c["groupId"], c["value"]) for d in outcome.get("denoms", [])
                                  if d["units"].casefold() == "participants" for c in d["counts"]]
            counts = dict(participant_counts)
            by_title = {title: identifier for identifier, title in groups}
            labels = {" ".join(title.casefold().split()) for _, title in groups}
            identifiers = {identifier for identifier, _ in groups}
            for group in outcome.get("classes", []):
                for category in group["categories"]:
                    measurements = {m["groupId"]: m for m in category["measurements"]}
                    distinct_arms = (len(labels) == len(groups) == len(identifiers)
                                     and len(measurements) == len(category["measurements"])
                                     and measurements.keys() <= identifiers
                                     and len(counts) == len(participant_counts) and counts.keys() <= identifiers)
                    rows.append({"title": outcome["title"], "category": " · ".join(filter(None, (
                        group.get("title"), category.get("title")))), "type": outcome["type"],
                        "time": outcome["timeFrame"], "stat": outcome.get("paramType", ""),
                        "unit": outcome.get("unitOfMeasure", ""), "spread": outcome.get("dispersionType"),
                        "distinct_arms": distinct_arms, "groups": {
                            title: dict(measurements.get(identifier, {}), groupId=identifier, participants=counts.get(identifier))
                            for title, identifier in by_title.items()}})
        if not rows or not any(v.get("value") is not None for r in rows for v in r["groups"].values()):
            raise ValueError("The registry has no posted group results for this trial.")
        for row in rows:
            row["values"] = [row["groups"].get(arm, {}) for arm in arms]
            del row["groups"]
        nct = ident["nctId"]
        design = (protocol.get("designModule") or {}).get("designInfo") or {}
        return {"id": nct, "title": ident["briefTitle"], "arms": arms, "rows": rows,
                "url": f"https://clinicaltrials.gov/study/{nct}?tab=results",
                "posted": protocol["statusModule"].get("resultsFirstPostDateStruct", {}).get("date", ""),
                "imported": snapshot["imported"], "arm_protocols": _arm_protocols(protocol),
                "intervention_model": design.get("interventionModel")}
    except (TypeError, KeyError, AttributeError) as error:
        raise ValueError("The registry record lacks the expected trial groups or outcome fields.") from error


def find_trials(store, review_id, search=_search, terms=None):
    """Registered trials with posted results that match the review's search terms."""
    plan = review_plan.load(store, review_id)
    if terms is None:
        words = re.findall(r"[A-Za-z0-9-]{3,}", plan["terms"].replace(" AND ", " ").replace(" OR ", " "))
        terms = " ".join(word for word in words if word.upper() not in ("AND", "NOT"))[:300]
    return search_public(terms, search)


def search_public(terms, search=None, *, with_page=False):
    """Read public registry metadata without creating a review or saving a snapshot."""
    found = []
    response = (search or _search)(terms)
    if not isinstance(response, dict) or not isinstance(response.get("studies"), list):
        raise ValueError("ClinicalTrials.gov returned an unreadable search response. Please retry.")
    for study in response["studies"]:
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
    result = {"terms": terms, "trials": found}
    if with_page:
        total = response.get("totalCount", 0)
        result["empty_page"] = (not response["studies"] and response.get("nextPageToken") in (None, "")
                                and type(total) is int and total == 0)
    return result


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
