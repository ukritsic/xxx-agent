"""The tools of a run, and our policy for each of them."""

from collections.abc import Collection
from dataclasses import dataclass

import asyncpg


@dataclass(frozen=True)
class ToolRef:
    """One row of the `tools` table.

    The runtime decides which calls a person must approve. A server's own description of its
    tool is never trusted for that.
    """

    permission: str  # "<server>:<tool>", as in the role_tools and use_case_tools tables
    needs_approval: bool
    timeout_s: float

    @property
    def server(self) -> str:
        """A key in MCP_SERVERS."""
        return self.permission.split(":")[0]

    @property
    def name(self) -> str:
        """What the model calls it."""
        return self.permission.split(":")[1]


async def load_tools(
    conn: asyncpg.Connection | asyncpg.Pool, permissions: Collection[str]
) -> list[ToolRef]:
    rows = await conn.fetch(
        "SELECT tool, needs_approval, timeout_s FROM tools WHERE tool = ANY($1::text[]) "
        "ORDER BY tool",
        list(permissions),
    )
    return [ToolRef(*row) for row in rows]
