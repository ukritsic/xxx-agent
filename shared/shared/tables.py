"""Read spreadsheets as rows."""

import csv
import io
import re
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime, time
from pathlib import Path
from typing import Any

import openpyxl

SHOWN_COLUMNS = 30
SUMMARY_ROW = re.compile(
    r"^\s*((grand|sub)[\s-]*)?totals?\s*:?\s*$|^\s*(รวม|รวมทั้งหมด|รวมทั้งสิ้น|ยอดรวม)\s*:?\s*$", re.I
)


class NotText(ValueError):
    """The bytes are not a plain text file."""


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
