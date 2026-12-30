"""Show a person the place an answer cites, read again from the uploaded file.

Nothing is stored for this. A deleted file has no original, so it cannot be shown any more.
"""

import re
from collections.abc import Collection
from pathlib import Path
from typing import Any

from agent_runtime.ingestion.spreadsheet import read_rows
from agent_runtime.ingestion.text import read_lines, read_page
from shared.tables import RowFilter, UnknownColumn, find_rows

MAX_FILTERED_ROWS = 500


def read_source(
    path: Path,
    kind: str,
    details: dict[str, Any],
    location: str,
    filters: Collection[RowFilter] = (),
) -> dict | None:
    """`location` and `filters` are what the tool server put in the citation.

    None if there is no such place.
    """
    if kind == "pdf":
        match = re.fullmatch(r"page (\d{1,6})", location)
        total = details.get("pages", 0)
        if not match or not 1 <= int(match[1]) <= total:
            return None
        return {"position": f"Page {match[1]} of {total}", "lines": read_page(path, int(match[1]))}

    if kind == "text":
        match = re.fullmatch(r"lines? (\d{1,9})(?:-(\d{1,9}))?", location)
        if not match:
            return None
        lines = read_lines(path, int(match[1]), int(match[2] or match[1]))
        position = f"{location.capitalize()} of {details.get('lines', '?')}"
        return {"position": position, "lines": lines} if lines else None

    match = re.fullmatch(r'sheet "(.*)"', location, re.S)
    name = match[1] if match else None
    layout = next((s for s in details.get("sheets", []) if s["sheet"] == name), None)
    if layout is None:
        return None
    position = f'Sheet "{name}"' if name else "Table"
    if not filters:
        header, *rows = read_rows(path, kind, name, layout["header_row"])
        table = {"header": header, "rows": rows, "row_count": layout["row_count"]}
        return {"position": position, "table": table}
    try:
        found = find_rows(
            path, kind == "csv", name, layout["header_row"], list(filters), MAX_FILTERED_ROWS
        )
    except UnknownColumn:
        return None
    table = {"header": found.header, "rows": found.rows, "row_count": found.matching}
    shown = {"conditions": [str(f) for f in filters], "all_rows": found.total}
    return {"position": position, "table": table | {"filter": shown}}
