"""Local, deterministic documents and worksheets for a locked animal study."""

import csv
import hashlib
import io
import math
import random
import re
import struct
import textwrap
from datetime import date, datetime, timedelta, timezone
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from . import experiment_design, lab_data, virtual_mouse
from .spreadsheet import csv_cell, literal_cell

_DOC_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_WORD_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
_PACK_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
_PACK_CONTENT = "http://schemas.openxmlformats.org/package/2006/content-types"
_ZIP_DATE = (1980, 1, 1, 0, 0, 0)
_SIMPLE_ALLOCATIONS = {
    "balanced random allocation",
    "balanced randomisation",
    "computer-generated random allocation",
    "computer-generated randomisation",
    "computer-generated simple randomisation",
    "randomly allocate animals to groups",
    "randomly allocate animals to groups in equal numbers",
    "randomly allocate animals to groups using a computer-generated sequence",
    "randomly assign animals to groups in equal numbers",
    "randomly assign animals to equally sized groups",
    "randomise animals into equally sized groups",
    "simple random allocation",
    "simple randomisation",
    "use a computer-generated allocation sequence before exposure",
    "use a computer-generated random allocation sequence",
    "use computer-generated randomisation",
}


def allocations(version, seed):
    """Assign anonymous slots in equal numbers to individually allocated groups."""
    from .lab_analysis import animal_level_supported

    design = version["design"]
    n = design.get("n_per_group")
    groups = [arm["name"] for arm in design["arms"]]
    if type(seed) is not int:
        raise ValueError("Generate and save an allocation seed before assigning slots.")
    if type(n) is not int or n < 1:
        raise ValueError("Lock a planned sample size per group before generating an allocation.")
    if n * len(groups) > lab_data.MAX_ROWS:
        raise ValueError("This design has too many animal slots for a single run-kit worksheet.")
    if not animal_level_supported(design) or design.get("strategy") == "replication":
        raise ValueError("This design needs allocation by its locked blocks, strata, pairs or experimental units. "
                         "Provide the allocation roster using that procedure.")
    procedure = virtual_mouse._norm(design.get("randomisation")).removesuffix(".")
    procedure = procedure.replace("randomiz", "randomis").replace("computer generated", "computer-generated")
    if procedure not in _SIMPLE_ALLOCATIONS:
        raise ValueError("The kit needs an explicit simple computer-generated allocation procedure in the locked design. "
                         "Follow the locked method outside the kit if it requires a different allocation.")
    rng = random.Random(seed)
    codes = dict(zip(groups, ("B" + f"{code:06X}" for code in rng.sample(range(1 << 24), len(groups)))))
    assigned = groups * n
    rng.shuffle(assigned)
    return [{"animal_id": f"A{index:04d}", "group": group, "code": codes[group]}
            for index, group in enumerate(assigned, 1)]


def group_aliases(version, seed):
    try:
        return {row["code"]: row["group"] for row in allocations(version, seed)}
    except ValueError:
        return {}


def _csv(rows):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    for row in rows:
        writer.writerow(csv_cell(cell) for cell in row)
    return stream.getvalue().encode("utf-8")


def _archive(parts):
    stream = io.BytesIO()
    with ZipFile(stream, "w") as archive:
        for name, content in parts:
            archive.writestr(ZipInfo(name, _ZIP_DATE), content, compress_type=ZIP_DEFLATED)
    return stream.getvalue()


def _sheet(title, rows, *, formulas=None, notes=()):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    book = Workbook()
    sheet = book.active
    sheet.title = title
    sheet.freeze_panes = "A2"
    for index, row in enumerate(rows, 1):
        sheet.append(row)
        for cell in sheet[index]:
            literal_cell(cell)
    for position, formula in (formulas or {}).items():
        sheet[position] = formula
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill(patternType="solid", fgColor="252733")
        cell.alignment = Alignment(wrap_text=True, vertical="center")
        sheet.column_dimensions[cell.column_letter].width = max(15, min(38, len(str(cell.value)) + 3))
    sheet.row_dimensions[1].height = 28
    sheet.auto_filter.ref = sheet.dimensions
    if notes:
        guide = book.create_sheet("Instructions")
        guide.column_dimensions["A"].width = 92
        for index, text in enumerate(notes, 1):
            cell = guide.cell(index, 1, text)
            literal_cell(cell)
            cell.alignment = Alignment(wrap_text=True, vertical="center")
            guide.row_dimensions[index].height = max(24, 16 * len(textwrap.wrap(text, 84)))
    stream = io.BytesIO()
    book.properties.creator = "hippo"
    book.properties.created = datetime(1980, 1, 1)
    book.save(stream)
    with ZipFile(stream) as source:
        parts = []
        for name in source.namelist():
            data = source.read(name)
            if name == "docProps/core.xml":
                data = re.sub(rb"(<dcterms:modified\b[^>]*>)[^<]*(</dcterms:modified>)",
                              rb"\g<1>1980-01-01T00:00:00Z\g<2>", data)
            parts.append((name, data))
        return _archive(parts)


