from typing import Any

import asyncpg
from fastapi import APIRouter

from agent_runtime.api.deps import PrincipalDep, ResourcesDep
from agent_runtime.auth import Principal

router = APIRouter(prefix="/files", tags=["files"])

FIELDS = "id, owner_id, name, kind, size_bytes, status, error, capabilities, details, created_at"


def _shown(row: asyncpg.Record, principal: Principal) -> dict[str, Any]:
    """Colleagues see each other's files, so say which ones the caller may delete."""
    file = dict(row)
    file["mine"] = file.pop("owner_id") == principal.user_id
    return file


@router.get("")
async def list_files(principal: PrincipalDep, resources: ResourcesDep) -> list[dict[str, Any]]:
    """Every file of the tenant, whoever uploaded it."""
    rows = await resources.services.pool.fetch(
        f"SELECT {FIELDS} FROM files WHERE tenant_id = $1 "  # noqa: S608
        "AND status <> 'deleted' ORDER BY created_at DESC",
        principal.tenant_id,
    )
    return [_shown(r, principal) for r in rows]
