"""Describe what attached studies can contribute before asking for column confirmation."""

import re
from collections import defaultdict
from statistics import median

from . import datasources, harmonize, tabular

# Age columns in these specific public releases, checked against the UCI dictionaries.
AGE_YEARS = {1480: "V1", 55: "AGE", 42972: "age"}


def assess(store, ids, question, target=None):
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids) or len(set(ids)) != len(ids):
        raise ValueError("Choose distinct local datasets.")
    sources, schemas, groups = [], [], defaultdict(list)
    ages, age_by_source = [], []
    b12_shock = bool(re.search(r"b[ -]?12|cobalamin", question, re.I) and re.search(r"septic|sepsis", question, re.I))
    for i, identifier in enumerate(ids):
        header, rows, meta = tabular.load_table(store, identifier)
        source = meta.get("source") or {}
        entry = datasources.BY_ID.get(source.get("id"), {})
        outcome = (target if i == 0 else None) or entry.get("outcome") or source.get("default_target")
        meaning = harmonize._catalog_outcome({"source": source}, outcome)
        name = entry.get("name") or source.get("name") or meta["filename"]
        reason = f"The recorded outcome is {meaning}." if meaning else (
            f"Check the definition and coding of “{outcome}”." if outcome else "Choose the outcome column and check what it measures.")
        eligible = None
        if b12_shock and source.get("id") in {1480, 55, 42972, *datasources.HEART_SITES}:
            eligible = False
            reason += " The published variables do not record B12 exposure or identify septic shock."
        elif b12_shock:
            reason += " Confirm that the data identify septic shock and record B12 treatment or blood levels for the same patients."
        if meaning and eligible is not False:
            groups[meaning].append(identifier)
        schemas.append({"source": source, "fields": {c["name"]: c for c in tabular.describe(header, rows)}})
        sources.append({"id": identifier, "name": name, "rows": len(rows), "columns": header, "outcome": outcome,
                        "meaning": meaning, "eligible": eligible, "reason": reason, "url": source.get("url")})
        age_column = AGE_YEARS.get(source.get("id"))
        if age_column is None:
            explicit = [c for c in header if re.sub(r"[^a-z]", "", c.lower()) in {"ageyears", "ageinyears", "ageyrs"}]
            if len(explicit) == 1:
                age_column = explicit[0]
        if age_column in header:
            column = header.index(age_column)
            observed = [a for row in rows if isinstance(a := tabular.as_number(row[column]), float) and 0 <= a <= 125]
            if observed:
                age_by_source.append({"name": name, "column": age_column, "n": len(observed),
                                      "rows": len(rows), "median": median(observed)})
                ages.extend(observed)
    shared = []
    if len(schemas) > 1:
        primary = schemas[0]
        matches = [harmonize.matches(primary, s, sources[0]["outcome"], False) for s in schemas[1:]]
        for name, col in primary["fields"].items():
            if name == sources[0]["outcome"] or col["kind"] not in {"numeric", "category"}:
                continue
            if all(name in m and m[name] != source["outcome"] and schema["fields"][m[name]]["kind"] in {"numeric","category"}
                   for m, source, schema in zip(matches, sources[1:], schemas[1:])):
                shared.append(name)
    endpoints = {s["meaning"] for s in sources if s["meaning"]}
    unusable = bool(sources) and all(s["eligible"] is False for s in sources)
    if unusable:
        explanation = ("These files cannot estimate a B12 treatment effect in septic shock. That would require a septic-shock cohort "
                       "with B12 treatment, a comparison group, and outcomes over the same time period. A blood-level study answers a separate question.")
    elif len(endpoints) > 1:
        explanation = "These sources record different outcomes. Combine sources that measure the same event or choose another outcome present in each file."
    elif len(sources) > 1:
        explanation = ("The sources record " + next(iter(endpoints)) + ". " if len(groups) == 1 and sum(map(len, groups.values())) == len(sources) else "")
        explanation += "Review shared measurements, units and outcome labels. EvoLab trains on the development source and tests at each other source. A pooled follow-up can then hold out one source at a time."
    else:
        explanation = "Review the outcome and the measurements that were available before it happened."
    age_summary = None
    if len(sources) > 1 and len(age_by_source) == len(sources):
        age_summary = {"n": len(ages), "rows": sum(s["rows"] for s in sources), "median": median(ages), "sources": age_by_source}
    return {"sources": sources, "message": explanation, "unusable": unusable, "shared": shared, "age_summary": age_summary, "groups": [
        {"outcome": key, "ids": members} for key, members in groups.items() if 1 < len(members) < len(ids)]}
