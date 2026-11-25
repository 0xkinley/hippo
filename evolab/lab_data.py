"""Review and confirm local lab measurements against an immutable design."""

import csv
import hashlib
import io
import math
import re
from collections import Counter, defaultdict
from pathlib import PurePosixPath
from unicodedata import normalize
from zipfile import BadZipFile, ZipFile

from . import data_policy, experiment_design, harmonize, virtual_mouse
from .spreadsheet import csv_cell as _spreadsheet_text
from .storage import VIRTUAL_MOUSE_STAMP

KINDS = ("continuous", "qpcr", "western")
DATA_KINDS = ("real", "synthetic")
KIT_FILE = re.compile(r"run-kit-([0-9a-f]{16})-(continuous|qpcr|western)(?: \([1-9]\d*\))?\.(?:csv|xlsx)")
MAX_BYTES = 8 * 1024 * 1024
MAX_FILES = 12
MAX_ROWS = 100_000
MAX_MEASUREMENTS = 200_000
MAX_COLUMNS = 128
MAX_EXPANDED_BYTES = 64 * 1024 * 1024
MISSING = {"", "na", "n/a", "nan", "null", "none", "missing", "-", "?"}
IDENTITY = ("animal_id", "group", "time_point", "sex", "cage", "block", "exclude_reason")
ASSAY = ("outcome", "target", "reference", "reference_name", "replicate")
LABELS = ("group", "time_point", "outcome")
NAMES = {"animal_id": "Animal ID", "group": "Group", "time_point": "Time point", "sex": "Sex",
         "cage": "Cage", "block": "Replication block", "exclude_reason": "Exclusion reason",
         "outcome": "Outcome", "target": "Target", "reference": "Reference", "reference_name": "Reference name",
         "replicate": "Technical replicate", "unit": "Units"}
ALIASES = {"animal_id": ("animal", "animal id", "subject id", "mouse id"),
           "time_point": ("visit", "time", "day", "assessment time"),
           "group": ("arm", "treatment group", "study group"),
           "outcome": ("measurement", "target name", "endpoint"),
           "reference_name": ("reference gene", "loading control", "control name"),
           "exclude_reason": ("exclusion reason",), "replicate": ("technical replicate", "well")}
CT_UNIT = re.compile(r"(?:raw )?(?:ct|cq|cp|top|cycles?|cycle (?:threshold|count|number)|threshold cycle|"
                     r"quantification cycle|crossing point|take[ -]?off point)(?: values?| cycles?)?")
TRANSFORMED_UNIT = re.compile(r"\b(?:ratios?|fold|log2?|normalized|normalised|of control|"
                              r"relative (?:expression|quantity|abundance)|(?:dd?|delta *(?:delta *)?)(?:ct|cq|cp))\b|[δ∆]")
DENSITOMETRY_UNIT = re.compile(r"\b(?:densitometry|density|intensity|arbitrary units?|"
                               r"band volume|au|a u|counts?|rfu|rlu|od|intden|rawintden)\b")


def describe(version):
    """Describe expected columns, outcomes and labels without opening a file."""
    design = version["design"]
    days = design["time_points"]
    if not days:
        raise ValueError("Lock a design that names its assessment times before importing measurements.")
    plan = {row["outcome"]: row for row in design.get("analysis_plan", [])}
    outcomes = {}
    for name in (design["primary_outcome"], *design.get("secondary_outcomes", [])):
        kind = design.get("assays", {}).get(name, "continuous")
        unit = {"qpcr": "Ct", "western": "densitometry"}.get(kind, "")
        if kind == "continuous" and virtual_mouse._scale(name) == "percentage_points":
            unit = "%"
        assessment = plan.get(name, {}).get("assessment_time")
        required_visits = [assessment] if kind != "continuous" and assessment in days else days
        outcomes[name] = {"kind": kind, "unit": unit, "time_points": required_visits}
    fields = {}
    for kind in KINDS:
        names = [name for name, meta in outcomes.items() if meta["kind"] == kind]
        if not names:
            continue
        needed = {"animal_id", "group", "time_point"}
        if kind == "continuous":
            columns = [*IDENTITY, "unit", *(f"outcome:{name}" for name in names),
                       *(f"unit:{name}" for name in names)]
        else:
            columns = [*IDENTITY, *ASSAY, "unit"]
            needed.update(("outcome", "target", "reference"))
        fields[kind] = [{"key": key, "label": _field_label(key, kind), "required": key in needed}
                        for key in columns]
    return {"fingerprint": version["fingerprint"], "groups": [arm["name"] for arm in design["arms"]],
            "time_points": days, "outcomes": outcomes, "n_per_group": design.get("n_per_group"),
            "reference_control": design.get("reference_control", ""), "sex": design.get("sex", ""), "fields": fields}


