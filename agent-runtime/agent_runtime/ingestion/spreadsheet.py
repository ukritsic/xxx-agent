"""Excel and CSV: describe the layout, so the model can write correct code for the sandbox.

No cell value is stored or embedded. Similarity search returns some matching rows, not all of
them, so a total built from it would be wrong but look right.
"""

import csv
import io
import zipfile
from collections.abc import Iterable
from datetime import date, datetime, time
from itertools import islice
from pathlib import Path
from typing import Any

import openpyxl

from agent_runtime.ingestion.errors import IngestError
from agent_runtime.ingestion.text import decode
from shared.tables import (
    SHOWN_COLUMNS,
    blank,
    dialect,
    is_summary,
    number,
    open_rows,
    pandas_names,
    same_width,
    shown,
)

MAX_UNPACKED_BYTES = 500 * 1024 * 1024
PREVIEW_ROWS = 50


def describe_excel(path: Path, name: str) -> dict:
    """`name` is what the file is called in the sandbox."""
    _check_archive(path)
    try:
        # Opened here because openpyxl refuses a path without an Excel extension.
        with path.open("rb") as raw:
            values = openpyxl.load_workbook(raw, data_only=True)
        with path.open("rb") as raw:
            formulas = openpyxl.load_workbook(raw, data_only=False)
    except Exception as exc:  # openpyxl raises many unrelated types on bad input
        raise IngestError("The Excel file is damaged or password protected.") from exc

    sheets = []
    for sheet in values.worksheets:
        _reject_uncalculated(sheet, formulas[sheet.title])
        read = f"pd.read_excel({name!r}, sheet_name={sheet.title!r}, "
        if layout := _describe(sheet.iter_rows(values_only=True), read):
            sheets.append({"sheet": sheet.title} | layout)
    return _checked(sheets)


def describe_csv(path: Path, name: str) -> dict:
    text, encoding = decode(path.read_bytes())
    form = dialect(text)
    rows = ([number(v) for v in r] for r in csv.reader(io.StringIO(text), form))
    read = f"pd.read_csv({name!r}, encoding={encoding!r}, sep={form.delimiter!r}, "
    layout = _describe(rows, read + "skip_blank_lines=False, ")
    return _checked([{"sheet": None} | layout] if layout else [])


def read_rows(path: Path, kind: str, sheet: str | None, header_row: int) -> list[list[str]]:
    """The header and the first rows as text, to show to a person. Empty rows are left out."""
    with open_rows(path, kind == "csv", sheet) as all_rows:
        return _preview(all_rows, header_row)


def _preview(all_rows: Iterable[Iterable[Any]], header_row: int) -> list[list[str]]:
    from_header = islice(all_rows, header_row - 1, None)
    cells = ([shown(v) for v in islice(row, SHOWN_COLUMNS)] for row in from_header)
    rows = list(islice((row for row in cells if any(row)), PREVIEW_ROWS + 1))
    return same_width(rows)


def _checked(sheets: list[dict]) -> dict:
    if not sheets:
        raise IngestError("No table found. A sheet needs a header row and at least one data row.")
    return {"sheets": sheets}


def _check_archive(path: Path) -> None:
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            size = sum(item.file_size for item in archive.infolist())
    except zipfile.BadZipFile as exc:
        raise IngestError("The Excel file is damaged or password protected.") from exc
    if "xl/workbook.xml" not in names:
        raise IngestError("This is not an .xlsx file.")
    if size > MAX_UNPACKED_BYTES:
        raise IngestError("The Excel file is too large once unpacked.")


def _reject_uncalculated(values: Any, formulas: Any) -> None:
    """A formula with no saved result reads as empty, which would silently change a total."""
    for row in formulas.iter_rows():
        for cell in row:
            if cell.data_type == "f" and values[cell.coordinate].value is None:
                raise IngestError(
                    f"Cell {cell.coordinate} in sheet '{values.title}' has a formula with no "
                    "saved result. Open the file in Excel, save it, and upload it again."
                )


def _describe(all_rows: Iterable[Iterable[Any]], read: str) -> dict | None:
    rows = [(n, list(r)) for n, r in enumerate(all_rows, 1)]
    rows = [(n, r) for n, r in rows if any(not blank(v) for v in r)]
    header_at = _find_header([r for _, r in rows])
    if header_at is None or header_at + 1 >= len(rows):
        return None
    header_row, header = rows[header_at]
    data = rows[header_at + 1 :]
    totals = [n for n, r in data if is_summary(r)]
    data = [r for n, r in data if n not in set(totals)]
    if not data:
        return None

    names = pandas_names(header)
    columns = [
        {"name": names[i], "type": _type([r[i] for r in data if i < len(r)])}
        for i in range(len(header))
        if not blank(header[i]) or any(i < len(r) and not blank(r[i]) for r in data)
    ]
    skip = [*range(header_row - 1), *(n - 1 for n in totals)]
    layout = {
        "header_row": header_row,
        "row_count": len(data),
        "columns": columns,
        # Tested against pandas, so the model does not have to work out the offsets.
        "read_with": f'{read}skiprows={skip}).dropna(how="all")',
    }
    return layout | ({"total_rows": totals} if totals else {})


def _find_header(rows: list[list[Any]]) -> int | None:
    """The first row that is mostly text and about as wide as the table under it."""
    if not rows:
        return None
    width = max(sum(not blank(v) for v in r) for r in rows[:50])
    for i, row in enumerate(rows[:20]):
        filled = [v for v in row if not blank(v)]
        if len(filled) >= 0.6 * width and all(isinstance(v, str) for v in filled):
            return i
    return None


def _type(cells: list[Any]) -> str:
    kinds = {type(v) for v in cells if not blank(v)}
    if not kinds:
        return "empty"
    if kinds == {bool}:
        return "boolean"
    if kinds <= {int, float}:
        return "number"
    if kinds <= {datetime, date, time}:
        return "date"
    return "text" if kinds == {str} else "mixed"
