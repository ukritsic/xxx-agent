"""Choose which rows of a spreadsheet the user sees next to the answer."""

import asyncio
from pathlib import PurePath
from typing import Annotated

from mcp.server import MCPServer
from mcp.types import CallToolResult, ToolAnnotations
from pydantic import Field

from shared.identity import AllowedFile, Sheet
from shared.tables import RowFilter, UnknownColumn, find_rows
from tool_server.access import Access, allowed_file
from tool_server.clients.files import local_copies
from tool_server.deps import GetDeps
from tool_server.results import Refused, cite, failure, success


def register(server: MCPServer, access: Access, deps: GetDeps) -> None:
    @server.tool(annotations=ToolAnnotations(read_only_hint=True), structured_output=False)
    async def show_rows(
        file_id: Annotated[str, Field(description="The spreadsheet")],
        filters: Annotated[
            list[RowFilter],
            Field(min_length=1, max_length=10, description="A row must meet all of them"),
        ],
        sheet: Annotated[
            str, Field(description="The sheet name. Needed if the file has several")
        ] = "",
    ) -> CallToolResult:
        """Show the user only some rows of a spreadsheet, in the table next to your answer.

        Use it whenever the answer is about part of a table: the user asks to see, list or filter
        rows, or asks about rows with some value. It filters the real file and returns how many
        rows match. Without it, the user sees the first rows of the whole sheet.
        """
        try:
            who = access.caller("show_rows")
            file = allowed_file(who, file_id, "show_rows")
            chosen = _sheet(file, sheet)
            async with local_copies(deps().store, [file]) as [path]:
                found = await asyncio.to_thread(
                    find_rows,
                    path,
                    PurePath(file.name).suffix.lower() == ".csv",
                    chosen.sheet,
                    chosen.header_row,
                    filters,
                    0,  # only the count: the rows go to the user, not to the model
                )
            if not found.matching:
                values = "; ".join(f"{c}: {', '.join(v)}" for c, v in found.values.items())
                raise Refused(
                    "NO_ROWS",
                    f"None of the {found.total} rows match. Some values in the file: {values}. If "
                    "the filter is right, tell the user that there are no such rows.",
                )
        except UnknownColumn as exc:
            return failure(Refused("UNKNOWN_COLUMN", f"The sheet has no column {exc}."))
        except Refused as exc:
            return failure(exc)
        citation = cite(file, f'sheet "{chosen.sheet}"' if chosen.sheet else "", filters)
        result = {
            "source": citation["label"],
            "shown_to_user": " and ".join(map(str, filters)),
            "matching_rows": found.matching,
            "all_rows": found.total,
        }
        return success(result, [citation])


def _sheet(file: AllowedFile, name: str) -> Sheet:
    if not name and len(file.sheets) == 1:
        return file.sheets[0]
    for sheet in file.sheets:
        if sheet.sheet == name:
            return sheet
    known = ", ".join(s.sheet or "(no name)" for s in file.sheets)
    raise Refused("UNKNOWN_SHEET", f"Choose one of these sheets: {known}.")