def sex_label(value):
    """Recognize an explicitly recorded individual sex without inferring missing values."""
    return {"m": "male", "male": "male", "f": "female", "female": "female"}.get(virtual_mouse._norm(value))


def _field_label(key, kind):
    if key.startswith("outcome:"):
        return key.split(":", 1)[1]
    if key.startswith("unit:"):
        return "Units for " + key.split(":", 1)[1]
    if key in ("target", "reference") and kind == "qpcr":
        return key.title() + " Ct"
    if key in ("target", "reference") and kind == "western":
        return key.title() + " densitometry"
    return NAMES[key]


def _template_header(key, fields):
    if key.startswith("outcome:"):
        label = key.split(":", 1)[1]
        reserved = {harmonize.normalized(f["key"]) for f in fields if not f["key"].startswith("outcome:")}
        normal = harmonize.normalized(label)
        if normal.startswith("outcome:") or normal in reserved | {"datakind"}:
            return "Outcome: " + label
        return label
    return key


def _template_columns(fields, kind):
    return [(field["key"], _template_header(field["key"], fields))
            for field in fields if field["key"] != "unit" or kind != "continuous"]


def templates(version, *, roster=None):
    """Create separate, value-free CSV templates for the locked measurements."""
    schema = describe(version)
    output = {}
    n = schema["n_per_group"] or 1
    for kind, fields in schema["fields"].items():
        stream = io.StringIO(newline="")
        writer = csv.writer(stream)
        columns = _template_columns(fields, kind)
        writer.writerow([_spreadsheet_text(header) for _, header in columns])
        outcomes = {name: meta for name, meta in schema["outcomes"].items() if meta["kind"] == kind}
        visits = [(day, "") for day in schema["time_points"]] if kind == "continuous" else [
            (day, name) for name, meta in outcomes.items() for day in meta["time_points"]]
        count = n * len(schema["groups"]) if roster is None else len(roster)
        if count * len(visits) * len(columns) <= 100_000:
            animals = roster if roster is not None else (
                (f"G{index:02d}-A{number:03d}" if schema["n_per_group"] else "", group)
                for index, group in enumerate(schema["groups"], 1) for number in range(1, n + 1))
            for animal, group in animals:
                for day, name in visits:
                    row = {"animal_id": animal, "group": group, "time_point": day, "outcome": name}
                    if kind == "continuous":
                        row.update({f"unit:{outcome}": meta["unit"] for outcome, meta in outcomes.items()})
                    else:
                        row["unit"] = outcomes[name]["unit"]
                    writer.writerow([_spreadsheet_text(row.get(key, "")) for key, _ in columns])
        output[kind] = stream.getvalue().encode("utf-8")
    return output


def _csv_table(data):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("Save the CSV as UTF-8 and upload it again.") from exc
    try:
        dialect = csv.Sniffer().sniff(text[:20_000], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text, newline=""), dialect, strict=True)
    return _table(((reader.line_num, row) for row in reader))


def _excel_table(data, sheet):
    from openpyxl import load_workbook
    from openpyxl.xml import DEFUSEDXML

    if not DEFUSEDXML:
        raise ValueError("Excel imports require the project's protected XML parser.")
    try:
        with ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > 2_000 or sum(entry.file_size for entry in entries) > MAX_EXPANDED_BYTES:
                raise ValueError("This Excel workbook expands beyond the supported limit. Save a smaller .xlsx or a CSV.")
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=False, keep_links=False)
        try:
            sheets = [sheet.title for sheet in workbook.worksheets if sheet.sheet_state == "visible"]
            if not sheets:
                raise ValueError("The Excel workbook has no visible measurement worksheet.")
            if sheet is not None and sheet not in sheets:
                raise ValueError("Choose a visible worksheet from this Excel workbook.")
            name = sheet or sheets[0]
            worksheet = workbook[name]
            if (worksheet.max_row or 0) > MAX_ROWS + 1 or (worksheet.max_column or 0) > MAX_COLUMNS:
                raise ValueError("The selected Excel worksheet exceeds the supported row or column limit.")
            return (*_table(_excel_rows(worksheet)), sheets, name)
        finally:
            workbook.close()
    except (BadZipFile, KeyError, OSError, SyntaxError, TypeError) as exc:
        raise ValueError("This .xlsx workbook could not be read. Save a fresh .xlsx or export to CSV.") from exc


