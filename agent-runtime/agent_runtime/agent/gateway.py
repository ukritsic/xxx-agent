"""The only way the loop reaches a tool. Tools live on MCP servers; the rules live here:
user permission, allowlist, argument checks, approval, timeout, result size and signed identity.
"""

import asyncio
import logging
from collections.abc import Collection, Generator, Mapping
from typing import Any

import httpx2
from jsonschema import Draft202012Validator
from mcp import Client
from pydantic import BaseModel, ValidationError

from agent_runtime.agent.use_case import ToolRef, UseCase
from shared.identity import Identity, sign

log = logging.getLogger(__name__)
MAX_RESULT_CHARS = 12_000
LIST_TIMEOUT_S = 10


class Citation(BaseModel):
    label: str  # the exact text the answer should quote, e.g. "handbook.pdf, page 12"
    file_id: str
    location: str
    filters: list[dict[str, Any]] = []  # which rows of a sheet, see shared/tables.py


class ToolResult(BaseModel):
    ok: bool = True
    content: str
    error_code: str | None = None
    citations: list[Citation] = []

    @classmethod
    def error(cls, code: str, message: str) -> "ToolResult":
        return cls(ok=False, error_code=code, content=message)


class _Bearer(httpx2.Auth):
    def __init__(self, token: str):
        self._token = token

    def auth_flow(self, request: httpx2.Request) -> Generator[httpx2.Request, Any, None]:
        request.headers["Authorization"] = f"Bearer {self._token}"
        yield request


class ToolGateway:
    def __init__(
        self, use_case: UseCase, granted: Collection[str], servers: Mapping[str, str], secret: str
    ):
        """`granted` comes from the user's token. For this run, no other tool exists."""
        self._refs = {ref.name: ref for ref in use_case.tools if ref.permission in granted}
        self._servers = servers
        self._secret = secret

    def _connect(self, server: str, who: Identity) -> Client:
        # One short connection per call, because each call carries its own signed identity.
        return Client(self._servers[server], auth=_Bearer(sign(who, server, self._secret)))

    async def fetch_definitions(self, who: Identity) -> list[dict[str, Any]]:
        """Ask each server for its tools and keep the allowed ones.

        Raises if a server is down or an allowed tool is missing. The job is then retried.
        """
        found: dict[tuple[str, str], dict[str, Any]] = {}
        for server in dict.fromkeys(ref.server for ref in self._refs.values()):
            async with asyncio.timeout(LIST_TIMEOUT_S), self._connect(server, who) as client:
                for tool in (await client.list_tools()).tools:
                    found[server, tool.name] = {
                        "name": tool.name,
                        "description": tool.description or "",
                        "input_schema": tool.input_schema,
                    }
        return [found[ref.server, ref.name] for ref in self._refs.values()]

    def check(
        self, name: str, arguments: Any, definitions: list[dict[str, Any]]
    ) -> ToolRef | ToolResult:
        """Validate a call without running it, so a person never approves a broken one."""
        ref = self._refs.get(name)
        schema = next((d["input_schema"] for d in definitions if d["name"] == name), None)
        if ref is None or schema is None:
            return ToolResult.error(
                "UNKNOWN_TOOL", f"Available tools: {', '.join(self._refs) or 'none'}"
            )
        problems = [
            f"{'.'.join(map(str, e.path)) or 'input'}: {e.message[:200]}"
            for e in Draft202012Validator(schema).iter_errors(arguments)
        ]
        return ToolResult.error("INVALID_ARGUMENTS", "; ".join(problems)) if problems else ref

    async def execute(self, ref: ToolRef, arguments: dict[str, Any], who: Identity) -> ToolResult:
        """Never raises for a tool failure: the model gets the error and can try again."""
        try:
            async with asyncio.timeout(ref.timeout_s), self._connect(ref.server, who) as client:
                reply = await client.call_tool(ref.name, arguments)
        except TimeoutError:
            return ToolResult.error("TIMEOUT", f"{ref.name} took over {ref.timeout_s:g} seconds.")
        except Exception:
            log.exception("tool server %s failed in run %s", ref.server, who.run_id)
            return ToolResult.error("TOOL_UNAVAILABLE", f"{ref.name} is not available right now.")

        text = "\n".join(block.text for block in reply.content if block.type == "text")
        if len(text) > MAX_RESULT_CHARS:
            text = text[:MAX_RESULT_CHARS] + "\n[result cut: too long]"
        extra = reply.structured_content or {}
        if reply.is_error:
            return ToolResult.error(str(extra.get("error_code", "TOOL_FAILED"))[:50], text)
        try:
            return ToolResult(content=text, citations=extra.get("citations", []))
        except ValidationError:  # another team's server may use this field differently
            return ToolResult(content=text)
