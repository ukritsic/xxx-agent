"""Search in text documents."""

from typing import Annotated
from uuid import UUID

from mcp.server import MCPServer
from mcp.types import CallToolResult, ToolAnnotations
from pydantic import Field

from shared.identity import AllowedFile
from tool_server.access import Access, allowed_file
from tool_server.deps import GetDeps
from tool_server.results import Refused, cite, failure, success


def register(server: MCPServer, access: Access, deps: GetDeps) -> None:
    @server.tool(annotations=ToolAnnotations(read_only_hint=True), structured_output=False)
    async def search_document(
        query: Annotated[
            str,
            Field(
                min_length=1,
                max_length=1000,
                description="What to look for, in the document's language",
            ),
        ],
        file_ids: Annotated[
            list[str], Field(min_length=1, max_length=20, description="Files to search")
        ],
    ) -> CallToolResult:
        """Find passages in text documents by meaning and by exact words.

        Use it for policies, facts and explanations. Do not use it for totals or counts. Each
        passage has a 'source' to quote in the answer. If the passages do not answer the
        question, search again with different words.
        """
        try:
            who = access.caller("search_document")
            files: dict[UUID, AllowedFile] = {}
            for file_id in file_ids:
                file = allowed_file(who, file_id, "search_document")
                files[file.id] = file
        except Refused as exc:
            return failure(exc)
        found = await deps().search.search(who, list(files), query)
        citations = [cite(files[p.file_id], p.location) for p in found]
        passages = [
            {"source": c["label"], "keyword_match": p.keyword_match, "text": p.content}
            for c, p in zip(citations, found, strict=True)
        ]
        return success({"passages": passages}, citations)