def _excel_rows(worksheet):
    for number, cells in enumerate(worksheet.iter_rows(), 1):
        if any(cell.data_type in ("f", "e") for cell in cells):
            raise ValueError(f"Excel row {number} contains a formula or cell error. Upload the calculated values.")
        values = [str(cell.value) if cell.value is not None else "" for cell in cells]
        yield number, values


def _table(source):
    header = None
    rows = []
    for number, cells in source:
        if number > MAX_ROWS + 1 or len(cells) > MAX_COLUMNS:
            raise ValueError(f"Use at most {MAX_ROWS:,} rows and {MAX_COLUMNS} columns per measurement file.")
        cells = [cell.strip() for cell in cells]
        if not any(cells):
            continue
        if header is None:
            # Escaping source headers is reversible for this module's exported templates.
            header = [cell[1:] if cell.startswith("'") and _spreadsheet_text(cell[1:]) == cell else cell
                      for cell in cells]
            while header and not header[-1]:
                header.pop()
            if any(not cell or len(cell) > 500 for cell in header) or len(set(header)) != len(header):
                raise ValueError("Give every measurement column a distinct, nonempty header.")
        else:
            if any(cells[len(header):]) or any(len(cell) > 1000 for cell in cells):
                raise ValueError(f"Row {number} contains data beyond its header or has a cell longer than 1,000 characters.")
            rows.append((number, (cells + [""] * len(header))[:len(header)]))
    if header is None or not rows:
        raise ValueError("The file needs a header and at least one measurement row.")
    return header, rows


def _suggest(fields, header):
    mapping = {}
    for field in fields:
        key, label = field["key"], field["label"]
        template = _template_header(key, fields)
        options = (template, key, label, *ALIASES.get(key, ()))
        for option in options:
            matches = [option] if option in header else [
                column for column in header if harmonize.normalized(column) == harmonize.normalized(option)]
            if len(matches) == 1 and matches[0] not in mapping.values():
                mapping[key] = matches[0]
                break
    return mapping


def _mapping(payload, schema, kind, header):
    fields = schema["fields"][kind]
    template_columns = dict(_template_columns(fields, kind))
    suggested = template_columns if header == list(template_columns.values()) else _suggest(fields, header)
    if payload is None:
        return {"columns": suggested, "labels": {}, "units": {}}
    if not isinstance(payload, dict) or set(payload) - {"columns", "labels", "units"}:
        raise ValueError("Choose the source columns, optional labels and units for this file.")
    columns = payload.get("columns", suggested)
    labels, units = payload.get("labels", {}), payload.get("units", {})
    if not all(isinstance(part, dict) for part in (columns, labels, units)):
        raise ValueError("Column mappings, label mappings and units must be named fields.")
    keys = {field["key"] for field in fields}
    if any(key not in keys or (value is not None and not isinstance(value, str))
           for key, value in columns.items()):
        raise ValueError("Map each source column to a supported design field.")
    columns = {key: value for key, value in columns.items() if value}
    if set(columns.values()) - set(header) or len(set(columns.values())) != len(columns):
        raise ValueError("Select distinct, existing columns for the design fields.")
    sets = {"group": set(schema["groups"]), "time_point": set(schema["time_points"]),
            "outcome": {name for name, meta in schema["outcomes"].items() if meta["kind"] == kind}}
    if any(key not in LABELS or not isinstance(part, dict) or any(not isinstance(value, str) or value not in sets[key]
           for value in part.values()) for key, part in labels.items()):
        raise ValueError("Map source labels to the locked group, time point or outcome names.")
    if any(name not in sets["outcome"] or not isinstance(unit, str) or len(unit.strip()) > 80
           for name, unit in units.items()):
        raise ValueError("Enter short unit labels for the locked outcomes in this file.")
    return {"columns": columns, "labels": labels,
            "units": {name: unit.strip() for name, unit in units.items() if unit.strip()}}


