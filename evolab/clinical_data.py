"""Review chart records in memory and persist only the structured, de-identified values."""

import base64
import binascii
import csv
import hashlib
import hmac
import io
import math
import random
import re
import secrets
from collections import Counter
from datetime import date, timedelta

from . import clinical_design, clinical_schema, experiment_design, lab_data, lifecycle
from .spreadsheet import csv_cell, literal_cell
from .storage import file_lock, read_json, utc_now, write_json


DEMO_STAMP = "SYNTHETIC – chart-review demonstration"
DATA_KINDS = ("real", "synthetic")
DATASET_ID = re.compile(r"[0-9a-f]{24}")
MAX_ISSUES = 250
MAX_PATIENTS = 25_000
PARSER_VERSION = 1
_PREVIEW_KEY = secrets.token_bytes(32)
_BINARY = {"0": 0, "no": 0, "false": 0, "1": 1, "yes": 1, "true": 1}
_AGE_LABEL = r"\b(?:age|aged|ages)\b\s*(?:at\s+index\s*)?(?:range\s*|is\s+)?(?:\(years\)\s*)?:?\s*"
_AGE_VALUE = r"[0-9]{1,3}(?![0-9]|\.[0-9])"
_AGE_BAND = rf"(?:{_AGE_VALUE}\s*[-–—]\s*{_AGE_VALUE}|{_AGE_VALUE}\s+to\s+{_AGE_VALUE}|between\s+{_AGE_VALUE}\s+and\s+{_AGE_VALUE})"
_YEAR_AGE = r"(?!\s*[-(]?\s*(?:mo|mos|months?|wk|wks|weeks?|d|days?|hr|hrs|hours?)\b)"
_AGE_BAND_PATTERN = re.compile(
    rf"(?:{_AGE_LABEL}(?:of\s+)?(?P<prefixed>{_AGE_BAND}){_YEAR_AGE}"
    rf"|\b(?P<suffixed>{_AGE_BAND})\s+years?\s+(?:old|of\s+age)\b"
    rf"|\b(?:adults|patients|participants)\s+(?P<participants>{_AGE_BAND})\s+years?\b"
    r"(?!\s+(?:after|before|since|following|of\s+follow-up)\b))", re.IGNORECASE,
)
_AGE_BOUNDS = re.compile(
    rf"{_AGE_LABEL}(?P<lower>>=|≥|>)\s*(?P<first>{_AGE_VALUE})(?:\s+years?)?\s+and\s+"
    rf"(?:{_AGE_LABEL})?(?P<upper><=|≤|<)\s*(?P<last>{_AGE_VALUE}){_YEAR_AGE}",
    re.IGNORECASE,
)


def _directory(store, project):
    return lifecycle.project_dir(store, project["id"]) / "clinical-data"


def _metadata(dataset):
    result = {key: dataset[key] for key in (
        "id", "fingerprint", "protocol_version", "data_kind", "row_count", "source", "created", "parent_id", "stamp", "flow",
    )}
    result["filename"] = dataset.get("filename")
    return result


def _verified_dataset(path, dataset_id):
    if not path.is_file():
        raise ValueError("Choose a saved chart-review dataset.")
    try:
        dataset = read_json(path)
        seal = experiment_design._hash({key: val for key, val in dataset.items() if key != "seal"})
        if dataset["seal"] != seal or dataset["id"] != dataset_id or dataset["row_count"] != len(dataset["rows"]):
            raise ValueError()
        return dataset
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise ValueError("A saved chart-review dataset failed its fingerprint check.") from error


def load_dataset(store, project, dataset_id, *, current=True):
    """Open a sealed snapshot for local statistical analysis. Routes should return only metadata."""
    version = clinical_design.locked_version(project)
    if not isinstance(dataset_id, str) or not DATASET_ID.fullmatch(dataset_id):
        raise ValueError("Choose a saved chart-review dataset.")
    dataset = _verified_dataset(_directory(store, project) / f"{dataset_id}.json", dataset_id)
    if current and dataset["fingerprint"] != version["fingerprint"]:
        raise ValueError("This dataset uses an earlier protocol. Validate records against the currently locked protocol.")
    return dataset