def template_filename(kit_id, kind, suffix):
    return f"run-kit-{kit_id}-{kind}.{suffix}"


def _templates(version, kit_id, seed):
    notes = []
    try:
        slots = allocations(version, seed)
    except ValueError as error:
        slots = []
        notes.append(str(error))
    roster = [(row["animal_id"], row["code"]) for row in slots]
    files = {}
    for kind, data in lab_data.templates(version, roster=roster).items():
        rows = list(csv.reader(io.StringIO(data.decode("utf-8"))))
        if slots and len(rows) == 1:
            notes.append(f"The {kind} template has headers only because its planned rows exceed the template limit.")
        files[template_filename(kit_id, kind, "csv")] = data
        files[template_filename(kit_id, kind, "xlsx")] = _sheet("Measurements", rows)
    return {
        "summary": "The CSV and Excel templates use the locked outcomes, measurement methods and visit columns. "
                   "Keep the filename and the assigned slot and group codes when recording measurements.",
        "notes": notes,
    }, files


def _randomise(version, seed):
    slots = allocations(version, seed)
    blinded = _csv([("animal_id", "group"),
                    *((row["animal_id"], row["code"]) for row in slots)])
    key = _csv([("animal_id", "blind_code", "locked_group", "allocation_seed"),
                *((row["animal_id"], row["code"], row["group"], seed) for row in slots)])
    return {
        "summary": f"Allocated {len(slots)} planned animal slots using the saved seed.",
        "notes": ["Keep the allocation key with the person assigning animals. Use the blinded codes for recording."],
    }, {"blinded-allocation.csv": blinded, "restricted-allocation-key.csv": key}


def _day_date(start, day):
    if start is None or day is None or not math.isfinite(day) or day != int(day):
        return None
    try:
        result = start + timedelta(days=int(day))
        return result if result < date.max else None
    except OverflowError:
        return None


def _ical_text(text):
    return str(text).replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "").replace(",", "\\,").replace(";", "\\;")


def _ical_line(value):
    # RFC 5545 folds at 75 octets without breaking a UTF-8 character.
    line = b""
    segments = []
    for char in value:
        encoded = char.encode("utf-8")
        if len(line) + len(encoded) > 75:
            segments.append(line)
            line = b" "
        line += encoded
    return b"\r\n".join([*segments, line])


def _calendar(kit_id, version, visits):
    locked_at = datetime.fromisoformat(version["locked_at"].replace("Z", "+00:00"))
    if locked_at.tzinfo:
        locked_at = locked_at.astimezone(timezone.utc)
    stamp = locked_at.strftime("%Y%m%dT%H%M%SZ")
    calendar = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//hippo//Run kit//EN", "CALSCALE:GREGORIAN"]
    for index, (day, title, detail) in enumerate(visits, 1):
        uid = hashlib.sha256(f"{kit_id}\0{title}\0{day}\0{index}".encode()).hexdigest()
        calendar.extend(["BEGIN:VEVENT", f"UID:{uid}@evolab.local", f"DTSTAMP:{stamp}",
                         f"DTSTART;VALUE=DATE:{day.strftime('%Y%m%d')}",
                         f"DTEND;VALUE=DATE:{(day + timedelta(days=1)).strftime('%Y%m%d')}",
                         "SUMMARY:" + _ical_text(title), "DESCRIPTION:" + _ical_text(detail), "END:VEVENT"])
    return b"\r\n".join([*(_ical_line(line) for line in calendar), b"END:VCALENDAR", b""])