def _issue(issues, severity, code, message, source=None, row=None):
    key = experiment_design._hash([severity, code, message, source])[:16]
    if key not in issues and len(issues) >= 100:
        key = "additional-" + severity
        code, message, source = ("additional_issues", "There are more issues of this type in the uploaded files.", None)
    entry = issues.setdefault(key, {"id": key, "severity": severity, "code": code, "message": message,
                                    "file": source, "count": 0, "sample_rows": []})
    entry["count"] += 1
    if row is not None and row not in entry["sample_rows"] and len(entry["sample_rows"]) < 5:
        entry["sample_rows"].append(row)


def _category(value, allowed, mapping):
    value = mapping.get(value, value)
    if value in allowed:
        return value
    return next((name for name in allowed if _spreadsheet_text(name) == value), None)


def _numeric(raw, field, issue):
    if raw.casefold() in MISSING:
        return None
    try:
        value = float(raw)
        if math.isfinite(value):
            return value
    except ValueError:
        pass
    issue("error", "invalid_number", f"{field} needs a finite number or a blank cell.")
    return None


def _check_assay_unit(kind, outcome, declared, issue):
    if not declared:
        return
    unit = re.sub(r"[\s_.()]+", " ", normalize("NFKC", declared).casefold()).strip()
    ct = CT_UNIT.fullmatch(unit)
    transformed = TRANSFORMED_UNIT.search(unit)
    if kind == "qpcr":
        if ct:
            return
        measurement = "raw target and reference Ct or Cq readings"
        incompatible = transformed or DENSITOMETRY_UNIT.search(unit) or "%" in unit or unit in {"percent", "percentage"}
    else:
        measurement = "separate target and loading-control band intensities on the same scale"
        incompatible = ct or transformed
        if not incompatible and DENSITOMETRY_UNIT.search(unit):
            return
    if incompatible:
        issue("error", "unexpected_unit", f"{outcome} requires {measurement}. The file or mapping says {declared!r}. "
              "Select the raw columns and confirm their units.")
    else:
        issue("warning", "unrecognized_assay_unit", f"Check that {declared!r} means {measurement} for {outcome}.")


def _measurement(identity, kind, outcome, cells, mapping, schema, issue):
    declared_unit = mapping["units"].get(outcome, "")
    cell_unit = cells.get("unit:" + outcome) or cells.get("unit", "")
    if declared_unit and cell_unit and declared_unit != cell_unit:
        issue("error", "unit_conflict", f"{outcome} has a unit that differs from its confirmed mapping.")
    declared_unit = declared_unit or cell_unit
    measure = {**identity, "outcome": outcome, "kind": kind, "unit": declared_unit}
    if kind == "continuous":
        value = _numeric(cells.get("outcome:" + outcome, ""), outcome, issue)
        if value is None:
            return None
        if schema["outcomes"][outcome]["unit"] == "%":
            if not 0 <= value <= 100:
                issue("error", "outside_percentage", f"{outcome} must be between 0 and 100 percent.")
            if declared_unit and declared_unit.casefold() not in {"%", "pct", "percent", "percentage"}:
                issue("error", "unexpected_unit", f"{outcome} must be expressed on the 0 to 100 percent scale.")
        return {**measure, "value": value}
    target = _numeric(cells.get("target", ""), f"{outcome} target", issue)
    reference = _numeric(cells.get("reference", ""), f"{outcome} reference", issue)
    if target is None or reference is None:
        if target is not None or reference is not None:
            issue("error", "incomplete_assay", f"Supply both raw measurements for {outcome} on the same row.")
        return None
    _check_assay_unit(kind, outcome, declared_unit, issue)
    if kind == "qpcr" and not (0 <= target <= 100 and 0 <= reference <= 100):
        issue("error", "invalid_ct", f"Enter raw Ct readings from 0 to 100 for {outcome}.")
    if kind == "western" and (target <= 0 or reference <= 0):
        issue("error", "invalid_densitometry", f"{outcome} target and loading-control intensities must both be positive.")
    return {**measure, "target": target, "reference": reference, "reference_name": cells.get("reference_name", ""),
            "replicate": cells.get("replicate", "")}


