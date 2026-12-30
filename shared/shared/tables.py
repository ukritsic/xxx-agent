"""Read spreadsheets as rows, and pick the rows that match a filter.

The tool server checks a filter when the agent sets it, and the runtime applies it again to show
the rows to a person. Both use this code, so what the agent was told is what the person sees.
"""

import csv
import io
import re
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, time
from itertools import islice
from pathlib import Path
from typing import Any, Literal

import openpyxl
from pydantic import BaseModel, Field

SHOWN_COLUMNS = 30
VALUES_LISTED = 20
SUMMARY_ROW = re.compile(
    r"^\s*((grand|sub)[\s-]*)?totals?\s*:?\s*$|^\s*(รวม|รวมทั้งหมด|รวมทั้งสิ้น|ยอดรวม)\s*:?\s*$", re.I
)
ISO_DATE = re.compile(r"\d{4}-\d{2}")


class NotText(ValueError):
    """The bytes are not a plain text file."""


class UnknownColumn(LookupError):
    """The table has no such column."""


class RowFilter(BaseModel):
    """One condition on one column. A row is shown when it meets every condition."""

    column: str = Field(description="The column name, exactly as in the file list")
    op: Literal["is", "is not", "contains", "less than", "at most", "more than", "at least"]
    values: list[str | int | float] = Field(
        min_length=1,
        max_length=50,
        description="One value, or several for 'any of these'. Upper and lower case are the same. "
        "Write dates as 2026-01-31, or 2026-01 for a month. Use '' for an empty cell",
    )

    def __str__(self) -> str:
        return f"{self.column} {self.op} {' or '.join(str(v) or '(empty)' for v in self.values)}"

    def accepts(self, cell: Any) -> bool:
        wanted = [str(v) for v in self.values]
        if self.op == "is not":
            return not any(_same(cell, w) for w in wanted)
        test = {"is": _same, "contains": _contains}.get(self.op)
        return any(test(cell, w) if test else _compares(cell, self.op, w) for w in wanted)


@dataclass
class Found:
    header: list[str]
    rows: list[list[str]] = field(default_factory=list)  # the first ones, as text
    matching: int = 0
    total: int = 0
    values: dict[str, list[str]] = field(default_factory=dict)  # some of each filtered column


def find_rows(
    path: Path,
    is_csv: bool,
    sheet: str | None,
    header_row: int,
    filters: list[RowFilter],
    limit: int,
) -> Found:
    """Check every row of the table. Empty rows and "Total" rows are left out."""
    with open_rows(path, is_csv, sheet) as all_rows:
        from_header = (list(row) for row in islice(all_rows, header_row - 1, None))
        header = next(from_header)
        names = pandas_names(header)
        for wanted in filters:
            if wanted.column not in names:
                raise UnknownColumn(wanted.column)
        places = [(names.index(f.column), f) for f in filters]
        seen: dict[str, dict[str, None]] = {f.column: {} for f in filters}
        found = Found([shown(v) for v in header[:SHOWN_COLUMNS]])
        for row in from_header:
            if all(blank(v) for v in row) or is_summary(row):
                continue
            found.total += 1
            matches = True
            for i, wanted in places:
                cell = row[i] if i < len(row) else None
                if len(seen[wanted.column]) < VALUES_LISTED:
                    seen[wanted.column][shown(cell)] = None
                matches &= wanted.accepts(number(cell) if is_csv else cell)
            if matches:
                found.matching += 1
                if len(found.rows) < limit:
                    found.rows.append([shown(v) for v in row[:SHOWN_COLUMNS]])
    found.values = {column: list(values) for column, values in seen.items()}
    found.header, *found.rows = same_width([found.header, *found.rows])
    return found


@contextmanager
def open_rows(path: Path, is_csv: bool, sheet: str | None) -> Iterator[Iterable[Iterable[Any]]]:
    if is_csv:
        text, _ = decode(path.read_bytes())
        yield csv.reader(io.StringIO(text), dialect(text))
        return
    # Opened here because openpyxl refuses a path without an Excel extension.
    with path.open("rb") as raw:
        book = openpyxl.load_workbook(raw, data_only=True, read_only=True)
        try:
            yield book[sheet].iter_rows(values_only=True)
        finally:
            book.close()


def same_width(rows: list[list[str]]) -> list[list[str]]:
    """Cut the empty columns on the right, and fill short rows."""
    width = max((i for row in rows for i, cell in enumerate(row, 1) if cell), default=0)
    return [(row + [""] * width)[:width] for row in rows]


def shown(value: Any) -> str:
    """A cell as a person reads it."""
    if isinstance(value, datetime) and value.time() == time.min:
        value = value.date()
    if isinstance(value, float):
        return f"{value:.10g}"
    return "" if value is None else str(value).strip()


def decode(raw: bytes) -> tuple[str, str]:
    """The text, and the name of its encoding."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace"), "utf-16"
    if b"\x00" in raw:
        raise NotText
    try:
        return raw.decode("utf-8-sig"), "utf-8-sig"
    except UnicodeDecodeError:
        return raw.decode("cp874", errors="replace"), "cp874"  # older Thai Windows files


def dialect(text: str) -> Any:
    try:
        return csv.Sniffer().sniff(text[:10_000], delimiters=",;\t|")
    except csv.Error:
        return csv.excel


def pandas_names(header: list[Any]) -> list[str]:
    """The column names pandas will use: blanks are numbered and repeats get a suffix."""
    names: list[str] = []
    for i, value in enumerate(header):
        base = f"Unnamed: {i}" if blank(value) else str(value)
        name, n = base, 0
        while name in names:
            n += 1
            name = f"{base}.{n}"
        names.append(name)
    return names


def is_summary(row: list[Any]) -> bool:
    """A "Total" row would be counted twice by any sum."""
    return any(isinstance(v, str) and SUMMARY_ROW.match(v) for v in row)


def blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def number(value: Any) -> Any:
    """A CSV cell as a number, if it is one."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return value


def _same(cell: Any, wanted: str) -> bool:
    if _folded(shown(cell)) == _folded(wanted):
        return True
    return _is_number(cell) and _number_in(wanted) == cell


def _contains(cell: Any, wanted: str) -> bool:
    return _folded(wanted) in _folded(shown(cell))


def _compares(cell: Any, op: str, wanted: str) -> bool:
    """Numbers with numbers and dates with dates. Anything else does not match."""
    wanted = wanted.strip()
    if _is_number(cell):
        left, right = cell, _number_in(wanted)
        if right is None:
            return False
    else:
        # Cut to the same length, so "at most 2026-01" includes all of January.
        left, right = shown(cell)[: len(wanted)], wanted
        if not ISO_DATE.match(left) or not ISO_DATE.match(right):
            return False
    return {
        "less than": left < right,
        "at most": left <= right,
        "more than": left > right,
        "at least": left >= right,
    }[op]


def _is_number(cell: Any) -> bool:
    return isinstance(cell, int | float) and not isinstance(cell, bool)


def _number_in(text: str) -> float | None:
    try:
        return float(text.replace(",", ""))
    except ValueError:
        return None


def _folded(text: str) -> str:
    return " ".join(text.split()).casefold()
