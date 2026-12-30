"""Run events: written by workers, replayed to clients over SSE."""

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

import asyncpg

ACTIVE = ("queued", "running")
POLL_S = 0.1
KEEPALIVE_S = 15


async def append(conn: asyncpg.Connection, run_id: UUID, type_: str, data: dict[str, Any]) -> None:
    """The caller must hold the run's row lock, which keeps `seq` gap-free."""
    await conn.execute(
        "INSERT INTO run_events (run_id, seq, type, data) "
        "SELECT $1::uuid, COALESCE(MAX(seq), 0) + 1, $2::text, $3::jsonb "
        "FROM run_events WHERE run_id = $1",
        run_id,
        type_,
        data,
    )


async def stream(pool: asyncpg.Pool, run_id: UUID, after: int = 0) -> AsyncIterator[str]:
    """Yield SSE frames until the run finishes or pauses for the user."""
    last_sent = time.monotonic()
    while True:
        # Status first: a status change and its events commit together, so once the run is
        # seen as inactive, the next read is guaranteed to include its last event.
        status = await pool.fetchval("SELECT status FROM runs WHERE id = $1", run_id)
        rows = await pool.fetch(
            "SELECT seq, type, data FROM run_events WHERE run_id = $1 AND seq > $2 ORDER BY seq",
            run_id,
            after,
        )
        for row in rows:
            after = row["seq"]
            data = json.dumps(row["data"], ensure_ascii=False)
            yield f"id: {after}\nevent: {row['type']}\ndata: {data}\n\n"
            last_sent = time.monotonic()
        if status not in ACTIVE:
            return
        if time.monotonic() - last_sent > KEEPALIVE_S:
            yield ": keep-alive\n\n"
            last_sent = time.monotonic()
        await asyncio.sleep(POLL_S)