def _procedure_days(schedule):
    text = re.sub(r",?\s+and\s+", ", ", schedule.casefold().strip().rstrip("."))
    explicit = re.fullmatch(r"(?:on )?days? (\d+(?:\.\d+)?(?:\s*,\s*\d+(?:\.\d+)?)*)", text)
    one = re.fullmatch(r"(?:one|single) (?:dose|injection|administration) on day (\d+(?:\.\d+)?)", text)
    matched = explicit or one
    return [float(part) for part in matched[1].split(",")] if matched else []


def _schedule(version, kit_id, start_date):
    start = date.fromisoformat(start_date) if start_date else None
    design = version["design"]
    assessments = []
    pending = []
    outcomes = lab_data.describe(version)["outcomes"] if design["time_points"] else {}
    for label in design["time_points"]:
        day = _day_date(start, virtual_mouse._day(label))
        planned = ", ".join(outcome for outcome, schema in outcomes.items() if label in schema["time_points"])
        if day:
            assessments.append((day, label, planned))
        else:
            pending.append((label, planned))
    assessments.sort(key=lambda item: item[0])
    schedule = [("Date", "Locked assessment visit", "Status", "Planned outcomes"),
                *((day.isoformat(), label, "Planned", planned) for day, label, planned in assessments),
                *(("", label, "Date needs review", planned) for label, planned in pending)]
    files = {"assessment-schedule.csv": _csv(schedule)}
    if assessments:
        files["assessment-calendar.ics"] = _calendar(kit_id, version, assessments)
    procedures = []
    for arm in design["arms"]:
        wording = arm.get("schedule", "")
        days = [_day_date(start, value) for value in _procedure_days(wording)]
        if days and all(days) and len(set(days)) == len(days):
            procedures.extend((day.isoformat(), arm["name"], wording, "Planned") for day in days)
        elif wording or arm.get("intervention") or arm.get("coexposure"):
            procedures.append(("", arm["name"], wording, "Confirm procedure dates"))
    if procedures:
        procedures.sort(key=lambda row: (not row[0], row[0]))
        files["restricted-procedure-schedule.csv"] = _csv([("Date", "Locked group", "Protocol wording", "Status"),
                                                          *procedures])
        dated_procedures = [(date.fromisoformat(day), f"Locked procedure · {name}", wording)
                            for day, name, wording, _ in procedures if day]
        if dated_procedures:
            files["restricted-procedure-calendar.ics"] = _calendar(kit_id, version, dated_procedures)
    notes = []
    if pending:
        notes.append("Some visit labels need dates confirmed in the assessment schedule.")
    if any(not row[0] for row in procedures):
        notes.append("Confirm procedure timing from the locked wording before adding those dates to your calendar.")
    if not start:
        notes.append("Choose a start date to export calendar events.")
    if not design["time_points"]:
        notes.append("The design has no locked assessment visits.")
    preview = [f"{day.isoformat()} · {label}" for day, label, _ in assessments]
    preview.extend(f"Date needs review · {label}" for label, _ in pending)
    return {"summary": f"Scheduled {len(assessments)} assessment visits from the locked design.",
            "notes": notes, "preview": "\n".join(preview)}, files


def _dose(version, seed):
    slots = allocations(version, seed)
    arms = {arm["name"]: arm for arm in version["design"]["arms"]}
    rows = [("Animal slot", "Blind code", "Locked group", "Intervention", "Weight on treatment day (g)",
             "Locked dose per administration (mg/kg)", "Calculated amount per administration (mg)", "Dose status")]
    formulas = {}
    missing = set()
    for index, slot in enumerate(slots, 2):
        arm = arms[slot["group"]]
        dose = arm.get("dose_mg_kg")
        status = "Enter measured weight in grams"
        if type(dose) not in (int, float) or dose < 0 or not math.isfinite(dose):
            dose = None
            status = ("Only cumulative dose is locked" if arm.get("cumulative_dose_mg_kg") is not None else
                      "No per-administration dose is recorded")
            missing.add(slot["group"])
        else:
            formulas[f"G{index}"] = f'=IF(AND(ISNUMBER(E{index}),E{index}>0),E{index}*F{index}/1000,"")'
        rows.append((slot["animal_id"], slot["code"], slot["group"], arm.get("intervention", ""),
                     None, dose, None, status))
    notes = [
        "Restricted investigator worksheet. It includes the locked groups and the blind-code key.",
        "Enter measured body weight in grams for the relevant administration. Copy the sheet for another visit.",
        "Calculated amount in milligrams equals measured grams divided by 1000, multiplied by the locked dose in mg/kg.",
        "Check the latest approved protocol before use. Formulas are available only where a per-administration dose is locked.",
    ]
    summary = (f"Prepared {len(formulas)} rows with dose formulas. Enter measured body weights." if formulas else
               "Prepared the worksheet with blank weights and amounts. The lock has no per-administration dose.")
    notes_for_step = ["The worksheet reveals the locked groups. Keep it separate from blinded recording."]
    if missing and formulas:
        notes_for_step.append("Amounts remain blank for groups without a per-administration dose.")
    return {"summary": summary, "notes": notes_for_step}, {
                "restricted-dose-worksheet.xlsx": _sheet("Dose worksheet", rows, formulas=formulas, notes=notes),
            }


