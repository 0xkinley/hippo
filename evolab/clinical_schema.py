"""The structured case form and analysis settings for a locked chart review."""

import re

from .text_fields import text_field


BASE_FIELDS = (
    {"key": "record_code", "label": "Temporary duplicate-check code", "type": "record_code", "required": False,
     "role": "temporary", "description": "Use a study-only code. EvoLab checks it within this upload and then discards it."},
    {"key": "group", "label": "Study group", "type": "select", "options": ["exposed", "comparison"],
     "required": True, "role": "group", "description": "Apply the exposure and comparison definitions from Design."},
    {"key": "outcome_event", "label": "Primary outcome occurred", "type": "binary", "options": [0, 1],
     "required": False, "role": "outcome", "description": "Use 1 for yes or 0 for no if the locked window could be assessed. Leave unknown outcomes blank."},
    {"key": "age", "label": "Age at index", "type": "integer", "unit": "years", "min": 0, "max": 125,
     "required": False, "role": "characteristic", "description": "Ages of 90 or older are saved as 90+."},
    {"key": "index_date", "label": "Index date", "type": "date", "required": True, "role": "temporary",
     "description": "Day zero for this person. Enter YYYY-MM-DD. The exact date is discarded."},
    {"key": "followup_date", "label": "Last follow-up date", "type": "date", "required": False, "role": "temporary",
     "description": "Enter YYYY-MM-DD. EvoLab saves days since index."},
    {"key": "event_date", "label": "Outcome event date", "type": "date", "required": False, "role": "temporary",
     "description": "For recorded events only. Enter YYYY-MM-DD. EvoLab saves days since index."},
)
ROBUST_LOGISTIC_CHECK = "Agreement with robust logistic uncertainty (sensitivity analysis, not prespecified)"
MAX_FIELDS = 20
FIELD_KEYS = {field["key"] for field in BASE_FIELDS} | {"age_90_plus", "followup_days", "event_days", "data_kind"}
PRIVATE_KEY_PARTS = {
    "name", "names", "identifier", "identifiers", "id", "contact", "address",
    "phone", "email", "postcode", "zipcode", "mrn", "ssn", "birth", "birthday", "dob", "date", "timestamp", "notes",
    "surname", "forename", "initials", "zip", "passport", "mobile", "telephone",
}
PRIVATE_HEADERS = {
    "patientno", "patientnumber", "patientcode", "patientidentifier", "patientid", "hospitalno", "hospitalnumber",
    "hospitalid", "hospitalcode", "medicalrecordnumber", "medicalrecordno", "medicalrecordid", "medicalrecordcode",
    "identitynumber", "recordnumber", "recordno", "recordcode", "codenumber", "unitrecordnumber", "alternateidentifier",
    "fullname", "firstname", "lastname", "dateofbirth", "birthdate", "phonenumber", "mobilephone", "homeaddress",
    "emailaddress", "socialsecuritynumber", "postalcode", "nationalid", "patientinitials",
}
ALIASES = {"group": ("exposure group", "study arm"), "outcome_event": ("primary outcome", "outcome event"),
           "age": ("age at index (years)", "age years"), "followup_date": ("follow-up date",),
           "event_date": ("outcome date",)}
ANALYSIS_DEFAULTS = {"comparison_test": "auto", "paired_test": "paired_t", "adjust": True, "adjust_age": False,
                     "sampling": "cohort"}


