"""What a tool sends back: a result with its sources, or an error the model can read."""

import json
from collections.abc import Collection
from typing import Any

from mcp.types import CallToolResult, TextContent

from shared.identity import AllowedFile
from shared.tables import RowFilter


class Refused(Exception):
    """An expected failure that the model should read and correct."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def success(content: dict[str, Any], citations: list[dict[str, Any]]) -> CallToolResult:
    text = json.dumps(content, ensure_ascii=False, default=str)
    return CallToolResult(
        content=[TextContent(type="text", text=text)], structured_content={"citations": citations}
    )


def failure(exc: Refused) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=str(exc))],
        structured_content={"error_code": exc.code},
        is_error=True,
    )


def cite(
    file: AllowedFile, location: str = "", filters: Collection[RowFilter] = ()
) -> dict[str, Any]:
    label = f"{file.name}, {location}" if location else file.name
    citation = {"label": label, "file_id": str(file.id), "location": location}
    return citation | ({"filters": [f.model_dump() for f in filters]} if filters else {})
