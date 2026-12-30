"""Saved reports: the tool that writes one, and the user's own list of them."""

from typing import Annotated
from uuid import uuid4

from mcp.server import MCPServer
from mcp.types import CallToolResult, ToolAnnotations
from pydantic import Field
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from shared.identity import bearer
from tool_server.access import Access
from tool_server.deps import GetDeps
from tool_server.results import Refused, failure, success


def register(server: MCPServer, access: Access, deps: GetDeps) -> None:
    @server.tool(annotations=ToolAnnotations(read_only_hint=False), structured_output=False)
    async def save_report(
        title: Annotated[str, Field(min_length=1, max_length=200)],
        body: Annotated[
            str, Field(min_length=1, max_length=20_000, description="Full report, in Markdown")
        ],
    ) -> CallToolResult:
        """Save a report to the user's account.

        Use it only when the user asks to save something. The user must approve before it runs.
        """
        try:
            who = access.caller("save_report")
        except Refused as exc:
            return failure(exc)
        # A worker can die after this commits and before it saves the step. The unique key makes
        # the repeated call return the first report instead of writing a second one.
        report_id = await deps().pool.fetchval(
            """
            INSERT INTO reports (id, tenant_id, user_id, run_id, tool_call_id, title, body)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
            ON CONFLICT (run_id, tool_call_id) DO UPDATE SET title = reports.title
            RETURNING id
            """,
            uuid4(),
            who.tenant_id,
            who.user_id,
            who.run_id,
            who.tool_call_id,
            title,
            body,
        )
        return success({"saved": True, "report_id": report_id}, [])

    # For the user's own list of reports. The agent does not use this, so it is not a tool.
    @server.custom_route("/reports", methods=["GET"])
    async def reports(request: Request) -> Response:
        who = access.identify(bearer(request.headers.get("Authorization")))
        if who is None:
            return JSONResponse({"detail": "Invalid or missing token"}, 401)
        rows = await deps().pool.fetch(
            "SELECT id, title, body, created_at FROM reports "
            "WHERE tenant_id = $1 AND user_id = $2 ORDER BY created_at DESC LIMIT 100",
            who.tenant_id,
            who.user_id,
        )
        return JSONResponse(
            [
                {"id": str(r["id"]), "title": r["title"], "body": r["body"]}
                | {"created_at": r["created_at"].isoformat()}
                for r in rows
            ]
        )