def _slug(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[a-z][a-z0-9_]{0,39}", value))


def _private(value):
    return header_key(value) in PRIVATE_HEADERS or bool(set(re.findall(r"[a-z0-9]+", value.lower())) & PRIVATE_KEY_PARTS)


def _limit(raw, name):
    value = raw.get(name)
    if value is not None and (type(value) not in (int, float) or not -1e12 <= value <= 1e12):
        raise ValueError("Enter a finite number between −1 trillion and 1 trillion for each collection limit.")
    return value


def collection_fields(raw):
    if not isinstance(raw, list) or len(raw) > MAX_FIELDS:
        raise ValueError(f"List up to {MAX_FIELDS} additional structured case-form fields.")
    fields = []
    keys = set(FIELD_KEYS)
    labels = {header_key(field["label"]) for field in BASE_FIELDS}
    labels.update(header_key(key) for key in FIELD_KEYS)
    labels.update(header_key(label) for aliases in ALIASES.values() for label in aliases)
    pairs = {}
    for item in raw:
        if not isinstance(item, dict) or set(item) - {"key", "label", "type", "role", "unit", "minimum", "maximum", "pair"}:
            raise ValueError("Each additional case-form field needs a code, label, type and analysis role.")
        key = item.get("key")
        if not _slug(key) or key in keys or _private(key):
            raise ValueError("Use a unique lower-case field code with underscores. Patient identifiers, dates and notes are excluded.")
        label = text_field(item.get("label"), "Field label", 70, 1)
        label_key = header_key(label)
        if not label_key or label_key in labels or header_key(key) in labels or _private(label):
            raise ValueError("Use a unique measurement label. Patient identifiers, dates and notes are excluded.")
        role, value_type = item.get("role"), item.get("type")
        if role not in ("confounder", "baseline", "followup") or value_type not in ("number", "integer", "binary"):
            raise ValueError("Select a numeric or binary format and a confounder, baseline or follow-up role.")
        minimum, maximum = _limit(item, "minimum"), _limit(item, "maximum")
        if minimum is not None and maximum is not None and minimum > maximum:
            raise ValueError("The lower allowed value must be at or below the upper value.")
        unit = text_field(item.get("unit", ""), "Measurement unit", 30)
        if value_type == "binary":
            if role != "confounder" or minimum is not None or maximum is not None or unit:
                raise ValueError("Use binary fields for yes/no confounders, with no unit or limits.")
        if value_type == "integer" and any(value is not None and not float(value).is_integer() for value in (minimum, maximum)):
            raise ValueError("Whole-number fields need whole-number limits.")
        field = {"key": key, "label": label, "type": value_type, "role": role, "unit": unit,
                 "minimum": minimum, "maximum": maximum}
        if role in ("baseline", "followup"):
            pair = item.get("pair")
            if not _slug(pair) or role in pairs.setdefault(pair, {}):
                raise ValueError("Give each pair a code shared by one baseline field and one follow-up field.")
            pairs[pair][role] = (value_type, unit)
            field["pair"] = pair
        elif item.get("pair"):
            raise ValueError("Use pair codes only for baseline and follow-up measurements.")
        fields.append(field)
        keys.add(key)
        labels.update((label_key, header_key(key)))
    if any(set(pair) != {"baseline", "followup"} or pair["baseline"] != pair["followup"] for pair in pairs.values()):
        raise ValueError("Each paired measure needs one baseline and one follow-up field with the same format and unit.")
    return fields


def analysis_settings(raw):
    if not isinstance(raw, dict) or set(raw) - ANALYSIS_DEFAULTS.keys():
        raise ValueError("Choose supported clinical analysis settings.")
    settings = {**ANALYSIS_DEFAULTS, **raw}
    if settings["comparison_test"] not in ("auto", "chi_square", "fisher") or settings["paired_test"] not in ("paired_t", "wilcoxon"):
        raise ValueError("Choose a supported comparison and paired test.")
    if any(type(settings[key]) is not bool for key in ("adjust", "adjust_age")):
        raise ValueError("Set the confounder adjustment options to yes or no.")
    if settings["sampling"] not in ("cohort", "outcome_selected"):
        raise ValueError("Choose cohort or outcome-selected sampling.")
    return settings


def header_key(value):
    return re.sub(r"[^a-z0-9]+", "", value.lower())


def group_labels(protocol):
    return {"exposed": protocol.get("exposed_label") or protocol["exposure"],
            "comparison": protocol.get("comparison_label") or protocol["comparison"]}


def describe(version):
    protocol = version["protocol"]
    labels = group_labels(protocol)
    definitions = {"exposed": protocol["exposure"], "comparison": protocol["comparison"]}
    plan = analysis_settings(version.get("analysis_plan", {}))
    time_to_event = version.get("time_to_event", False)
    fields = [dict(field) for field in BASE_FIELDS]
    next(field for field in fields if field["key"] == "group")["description"] = (
        f"Exposed group ({labels['exposed']}) — {definitions['exposed']} "
        f"Comparison group ({labels['comparison']}) — {definitions['comparison']}")
    next(field for field in fields if field["key"] == "outcome_event")["description"] = (
        f"Use 1 for yes or 0 for no. Outcome — {protocol['outcome']} Window — {protocol['outcome_window']}")
    if plan["adjust_age"]:
        next(field for field in fields if field["key"] == "age")["role"] = "confounder"
    if time_to_event:
        next(field for field in fields if field["key"] == "followup_date")["required"] = True
        next(field for field in fields if field["key"] == "outcome_event")["description"] = (
            "Use 1 for an observed event or 0 for no event through the last follow-up. Leave unknown event status blank.")
        next(field for field in fields if field["key"] == "event_date")["description"] = (
            "Required when the primary outcome occurred. Enter YYYY-MM-DD. EvoLab saves days since index.")
    if plan["sampling"] == "outcome_selected":
        next(field for field in fields if field["key"] == "outcome_event")["required"] = True
    for field in version.get("collection_fields", []):
        fields.append({**field, "min": field["minimum"], "max": field["maximum"], "required": False,
                       "description": "Leave blank if the chart does not report the measurement."})
    return {"fields": fields, "group_labels": labels, "group_definitions": definitions,
            "outcome": protocol["outcome"], "outcome_window": protocol["outcome_window"],
            "study_period": {"start": protocol["study_start"], "end": protocol["study_end"]},
            "protocol_version": version["version"], "protocol_fingerprint": version["fingerprint"],
            "time_to_event": time_to_event, "analysis_plan": {**plan, "time_to_event": time_to_event}}