def _materials(version):
    design = version["design"]
    checklist = []
    for arm in design["arms"]:
        for field, label in (("intervention", "Intervention"), ("coexposure", "Co-exposure")):
            if arm.get(field):
                checklist.append((label, arm["name"], arm[field], "Verify stock and local protocol"))
    outcomes = [design["primary_outcome"], *design.get("secondary_outcomes", [])]
    for outcome in outcomes:
        kind = design.get("assays", {}).get(outcome, "continuous")
        assay = {"continuous": "Continuous measurement", "qpcr": "qPCR", "western": "Western blot"}[kind]
        checklist.append((assay, outcome, "", "Confirm equipment and supplies"))
    if design.get("reference_control"):
        checklist.append(("Assay controls", "", design["reference_control"], "Verify reference materials"))
    return {"summary": "Prepared a checklist from the locked interventions, outcomes and assay controls."}, {
        "restricted-materials-checklist.csv": _csv([("Category", "Group or outcome", "Locked detail", "To check"), *checklist]),
    }


def _clean_text(text):
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", "", str(text))


def _document_image(paragraph, identifier, title, png):
    namespaces = {
        "w": _DOC_NS, "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
        "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
        "pic": "http://schemas.openxmlformats.org/drawingml/2006/picture",
    }

    def child(parent, name, attrs=None):
        prefix, tag = name.split(":")
        return ElementTree.SubElement(parent, f"{{{namespaces[prefix]}}}{tag}", attrs or {})

    width, height = struct.unpack(">II", png[16:24])
    scale = min(6.5 * 914400 / width, 6 * 914400 / height)
    size = {"cx": str(round(width * scale)), "cy": str(round(height * scale))}
    inline = child(child(child(paragraph, "w:r"), "w:drawing"), "wp:inline")
    child(inline, "wp:extent", size)
    child(inline, "wp:docPr", {"id": str(identifier), "name": _clean_text(title), "descr": _clean_text(title)})
    graphic = child(child(inline, "a:graphic"), "a:graphicData", {"uri": namespaces["pic"]})
    picture = child(graphic, "pic:pic")
    properties = child(picture, "pic:nvPicPr")
    child(properties, "pic:cNvPr", {"id": "0", "name": _clean_text(title)})
    child(properties, "pic:cNvPicPr")
    fill = child(picture, "pic:blipFill")
    child(fill, "a:blip", {f"{{{_WORD_REL.rstrip('/')}}}embed": f"rId{identifier}"})
    child(child(fill, "a:stretch"), "a:fillRect")
    shape = child(picture, "pic:spPr")
    transform = child(shape, "a:xfrm")
    child(transform, "a:off", {"x": "0", "y": "0"})
    child(transform, "a:ext", size)
    child(child(shape, "a:prstGeom", {"prst": "rect"}), "a:avLst")