def state(store, project):
    if not clinical_design._verified(project)["versions"]:
        return {"available": False, "reason": "Lock the chart-review protocol in Design before collecting records.",
                "fingerprint": None, "protocol_version": None, "schema": None, "datasets": []}
    version = clinical_design.locked_version(project)
    datasets = []
    for path in _directory(store, project).glob("*.json"):
        if not DATASET_ID.fullmatch(path.stem):
            continue
        metadata = _metadata(_verified_dataset(path, path.stem))
        metadata["current"] = metadata["fingerprint"] == version["fingerprint"]
        datasets.append(metadata)
    datasets.sort(key=lambda item: (item["created"], item["id"]), reverse=True)
    return {"available": True, "reason": "", "fingerprint": version["fingerprint"], "protocol_version": version["version"],
            "schema": clinical_schema.describe(version), "datasets": datasets}


def _codebook(schema):
    yield ("Column", "Question or field label", "Type", "Required", "Units", "Minimum", "Maximum", "Choices", "Instructions")
    for field in schema["fields"]:
        options = field.get("options", [0, 1] if field["type"] == "binary" else [])
        yield (field["key"], field["label"], field["type"], "Yes" if field["required"] else "No",
               field.get("unit", ""), field.get("min"), field.get("max"), " | ".join(map(str, options)), field["description"])


def _csv(rows):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    for row in rows:
        writer.writerow(csv_cell(cell) for cell in row)
    return stream.getvalue().encode("utf-8")


def _workbook(columns, codebook):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    book = Workbook()
    records = book.active
    records.title = "Chart records"
    records.append(columns)
    guide = book.create_sheet("Codebook")
    for row in codebook:
        guide.append(row)
    for sheet in (records, guide):
        sheet.freeze_panes = "A2"
        for row in sheet.iter_rows():
            for cell in row:
                literal_cell(cell)
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="252733")
        for column in sheet.columns:
            width = max(len(str(cell.value or "")) for cell in column)
            sheet.column_dimensions[get_column_letter(column[0].column)].width = min(60, max(16, width + 3))
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


def template(store, project, format):
    """Export a blank form, its codebook or the questions for an independently configured form."""
    version = clinical_design.locked_version(project)
    schema = clinical_schema.describe(version)
    name = f"chart-review-v{schema['protocol_version']}"
    columns = [field["key"] for field in schema["fields"]]
    if format == "csv":
        return f"{name}-template.csv", "text/csv; charset=utf-8", _csv([columns])
    if format == "xlsx":
        return f"{name}-template.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", _workbook(columns, _codebook(schema))
    if format == "codebook":
        return f"{name}-codebook.csv", "text/csv; charset=utf-8", _csv(_codebook(schema))
    if format == "forms":
        notes = ["Google Forms question layout", "Use the locked definitions in Design and the field codes below as question titles.",
                 "Use demo data in Google Forms through this workflow. Use EvoLab's local form or spreadsheet for patient data.",
                 "Export Form responses as CSV or XLSX. EvoLab ignores columns outside the locked case form.", ""]
        for key, label, kind, required, unit, low, high, choices, instructions in list(_codebook(schema))[1:]:
            parts = [label, f"{kind}; required: {required.lower()}", instructions]
            if unit:
                parts.append(f"Units {unit}")
            if low is not None or high is not None:
                parts.append(f"Range {low if low is not None else 'open'} to {high if high is not None else 'open'}")
            if choices:
                parts.append(f"Choices {choices}")
            notes.append(f"{key} — " + " · ".join(parts))
        return f"{name}-form-layout.txt", "text/plain; charset=utf-8", ("\n".join(notes) + "\n").encode()
    if format in {"protocol", "chart-pull", "ethics"}:
        protocol = version["protocol"]
        titles = {"protocol": "Locked chart-review protocol", "chart-pull": "Chart-pull checklist",
                  "ethics": "DRAFT · Ethics review application"}
        fields = clinical_design.FIELDS if format == "protocol" else (
            ("inclusion", "exclusion", "study_start", "study_end", "exposure", "comparison", "outcome", "outcome_window")
            if format == "chart-pull" else ("inclusion", "study_start", "study_end", "exposure", "outcome", "ethics_status",
                                            "ethics_approval", "consent_status", "consent_waiver"))
        lines = [titles[format], project["question"], f"Version {version['version']} · {version['fingerprint']}", ""]
        if format == "chart-pull":
            lines += ["Check eligibility and deduplicate the chart pull. Record counts before import.",
                      "Use one record per patient and the locked case form. Reconcile dates and missing fields locally.", ""]
        if format == "ethics":
            lines += ["For investigator review. Requires approval before use as an application.",
                      "Complete the data access, retention, security and institutional requirements locally.", ""]
        lines += [f"{clinical_design.FIELDS[field]}\n{protocol[field] or 'To be documented'}\n" for field in fields]
        return f"{name}-{format}.txt", "text/plain; charset=utf-8", ("\n".join(lines) + "\n").encode()
    raise ValueError("Choose the CSV, Excel, codebook or Google Forms layout.")