def _source_rows(source, header, table, schema, data_kind, issues, measurements, registry, kit=None):
    kind, mapping, filename = source["kind"], source["mapping"], source["filename"]
    names = [name for name, meta in schema["outcomes"].items() if meta["kind"] == kind]
    positions = {field: header.index(column) for field, column in mapping["columns"].items()}
    data_col = next((index for index, name in enumerate(header) if harmonize.normalized(name) == "datakind"), None)
    for field in schema["fields"][kind]:
        if field["required"] and field["key"] not in positions:
            _issue(issues, "error", "missing_column", "Map the " + field["label"] + " column.", filename)
    if kind == "continuous" and not any(key.startswith("outcome:") for key in positions):
        _issue(issues, "error", "missing_outcome_column", "Map at least one locked measurement column.", filename)
    for number, row in table:
        def issue(severity, code, message):
            _issue(issues, severity, code, message, filename, number)

        cells = {key: row[index] for key, index in positions.items()}
        mark = row[data_col].casefold() if data_col is not None else ""
        if mark and mark != data_kind:
            expected = "real" if data_kind == "real" else "synthetic"
            issue("error", "data_kind_mismatch", f"This upload is labelled {expected}. Fix the contradictory data_kind column.")
        if any(VIRTUAL_MOUSE_STAMP.casefold() in value.casefold() for value in row):
            issue("error", "virtual_input", "Virtual-mouse data belong in Simulate. Upload measured or explicitly synthetic lab data here.")
        animal = cells.get("animal_id", "")
        group_label = cells.get("group", "")
        if kit and kit["slots"] and kit["slots"].get(animal) != group_label:
            issue("error", "kit_assignment", "The animal ID and blinded group code must match the row assigned in the run kit.")
            continue
        group = _category(group_label, schema["groups"], kit["groups"] if kit else mapping["labels"].get("group", {}))
        time = _category(cells.get("time_point", ""), schema["time_points"], mapping["labels"].get("time_point", {}))
        if animal.casefold() in MISSING:
            issue("error", "missing_animal_id", "Every measurement row needs an animal ID.")
        if group is None:
            issue("error", "unknown_group", "Map each row to a group from the locked design.")
        if time is None:
            issue("error", "unknown_time", "Map each row to a time point from the locked design.")
        if animal.casefold() in MISSING or group is None or time is None:
            continue
        identity = {"animal_id": animal, "group": group, "time_point": time,
                    **{key: cells.get(key, "") for key in ("sex", "cage", "block", "exclude_reason")}}
        ledger = registry.setdefault(animal, {"group": group, "sex": set(), "block": set(), "time_points": set()})
        ledger["time_points"].add(time)
        if ledger["group"] != group:
            issue("error", "conflicting_group", "An animal ID appears in more than one group. Give each animal a unique ID.")
        for key in ("sex", "block"):
            value = identity[key]
            if value:
                ledger[key].add(value)
                if len(ledger[key]) > 1:
                    issue("error", "conflicting_" + key, f"An animal has conflicting {key} entries. Check its records.")
        if kind == "continuous":
            outcomes = [name for name in names if "outcome:" + name in positions]
        else:
            outcome = _category(cells.get("outcome", ""), names, mapping["labels"].get("outcome", {}))
            outcomes = [outcome] if outcome is not None else []
            if not outcomes:
                issue("error", "unknown_outcome", f"Map this row to a locked {kind} outcome.")
        for outcome in outcomes:
            measure = _measurement(identity, kind, outcome, cells, mapping, schema, issue)
            if measure is not None:
                measurements.append({**measure, "source_file": filename, "source_row": number})
                if len(measurements) > MAX_MEASUREMENTS:
                    raise ValueError(f"Use at most {MAX_MEASUREMENTS:,} measurements per confirmation.")
            elif time in schema["outcomes"][outcome]["time_points"]:
                issue("warning", "missing_measurement", f"Some planned {outcome} values are missing. Supply them or acknowledge the missing measurements.")