def _docx(title, sections, *, figures=(), manuscript=False):
    def w(tag):
        return f"{{{_DOC_NS}}}{tag}"

    document = ElementTree.Element(w("document"))
    body = ElementTree.SubElement(document, w("body"))
    paragraphs = [(title, 40)]
    for heading, values in sections:
        if heading:
            paragraphs.append((heading, 28))
        if heading == "Figures":
            for index, figure in enumerate(figures, 1):
                paragraphs.append((None, (index, figure)))
                paragraphs.extend((line, 0) for line in figure["legend"].splitlines() if line.strip())
        paragraphs.extend((value, 0) for value in values)
    for text, size in paragraphs:
        p = ElementTree.SubElement(body, w("p"))
        if text is None:
            index, figure = size
            properties = ElementTree.SubElement(p, w("pPr"))
            ElementTree.SubElement(properties, w("keepNext"))
            ElementTree.SubElement(properties, w("jc"), {w("val"): "center"})
            _document_image(p, index, figure["title"], figure["png"])
            continue
        if size or manuscript:
            props = ElementTree.SubElement(p, w("pPr"))
            if size:
                ElementTree.SubElement(props, w("keepNext"))
            if manuscript:
                ElementTree.SubElement(props, w("spacing"), {w("before"): "130" if size == 28 else "0",
                                                             w("after"): "90", w("line"): "268", w("lineRule"): "auto"})
            if size:
                ElementTree.SubElement(props, w("outlineLvl"), {w("val"): "0" if size == 28 else "9"})
        run = ElementTree.SubElement(p, w("r"))
        if size:
            props = ElementTree.SubElement(run, w("rPr"))
            ElementTree.SubElement(props, w("b"))
            ElementTree.SubElement(props, w("sz"), {w("val"): str(size)})
        ElementTree.SubElement(run, w("t"), {"{http://www.w3.org/XML/1998/namespace}space": "preserve"}).text = _clean_text(text)
    section = ElementTree.SubElement(body, w("sectPr"))
    ElementTree.SubElement(section, w("pgSz"), {w("w"): "12240", w("h"): "15840"})
    margins = dict.fromkeys(("top", "bottom", "left", "right"), "1080")
    margins.update(header="360", footer="360", gutter="0")
    ElementTree.SubElement(section, w("pgMar"), {w(edge): offset for edge, offset in margins.items()})
    extra_types = '<Default Extension="png" ContentType="image/png"/>' if figures else ''
    content = (
        f'<Types xmlns="{_PACK_CONTENT}"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        f'<Default Extension="xml" ContentType="application/xml"/>{extra_types}'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>'
        '</Types>'
    )
    links = (f'<Relationships xmlns="{_PACK_REL}"><Relationship Id="rId1" Type="{_WORD_REL}officeDocument" '
             f'Target="word/document.xml"/><Relationship Id="rId2" Type="{_WORD_REL}extended-properties" '
             'Target="docProps/app.xml"/></Relationships>')
    application = ('<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
                   '<Application>hippo</Application></Properties>')
    assets = []
    if figures:
        image_links = []
        for index, figure in enumerate(figures, 1):
            path = f"media/figure-{index}.png"
            assets.append((f"word/{path}", figure["png"]))
            image_links.append(f'<Relationship Id="rId{index}" Type="{_WORD_REL}image" Target="{path}"/>')
        assets.append(("word/_rels/document.xml.rels",
                       f'<Relationships xmlns="{_PACK_REL}">{"".join(image_links)}</Relationships>'))
    return _archive([("[Content_Types].xml", content), ("_rels/.rels", links), ("docProps/app.xml", application),
                     ("word/document.xml", ElementTree.tostring(document, encoding="utf-8", xml_declaration=True)),
                     *assets])


def _pdf(title, sections):
    from matplotlib.backends.backend_pdf import PdfPages
    from matplotlib.figure import Figure

    stream = io.BytesIO()
    figure = Figure(figsize=(8.5, 11), facecolor="white")
    y = .94
    with PdfPages(stream, metadata={"Title": title, "Creator": "hippo", "CreationDate": None, "ModDate": None}) as pages:
        def put(text, *, size=10, bold=False):
            nonlocal y, figure
            lines = textwrap.wrap(_clean_text(text), width=max(45, int(90 * 10 / size))) or [""]
            for line in lines:
                if y < .08:
                    pages.savefig(figure)
                    figure = Figure(figsize=(8.5, 11), facecolor="white")
                    y = .94
                figure.text(.09, y, line, size=size, weight="bold" if bold else "normal",
                            color="#252733", va="top", parse_math=False, usetex=False)
                y -= size / 700

        put(title, size=18, bold=True)
        for heading, values in sections:
            y -= .02
            if y < .13:
                pages.savefig(figure)
                figure = Figure(figsize=(8.5, 11), facecolor="white")
                y = .94
            put(heading, size=12, bold=True)
            for value in values:
                put(value)
                y -= .007
        pages.savefig(figure)
    return stream.getvalue()


def _details(record, fields):
    return [f"{label} — {record.get(key) or 'To confirm'}" for key, label in fields]