def _file_records(payload):
    filename, data = payload.get("filename"), payload.get("data")
    if not isinstance(filename, str) or not filename.lower().endswith((".csv", ".xlsx")):
        raise ValueError("Select a CSV or .xlsx file. Export old Excel files to one of those formats first.")
    if not isinstance(data, str) or len(data) > (lab_data.MAX_BYTES + 2) // 3 * 4:
        raise ValueError("Choose a chart file under 8 MB.")
    try:
        contents = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ValueError("The file could not be decoded. Choose it again.") from error
    if len(contents) > lab_data.MAX_BYTES:
        raise ValueError("Choose a chart file under 8 MB.")
    try:
        if filename.lower().endswith(".csv"):
            headings, rows = lab_data._csv_table(contents)
        else:
            headings, rows, _, _ = lab_data._excel_table(contents, None)
    except (csv.Error, OverflowError, IndexError) as error:
        raise ValueError("The chart file could not be parsed. Export a clean CSV or .xlsx file.") from error
    return [(line, dict(zip(headings, cells))) for line, cells in rows], "file"


def _form_records(raw):
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_PATIENTS:
        raise ValueError(f"Enter between 1 and {MAX_PATIENTS:,} chart records.")
    if any(not isinstance(row, dict) or len(row) > lab_data.MAX_COLUMNS for row in raw):
        raise ValueError("Each chart record must use the fields in the case form.")
    return list(enumerate(raw, 1)), "form"


def _synthetic(schema):
    generator = random.Random(42251)
    start = date.fromisoformat(schema["study_period"]["start"])
    period = (date.fromisoformat(schema["study_period"]["end"]) - start).days
    records = []
    for i in range(200):
        group = "exposed" if i < 100 else "comparison"
        event = int(generator.random() < (0.35 if group == "exposed" else 0.25))
        index = start + timedelta(days=min(generator.randrange(120), period))
        followup = index + timedelta(days=min(generator.randint(7, 180), (date.max - index).days))
        outcome = index + timedelta(days=generator.randint(0, (followup - index).days)) if event else None
        row = {"record_code": f"demo-{i + 1}", "group": group, "outcome_event": event, "age": generator.randint(18, 98),
               "index_date": index.isoformat(), "followup_date": followup.isoformat(),
               "event_date": outcome.isoformat() if outcome else None}
        for field in schema["fields"]:
            if field["key"] in row:
                continue
            if field["type"] == "binary":
                value = generator.randrange(2)
            else:
                low, high = field["min"], field["max"]
                low = low if low is not None else min(0, high - 10) if high is not None else 0
                high = high if high is not None else max(low + 10, 100)
                value = generator.randint(math.ceil(low), math.floor(high)) if field["type"] == "integer" else generator.uniform(low, high)
            row[field["key"]] = value
        records.append(row)
    return list(enumerate(records, 1)), "demo"


def _input(payload, schema):
    sources = ["records" in payload, "filename" in payload or "data" in payload, "demo" in payload]
    if sum(sources) != 1:
        raise ValueError("Choose one input: the case form, a file, or the synthetic demonstration.")
    if sources[0]:
        return _form_records(payload["records"])
    if sources[1]:
        return _file_records(payload)
    if payload["demo"] is not True or payload.get("data_kind") != "synthetic" or payload.get("append_to"):
        raise ValueError("The demonstration creates a separate labelled synthetic dataset.")
    return _synthetic(schema)