def _check_study(schema, rows, registry, issues, *, group_labels):
    groups = Counter(animal["group"] for animal in registry.values())
    expected_sex = sex_label(schema["sex"])
    if expected_sex and any(sex_label(sex) not in (None, expected_sex) for animal in registry.values() for sex in animal["sex"]):
        _issue(issues, "warning", "different_sex", f"Recorded sex differs from the locked {expected_sex} study population. "
               "Check the source data and document the deviation if it is correct.")
    for group in schema["groups"]:
        count = groups[group]
        label = group_labels.get(group, group)
        if not count:
            _issue(issues, "warning", "missing_group", f"No animal IDs were supplied for the locked group {label}.")
        elif schema["n_per_group"] and count < schema["n_per_group"]:
            _issue(issues, "warning", "below_planned", f"{label} has {count} animal IDs; the locked plan specifies {schema['n_per_group']}.")
    if len({groups[group] for group in schema["groups"]}) > 1:
        _issue(issues, "warning", "unbalanced_groups", "The uploaded groups have different numbers of animals.")
    by_outcome = defaultdict(list)
    by_visit = defaultdict(set)
    duplicates = defaultdict(list)
    for row in rows:
        key = row["animal_id"], row["outcome"], row["time_point"]
        duplicates[key].append(row)
        by_outcome[row["outcome"]].append(row)
        by_visit[row["animal_id"], row["outcome"]].add(row["time_point"])
    for (animal, outcome, visit), observations in duplicates.items():
        replicates = [row.get("replicate", "") for row in observations]
        if len(replicates) > 1 and ("" in replicates or len(set(replicates)) != len(replicates)):
            message = (f"{outcome} repeats an animal and time point ({animal}, {visit}). "
                       "Keep one continuous value or label each assay replicate uniquely.")
            for row in observations:
                _issue(issues, "error", "duplicate_measurement", message, row["source_file"], row["source_row"])
    for outcome, meta in schema["outcomes"].items():
        observed = by_outcome[outcome]
        if not observed:
            _issue(issues, "warning", "missing_outcome", f"No {outcome} values were supplied.")
            continue
        if any(set(meta["time_points"]) - by_visit[animal, outcome] for animal in registry):
            _issue(issues, "warning", "missing_visit", f"Some animals are missing a planned {outcome} visit.")
        units = {row["unit"] for row in observed}
        if "" in units:
            _issue(issues, "warning", "missing_unit", f"Some {outcome} values have no units. Enter the units or acknowledge the gap.")
        if len(units - {""}) > 1:
            _issue(issues, "error", "mixed_units", f"{outcome} uses different unit labels. Check and align the units in the source.")
        if meta["kind"] != "continuous":
            references = {row["reference_name"] for row in observed}
            if len(references - {""}) > 1:
                _issue(issues, "error", "mixed_references", f"{outcome} uses different assay references. Supply a consistent reference.")
            if "" in references:
                _issue(issues, "warning", "missing_reference", f"Some {outcome} rows lack a reference name.")


def _kit_file(schema, match, file, kit_lookup, issues):
    identifier, declared_kind = match.groups()
    kit = kit_lookup(identifier) if kit_lookup else None
    expected = dict(_template_columns(schema["fields"][file["kind"]], file["kind"]))
    filename = f"run-kit-{identifier}-{declared_kind}" + PurePosixPath(file["filename"]).suffix
    if not kit or kit["fingerprint"] != schema["fingerprint"] or filename not in kit["templates"]:
        message = "This run-kit file does not match a saved kit for the current locked design. Download the current template."
    elif file["kind"] != declared_kind or file["columns"] != list(expected.values()):
        message = "Keep the measurement type and column headers from the run-kit template."
    elif file["mapping"]["columns"] != expected or file["mapping"]["labels"]:
        message = "Use the run-kit template's original column and group mappings."
    else:
        file["run_kit_id"] = identifier
        return kit
    _issue(issues, "error", "kit_template", message, file["filename"])
    return None


