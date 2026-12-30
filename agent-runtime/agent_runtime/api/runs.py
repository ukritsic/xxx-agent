from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from agent_runtime.api.deps import PrincipalDep, ResourcesDep
from agent_runtime.api.sse import stream_run
from agent_runtime.runs import lifecycle

router = APIRouter(tags=["runs"])


class Decision(BaseModel):
    approved: bool


@router.get("/runs/{run_id}/events", response_class=StreamingResponse)
async def run_events(
    run_id: UUID,
    principal: PrincipalDep,
    resources: ResourcesDep,
    last_event_id: Annotated[int, Header(ge=0)] = 0,
):
    """Replay events after Last-Event-ID, then follow the run."""
    await lifecycle.owned(resources.services.pool, run_id, principal)
    return stream_run(resources.services.pool, run_id, last_event_id)


@router.get("/runs/{run_id}")
async def get_run(run_id: UUID, principal: PrincipalDep, resources: ResourcesDep) -> dict:
    """Status and full trace: every model and tool step with its cost and time."""
    pool = resources.services.pool
    run = await lifecycle.owned(pool, run_id, principal)
    steps = await pool.fetch(
        "SELECT seq, kind, name, content, input_tokens, output_tokens, cost_usd, duration_ms "
        "FROM steps WHERE run_id = $1 ORDER BY seq",
        run_id,
    )
    approvals = await pool.fetch(
        "SELECT id, tool, arguments, status, expires_at FROM approvals WHERE run_id = $1", run_id
    )
    shown = ("id", "conversation_id", "status", "stop_reason", "created_at", "finished_at")
    return {k: run[k] for k in shown} | {
        "steps": [dict(s) for s in steps],
        "approvals": [dict(a) for a in approvals],
    }


@router.post("/runs/{run_id}/approvals/{approval_id}", status_code=202)
async def decide(
    run_id: UUID,
    approval_id: UUID,
    body: Decision,
    principal: PrincipalDep,
    resources: ResourcesDep,
) -> dict:
    """Approve or reject a paused tool call. The run then continues in a worker."""
    async with resources.services.pool.acquire() as conn, conn.transaction():
        status = await lifecycle.decide(
            conn, run_id, approval_id, body.approved, principal, resources.use_cases
        )
    return {"approval_id": approval_id, "status": status}


@router.post("/runs/{run_id}/cancel", status_code=202)
async def cancel(run_id: UUID, principal: PrincipalDep, resources: ResourcesDep) -> dict:
    async with resources.services.pool.acquire() as conn, conn.transaction():
        await lifecycle.cancel(conn, run_id, principal)
    return {"run_id": run_id}
