from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException

from agent_runtime.api.deps import PrincipalDep, ResourcesDep

router = APIRouter(tags=["chat"])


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
