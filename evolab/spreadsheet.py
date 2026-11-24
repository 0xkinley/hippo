"""Write spreadsheet text as literals without changing numerical values."""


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
