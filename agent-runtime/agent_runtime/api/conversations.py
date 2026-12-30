from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, StringConstraints

from agent_runtime.api.deps import PrincipalDep, ResourcesDep
from agent_runtime.runs import lifecycle

router = APIRouter(tags=["chat"])


class Rename(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


@router.get("/conversations")
async def conversations(principal: PrincipalDep, resources: ResourcesDep) -> list[dict[str, Any]]:
    rows = await resources.services.pool.fetch(
        "SELECT id, title, use_case_id, created_at FROM conversations "
        "WHERE tenant_id = $1 AND user_id = $2 ORDER BY created_at DESC LIMIT 100",
        principal.tenant_id,
        principal.user_id,
    )
    return [dict(r) for r in rows]


@router.get("/conversations/{conversation_id}/messages")
async def messages(
    conversation_id: UUID, principal: PrincipalDep, resources: ResourcesDep
) -> list[dict[str, Any]]:
    pool = resources.services.pool
    owned = await pool.fetchval(
        "SELECT 1 FROM conversations WHERE id = $1 AND tenant_id = $2 AND user_id = $3",
        conversation_id,
        principal.tenant_id,
        principal.user_id,
    )
    if not owned:
        raise HTTPException(404, "Conversation not found")
    rows = await pool.fetch(
        "SELECT seq, role, content, citations, run_id, created_at FROM messages "
        "WHERE conversation_id = $1 ORDER BY seq",
        conversation_id,
    )
    return [dict(r) for r in rows]


@router.patch("/conversations/{conversation_id}")
async def rename(
    conversation_id: UUID, body: Rename, principal: PrincipalDep, resources: ResourcesDep
) -> dict[str, Any]:
    row = await resources.services.pool.fetchrow(
        "UPDATE conversations SET title = $4 WHERE id = $1 AND tenant_id = $2 AND user_id = $3 "
        "RETURNING id, title, use_case_id, created_at",
        conversation_id,
        principal.tenant_id,
        principal.user_id,
        body.title,
    )
    if row is None:
        raise HTTPException(404, "Conversation not found")
    return dict(row)


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete(conversation_id: UUID, principal: PrincipalDep, resources: ResourcesDep) -> None:
    """Erase the chat and its runs. Files and saved reports are kept."""
    async with resources.services.pool.acquire() as conn, conn.transaction():
        await lifecycle.delete_conversation(conn, conversation_id, principal)