def inspect(version, sources, data_kind, *, kit_lookup=None, identifiers=None, search_values=None):
    """Return a complete, replayable preview without touching storage."""
    if data_kind not in DATA_KINDS:
        raise ValueError("Choose whether the measurements are real or synthetic.")
    if not isinstance(sources, list) or not 1 <= len(sources) <= MAX_FILES or any(not isinstance(s, dict) for s in sources):
        raise ValueError(f"Choose 1 to {MAX_FILES} measurement files.")
    if any(not isinstance(source.get("data"), bytes) or not source["data"] for source in sources):
        raise ValueError("Every measurement file needs bytes to inspect.")
    if sum(len(source["data"]) for source in sources) > MAX_BYTES:
        raise ValueError("Upload at most 8 MiB of lab files per dataset.")
    schema = describe(version)
    files, rows, issues, registry, blind_labels = [], [], {}, {}, {}
    for source in sources:
        raw_name = source.get("filename")
        if not isinstance(raw_name, str) or not raw_name.strip() or len(raw_name) > 200:
            raise ValueError("Give each uploaded file a name of 1 to 200 characters.")
        filename = PurePosixPath(raw_name.replace("\\", "/")).name
        kind, data, sheet = source.get("kind"), source["data"], source.get("sheet")
        kit_match = KIT_FILE.fullmatch(filename)
        if kit_match and kind in (None, ""):
            kind = kit_match[2]
        if not isinstance(kind, str) or kind not in schema["fields"]:
            raise ValueError("Choose a measurement type present in the locked design.")
        if sheet is not None and not isinstance(sheet, str):
            raise ValueError("Choose an Excel worksheet by name.")
        if filename.casefold().startswith("simulated-"):
            _issue(issues, "error", "virtual_input", "Virtual-mouse exports belong in Simulate.", filename)
        suffix = PurePosixPath(filename).suffix.casefold()
        if suffix == ".xlsx":
            header, table, sheets, selected = _excel_table(data, sheet)
            if sheet is None and len(sheets) > 1:
                _issue(issues, "warning", "selected_sheet", f"Review the default worksheet {selected} or select another.", filename)
        elif suffix in {".csv", ".tsv"} and sheet is None:
            try:
                header, table = _csv_table(data)
            except csv.Error as exc:
                raise ValueError("The CSV rows or quotation marks could not be read.") from exc
            sheets, selected = [], None
        else:
            raise ValueError("Choose a .csv, .tsv, or .xlsx measurement file.")
        mapping = _mapping(source.get("mapping"), schema, kind, header)
        if search_values is not None:
            search_values.update(cell.strip() for _, row in table for cell in row if cell.strip())
        if identifiers is not None:
            # Include unmapped identifier columns as well as any column mapped to Animal ID.
            id_columns = [i for i, name in enumerate(header)
                          if name == mapping["columns"].get("animal_id") or
                          data_policy.identifier_column(name)]
            identifiers.update(row[i].strip() for _, row in table for i in id_columns if row[i].strip())
        file = {"filename": filename, "kind": kind, "sha256": hashlib.sha256(data).hexdigest(), "sheet": selected,
                "sheets": sheets, "columns": header, "mapping": mapping}
        kit = _kit_file(schema, kit_match, file, kit_lookup, issues) if kit_match else None
        if kit:
            blind_labels.update({group: code for code, group in kit["groups"].items()})
        if kit or not kit_match:
            _source_rows(file, header, table, schema, data_kind, issues, rows, registry, kit)
        files.append(file)
    kit_ids = {file.get("run_kit_id") for file in files}
    if len(kit_ids) > 1:
        _issue(issues, "error", "mixed_run_kit",
               "Upload measurements from one run kit at a time. Keep other measurement files in a separate upload.")
    if not rows:
        _issue(issues, "error", "no_measurements", "Supply at least one complete, numeric measurement from the locked design.")
    else:
        _check_study(schema, rows, registry, issues, group_labels=blind_labels)
    digest = experiment_design._hash({"fingerprint": version["fingerprint"], "data_kind": data_kind, "files": files})
    animals = {animal: {"group": meta["group"], **{key: sorted(meta[key]) for key in ("sex", "block", "time_points")}}
               for animal, meta in registry.items()}
    result = {"fingerprint": version["fingerprint"], "data_kind": data_kind, "digest": digest, "files": files,
              "row_count": len(rows), "rows": rows, "animals": animals,
              "issues": sorted(issues.values(), key=lambda item: item["severity"] != "error")}
    if len(kit_ids) == 1 and None not in kit_ids:
        result["run_kit_id"] = kit_ids.pop()
    return result


def confirm(version, sources, data_kind, digest, acknowledged, *, kit_lookup=None, identifiers=None, search_values=None):
    """Recheck the exact inputs of the preview before allowing a save."""
    dataset = inspect(version, sources, data_kind, kit_lookup=kit_lookup, identifiers=identifiers,
                      search_values=search_values)
    if dataset["digest"] != digest:
        raise ValueError("The design, file or mapping changed. Preview and review the upload again.")
    if any(issue["severity"] == "error" for issue in dataset["issues"]):
        raise ValueError("Fix the measurement errors before confirming this upload.")
    required = {issue["id"] for issue in dataset["issues"]}
    if not isinstance(acknowledged, list) or any(not isinstance(item, str) for item in acknowledged) or set(acknowledged) != required:
        raise ValueError("Acknowledge every warning in the reviewed upload before confirming.")
    return {**dataset, "acknowledged": sorted(required)}