def _lookup(schema):
    headers = {}
    for field in schema["fields"]:
        key = field["key"]
        for heading in (key, field["label"], *clinical_schema.ALIASES.get(key, ())):
            header = clinical_schema.header_key(heading)
            previous = headers.setdefault(header, key)
            if previous != key:
                raise ValueError("Two case-form columns use the same name. Choose distinct labels in Design.")
    return headers


def _number(value, field):
    try:
        if type(value) not in (str, float, int):
            raise ValueError()
        number = float(value)
    except (ValueError, OverflowError) as error:
        raise ValueError("Enter a number in the field's stated unit.") from error
    if not math.isfinite(number) or not -1e12 <= number <= 1e12:
        raise ValueError("Enter a finite number between −1 trillion and 1 trillion.")
    if field["type"] == "integer" and not number.is_integer():
        raise ValueError("Enter a whole number.")
    low, high = field.get("min"), field.get("max")
    if low is not None and number < low:
        raise ValueError(f"Enter a value at or above {low:g}.")
    if high is not None and number > high:
        raise ValueError(f"Enter a value at or below {high:g}.")
    return int(number) if field["type"] == "integer" else number


def _date(value):
    try:
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?: 00:00:00)?", value):
            return date.fromisoformat(value[:10])
        if match := re.fullmatch(r"([0-9]{1,2})/([0-9]{1,2})/([0-9]{4})", value):
            first, second, year = map(int, match.groups())
            if first > 12 or second > 12 or first == second:
                return date(year, min(first, second), max(first, second))
    except (TypeError, ValueError):
        pass
    raise ValueError("Enter an unambiguous date as YYYY-MM-DD.")


def _field_value(value, field, schema):
    kind = field["type"]
    if kind == "record_code":
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value):
            raise ValueError("Use only letters, numbers, hyphens or underscores in the temporary study code.")
        return value.casefold()
    if kind == "select":
        value = " ".join(str(value).split()).casefold()
        if value in field["options"]:
            return value
        matches = {key for choices in (schema["group_labels"], schema.get("group_definitions", {}))
                   for key, label in choices.items() if value == " ".join(label.split()).casefold()}
        if len(matches) == 1:
            return matches.pop()
        raise ValueError("Choose exposed or comparison as defined in the locked protocol.")
    if kind == "binary":
        if type(value) is float and value in (0.0, 1.0):
            return int(value)
        if (parsed := _BINARY.get(str(value).casefold())) is not None:
            return parsed
        raise ValueError("Enter 1 for yes or 0 for no.")
    if kind == "date":
        return _date(value)
    if field["key"] == "age" and value == "90+":
        return 90
    return _number(value, field)


def _inclusion_age_range(criteria):
    """Read explicit, unambiguous ranges in whole years from eligibility text."""
    ranges = set()
    for statement in re.split(r"[;\n]+|(?<=[.!?])\s+", criteria):
        bands = list(_AGE_BAND_PATTERN.finditer(statement))
        bounds = list(_AGE_BOUNDS.finditer(statement))
        if (bands or bounds) and re.search(r"\b(?:or|except|unless|exclude[ds]?|not)\b", statement, re.IGNORECASE):
            return None
        for match in bands:
            band = match.group("prefixed") or match.group("suffixed") or match.group("participants")
            first, last = map(int, re.findall(r"[0-9]+", band))
            ranges.add((first, last))
        for match in bounds:
            ranges.add((int(match["first"]) + (match["lower"] == ">"), int(match["last"]) - (match["upper"] == "<")))
    if len(ranges) == 1:
        first, last = ranges.pop()
        if 0 <= first <= last <= 125:
            return first, last
    return None


