"""Calculations on spreadsheets, in the sandbox."""

from typing import Annotated

from mcp.server import MCPServer
from mcp.types import CallToolResult, ToolAnnotations
from pydantic import Field

from shared.storage import sandbox_name
from tool_server.access import Access, allowed_file
from tool_server.clients.files import local_copies
from tool_server.clients.sandbox import SandboxError
from tool_server.deps import GetDeps
from tool_server.results import Refused, cite, failure, success


def register(server: MCPServer, access: Access, deps: GetDeps) -> None:
    @server.tool(annotations=ToolAnnotations(read_only_hint=True), structured_output=False)
    async def run_python(
        file_ids: Annotated[
            list[str], Field(min_length=1, max_length=10, description="Spreadsheets to load")
        ],
        code: Annotated[
            str, Field(min_length=1, max_length=20_000, description="Python that prints the result")
        ],
    ) -> CallToolResult:
        """Run Python on spreadsheets in an isolated sandbox. pandas is installed.

        Use it for every total, count, average, filter, ranking or statistic. The files are in the
        working folder. Load each sheet with its read_with call from the file list, after
        'import pandas as pd'. Print everything you need: only printed text comes back. There is
        no network, and nothing is kept between calls. The result has the 'sources' to quote.
        """
        try:
            who = access.caller("run_python")
            files = [allowed_file(who, i, "run_python") for i in dict.fromkeys(file_ids)]
            names = [sandbox_name(f.id, f.name) for f in files]
            async with local_copies(deps().store, files) as paths:
                output = await deps().sandbox.run(dict(zip(names, paths, strict=True)), code)
        except SandboxError as exc:
            return failure(Refused(exc.code, str(exc)))
        except Refused as exc:
            return failure(exc)
        citations = []
        for file in files:
            # Name the sheets the code mentions. If it names none, any of them could be used.
            names = [s.sheet for s in file.sheets if s.sheet]
            sheets = [s for s in names if s in code] or names
            citations += [cite(file, f'sheet "{s}"') for s in sheets] or [cite(file)]
        return success({"sources": [c["label"] for c in citations], "output": output}, citations)
