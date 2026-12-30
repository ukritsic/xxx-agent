from uuid import UUID

import asyncpg
from fastapi.responses import StreamingResponse

from agent_runtime.runs import events


def stream_run(pool: asyncpg.Pool, run_id: UUID, after: int) -> StreamingResponse:
    return StreamingResponse(
        events.stream(pool, run_id, after),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