def _protocol_sections(version):
    design = version["design"]
    n = design.get("n_per_group")
    groups = []
    for arm in design["arms"]:
        groups.append(arm["name"])
        groups.extend(_details(arm, [("intervention", "Intervention"), ("coexposure", "Co-exposure"),
                                     ("route", "Route"), ("schedule", "Schedule"), ("stressor_protocol", "Co-exposure procedure")]))
        for key, label in (("dose_mg_kg", "Dose per administration"), ("cumulative_dose_mg_kg", "Cumulative dose")):
            dose = arm.get(key)
            groups.append(f"{label} — {dose:g} mg/kg" if dose is not None else f"{label} — To confirm")
    planned = []
    for row in design.get("analysis_plan", []):
        planned.append(f"{row['outcome']} ({row['role']}) — {row['test']}. {row['comparison']}. "
                       f"{row['assessment_time']}. Alpha {row['alpha']}. {row['multiplicity']}.")
        if row.get("transformation"):
            planned.append(row["transformation"])
        if row.get("longitudinal"):
            longitudinal = row["longitudinal"]
            planned.append(f"Trajectory — {longitudinal['test']}. {longitudinal['multiplicity']}.")
        if row.get("follow_up"):
            planned.append(row["follow_up"])
        summary = "median and interquartile range" if row.get("summary_statistic") == "median_iqr" else "mean and SD"
        planned.append(f"Figure summary — {summary}.")
    study = [design["question"], f"Locked version {version['version']} · {version['locked_at']}",
             f"Planned animals per group — {n}" if n else "Planned animals per group — To confirm",
             f"Planned total — {n * len(design['arms'])}" if n else "Planned total — To confirm"]
    study += _details(design, [("sample_size_source", "Sample-size basis"), ("species", "Species"),
                               ("strain", "Strain"), ("sex", "Sex"), ("age", "Age"),
                               ("experimental_unit", "Experimental unit")])
    return [("Locked study", study), ("Groups and procedures", groups), ("Design and welfare", [
        *_details(design, [("randomisation", "Randomisation"), ("blinding", "Blinding"),
                           ("exclusions", "Exclusions"), ("humane_endpoints", "Humane endpoints"),
                           ("reference_control", "Reference or loading control")]),
        "Assessment visits — " + (", ".join(design["time_points"]) or "To confirm"),
    ]), ("Analysis plan", planned), ("Source record", ["Locked design fingerprint", version["fingerprint"],
                                                       *[f"PubMed {pmid}" for pmid in design.get("pmids", [])]])]


def _protocol(version):
    title = version["design"]["title"]
    sections = [("Investigator copy", ["Keep this version with the protocol team and away from blinded recording."]),
                *_protocol_sections(version)]
    return {"summary": "Prepared editable Word and PDF copies of the locked protocol."}, {
        "restricted-protocol.docx": _docx(title, sections),
        "restricted-protocol.pdf": _pdf(title, sections),
    }


def _ethics(version):
    title = "Draft animal ethics application"
    sections = [("Review required", [
        "This draft comes from the locked study design and needs institutional review.",
        "Approval reference and date are still pending.",
        "The researcher still needs to supply the investigator and institutional details, welfare and care arrangements, "
        "and supporting justification required by the institution.",
    ]), ("Replacement, reduction and refinement", [
        key.capitalize() + " · " + (version["design"].get(key) or "[Researcher to complete]")
        for key in experiment_design.WELFARE_FIELDS
    ]), *_protocol_sections(version)]
    preview = [title]
    preview.extend("\n".join([heading, *values]) for heading, values in sections)
    return {
        "summary": "Prepared an ethics application draft from the locked study. Local review is required.",
        "preview": _clean_text("\n\n".join(preview)),
        "notes": ["The kit approval only releases the local draft for download."],
    }, {
                "restricted-ethics-draft.docx": _docx(title, sections),
            }


def build(step_id, version, *, kit_id, seed, start_date):
    """Build one step's public readout and its downloadable file contents."""
    if step_id == "randomise":
        return _randomise(version, seed)
    if step_id == "schedule":
        return _schedule(version, kit_id, start_date)
    if step_id == "dose":
        return _dose(version, seed)
    if step_id == "templates":
        return _templates(version, kit_id, seed)
    handler = {"materials": _materials, "protocol": _protocol, "ethics": _ethics}.get(step_id)
    if handler is None:
        raise ValueError("This step has no preparation tool.")
    return handler(version)
