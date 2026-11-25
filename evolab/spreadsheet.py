"""In-memory bounded spreadsheet parsing and literal-cell export helpers."""

import csv
import io
from zipfile import BadZipFile, ZipFile


MAX_BYTES = 8 * 1024 * 1024
MAX_ROWS = 100_000
MAX_COLUMNS = 128
MAX_EXPANDED_BYTES = 64 * 1024 * 1024
MISSING = {"", "na", "n/a", "nan", "null", "none", "missing", "-", "?"}


def _needs_quote(value):
    return isinstance(value, str) and (value.startswith(("\t", "\r", "\n"))
                                       or value.lstrip().startswith(("=", "+", "-", "@")))


def csv_cell(value):
    return "'" + value if _needs_quote(value) else value


def literal_cell(cell):
    if isinstance(cell.value, str):
        cell.data_type = "s"
        if _needs_quote(cell.value):
            cell.quotePrefix = True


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
            header = [cell[1:] if cell.startswith("'") and csv_cell(cell[1:]) == cell else cell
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