def _date_order(values, study_start, study_end, time_to_event, issue):
    index, followup, event = (values[key] for key in ("index_date", "followup_date", "event_date"))
    if index:
        if not study_start <= index <= study_end:
            issue("index_date", "study_period", "The index date falls outside the locked study period.")
        if followup and followup < index:
            issue("followup_date", "date_order", "Follow-up must be on or after the index date.")
        if event and event < index:
            issue("event_date", "date_order", "The event must be on or after the index date.")
    if event and followup and event > followup:
        issue("event_date", "date_order", "The event must be on or before the last follow-up.")
    if event and values["outcome_event"] != 1:
        issue("event_date", "event_status", "Clear the event date or correct the primary outcome status.")
    if time_to_event and values["outcome_event"] == 1 and not event:
        issue("event_date", "missing", "Time-to-event analysis needs an event date for each observed event.")


def _normalized(values):
    age, index = values["age"], values["index_date"]
    result = {key: value for key, value in values.items() if key not in ("record_code", "index_date", "event_date", "followup_date")}
    result["age"] = min(age, 90) if age is not None else None
    result["age_90_plus"] = age >= 90 if age is not None else None
    for original, relative in (("followup_date", "followup_days"), ("event_date", "event_days")):
        result[relative] = (values[original] - index).days if index and values[original] else None
    return result


def _validate(records, schema, prior, protocol):
    lookup = _lookup(schema)
    study_start = date.fromisoformat(protocol["study_start"])
    study_end = date.fromisoformat(protocol["study_end"])
    today = date.today()
    age_range = _inclusion_age_range(protocol["inclusion"])
    issues, codes, dropped, missing, rows = {"error": [], "warning": []}, {}, set(), Counter(), []
    duplicates, counts = 0, Counter()
    seen = {tuple(sorted(row.items())) for row in prior}
    for number, record in records:
        before = counts["error"]

        def issue(field, code, message, severity="error"):
            counts[severity] += 1
            if len(issues[severity]) < MAX_ISSUES:
                issues[severity].append({"row": number, "field": field, "code": code, "message": message, "severity": severity})

        mapped, values = {}, {}
        for key, value in record.items():
            field = lookup.get(clinical_schema.header_key(key))
            if not field:
                dropped.add(key)
                continue
            if field in mapped:
                issue(field, "duplicate_column", "Keep only one input column for this field.")
                continue
            mapped[field] = value.strip() if isinstance(value, str) else value
        for field in schema["fields"]:
            key = field["key"]
            value = mapped.get(key)
            values[key] = None
            if value is None or isinstance(value, str) and value.casefold() in lab_data.MISSING:
                if field["required"]:
                    issue(key, "missing", f"Enter {field['label'].lower()}.")
                elif field["role"] != "temporary":
                    missing[key] += 1
                continue
            try:
                values[key] = _field_value(value, field, schema)
            except ValueError as error:
                issue(key, "invalid", str(error))
        _date_order(values, study_start, study_end, schema["time_to_event"], issue)
        for key in ("index_date", "followup_date", "event_date"):
            parsed = values[key]
            if not parsed:
                continue
            if parsed > today:
                issue(key, "future_date", "This date is after today. Check the day, month and year.", "warning")
            if parsed > study_end:
                issue(key, "after_study_end", "This date is after the locked study end. Check the date and follow-up window.", "warning")
        age = values["age"]
        if age_range and age is not None:
            if age > age_range[1] or (age < age_range[0] and mapped.get("age") != "90+"):
                issue("age", "age_eligibility", "Age at index falls outside the protocol’s inclusion range. Check the age and eligibility.", "warning")
        if code := values["record_code"]:
            first = codes.setdefault(code, number)
            if first != number:
                duplicates += 1
                issue("record_code", "duplicate_code", f"This temporary code also appears on row {first}. Keep one record per person.")
        if counts["error"] != before:
            continue
        row = _normalized(values)
        signature = tuple(sorted(row.items()))
        if signature in seen:
            duplicates += 1
            issue(None, "possible_duplicate", "This row matches another row after de-identification. Check that they are different people.", "warning")
        seen.add(signature)
        rows.append(row)
    return rows, (issues["error"] + issues["warning"])[:MAX_ISSUES], counts, len(dropped), dict(missing), duplicates


def _prepare(store, project, payload):
    version = clinical_design.locked_version(project)
    if payload.get("fingerprint") != version["fingerprint"]:
        raise ValueError("The locked protocol changed. Reopen the case form before validating records.")
    kind = payload.get("data_kind")
    if kind not in DATA_KINDS:
        raise ValueError("Choose whether these are real chart records or synthetic demo data.")
    schema = clinical_schema.describe(version)
    raw, source = _input(payload, schema)
    parent_id = payload.get("append_to")
    prior = []
    if parent_id is not None:
        parent = load_dataset(store, project, parent_id)
        if parent["data_kind"] != kind:
            raise ValueError("Real and synthetic records must be saved in separate datasets.")
        prior = parent["rows"]
    if len(raw) + len(prior) > MAX_PATIENTS:
        raise ValueError(f"Use at most {MAX_PATIENTS:,} chart records per dataset.")
    rows, issues, counts, dropped, missing, duplicates = _validate(raw, schema, prior, version["protocol"])
    notices = [f"EvoLab will discard {dropped} column{'s' if dropped != 1 else ''} outside the locked form."] if dropped else []
    chosen = {"project": project["id"], "fingerprint": version["fingerprint"], "data_kind": kind,
              "source": source, "flow": {"submitted": len(raw) + len(prior), "included": len(rows) + len(prior),
                                          "excluded": len(raw) - len(rows), "duplicates": duplicates},
              "parent_id": parent_id, "rows": [*prior, *rows], "parser_version": PARSER_VERSION}
    if source == "file":
        filename = lifecycle.text_field(payload.get("display_filename", ""), "Saved filename", 160)
        if any(mark in filename for mark in ("/", "\\")):
            raise ValueError("Enter a filename without a folder path.")
        if filename:
            chosen["filename"] = filename
    # The token is transient and keyed. It binds the exact input and parent without persisting a digest of identifiers.
    preview_hash = experiment_design._hash({**chosen, "raw": raw, "file": payload.get("data"), "upload_filename": payload.get("filename")})
    token = hmac.new(_PREVIEW_KEY, preview_hash.encode(), hashlib.sha256).hexdigest()
    review = {"fingerprint": version["fingerprint"], "data_kind": kind, "row_count": len(rows),
              "total_row_count": len(rows) + len(prior), "issues": issues,
              "issue_count": sum(counts.values()), "error_count": counts["error"], "warning_count": counts["warning"],
              "can_save": bool(rows) and not counts["error"], "warnings_require_ack": bool(counts["warning"]),
              "preview_token": token, "notices": notices, "missing": missing, "dropped_columns": dropped,
              "age_90_plus": sum(row["age_90_plus"] is True for row in rows), "source": source,
              "stamp": DEMO_STAMP if kind == "synthetic" else ""}
    return review, chosen, schema


def preview(store, project, payload):
    """Return a fix list and anonymization counts without writing records or returning values."""
    return _prepare(store, project, payload)[0]


def confirm(store, project_id, payload):
    """Require a matching completed preview and write a new sealed de-identified snapshot."""
    folder = lifecycle.project_dir(store, project_id)
    with file_lock(folder / "project.lock", blocking=True):
        project = lifecycle.load(store, project_id)
        review, snapshot, schema = _prepare(store, project, payload)
        token = payload.get("preview_token")
        if not isinstance(token, str) or not hmac.compare_digest(token, review["preview_token"]):
            raise ValueError("Validate this exact input again before saving it.")
        if not review["can_save"]:
            raise ValueError("Fix the listed validation errors before saving.")
        if review["warnings_require_ack"] and payload.get("acknowledge_warnings") is not True:
            if review["warning_count"] == snapshot["flow"]["duplicates"]:
                raise ValueError("Check the possible duplicate rows and confirm that they are different people.")
            raise ValueError("Review and acknowledge the validation warnings before saving.")
        identifier = experiment_design._hash(snapshot)[:24]
        path = _directory(store, project) / f"{identifier}.json"
        if path.exists():
            return _metadata(_verified_dataset(path, identifier))
        dataset = {**snapshot, "schema": schema, "id": identifier, "row_count": len(snapshot["rows"]),
                   "protocol_version": schema["protocol_version"], "stamp": review["stamp"], "created": utc_now()}
        write_json(path, {**dataset, "seal": experiment_design._hash(dataset)})
        return _metadata(dataset)
