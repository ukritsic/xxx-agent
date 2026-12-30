"""Use cases: what the agent is for, with its tools and files. Everyone in a tenant can use them.
Only an admin can add or change one.
"""

from typing import Annotated, Any
from uuid import UUID, uuid4

import asyncpg
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, StringConstraints

from agent_runtime.api.deps import AdminDep, PrincipalDep, ResourcesDep
from agent_runtime.auth import Principal
from agent_runtime.runs import lifecycle

router = APIRouter(prefix="/use-cases", tags=["use cases"])


class UseCase(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    instructions: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=10_000)
    ] = Field(description="What the agent is for. The general rules are added to it")
    tools: list[str] = Field(min_length=1, description="Such as files:run_python")
    file_ids: list[UUID] = Field(
        default=[], max_length=20, description="Files that every chat of this use case can read"
    )


@router.get("")
async def list_use_cases(principal: PrincipalDep, resources: ResourcesDep) -> list[dict[str, Any]]:
    """The built-in use case, or the tenant's version of it, first. Then the tenant's others."""
    return await _read(resources.services.pool, principal)


@router.post("", status_code=201)
async def create(body: UseCase, admin: AdminDep, resources: ResourcesDep) -> dict[str, Any]:
    use_case_id = uuid4()
    async with resources.services.pool.acquire() as conn, conn.transaction():
        try:
            await conn.execute(
                "INSERT INTO use_cases (id, tenant_id, name, instructions) VALUES ($1, $2, $3, $4)",
                use_case_id,
                admin.tenant_id,
                body.name,
                body.instructions,
            )
        except asyncpg.UniqueViolationError as exc:
            raise _name_taken() from exc
        await _save_parts(conn, use_case_id, body, admin)
        [created] = await _read(conn, admin, use_case_id)
    return created


@router.put("/{use_case_id}")
async def update(
    use_case_id: UUID, body: UseCase, admin: AdminDep, resources: ResourcesDep
) -> dict[str, Any]:
    """Replace a use case. Questions that are already being answered keep the old one.

    The built-in use case belongs to every tenant. Changing it makes a version for this tenant,
    with an ID of its own, and moves the tenant's chats to it.
    """
    async with resources.services.pool.acquire() as conn, conn.transaction():
        try:
            use_case_id = await _own_version(conn, use_case_id, body, admin) or use_case_id
            found = await conn.fetchval(
                "UPDATE use_cases SET name = $3, instructions = $4 "
                "WHERE id = $1 AND tenant_id = $2 RETURNING 1",
                use_case_id,
                admin.tenant_id,
                body.name,
                body.instructions,
            )
        except asyncpg.UniqueViolationError as exc:
            raise _name_taken() from exc
        if not found:
            raise HTTPException(404, "Use case not found")
        await conn.execute("DELETE FROM use_case_tools WHERE use_case_id = $1", use_case_id)
        await conn.execute("DELETE FROM use_case_files WHERE use_case_id = $1", use_case_id)
        await _save_parts(conn, use_case_id, body, admin)
        [updated] = await _read(conn, admin, use_case_id)
    return updated


async def _own_version(
    conn: asyncpg.Connection, use_case_id: UUID, body: UseCase, admin: Principal
) -> UUID | None:
    """The tenant's version of a built-in use case, made if needed. None if it is not built in."""
    # The lock is the other half of lifecycle.find_use_case.
    if not await conn.fetchval(
        "SELECT 1 FROM use_cases WHERE id = $1 AND tenant_id IS NULL FOR UPDATE", use_case_id
    ):
        return None
    own = await conn.fetchval(
        "INSERT INTO use_cases (tenant_id, name, instructions, replaces) VALUES ($1, $2, $3, $4) "
        "ON CONFLICT (tenant_id, replaces) DO UPDATE SET name = excluded.name RETURNING id",
        admin.tenant_id,
        body.name,
        body.instructions,
        use_case_id,
    )
    await conn.execute(
        "UPDATE conversations SET use_case_id = $1 WHERE use_case_id = $2 AND tenant_id = $3",
        own,
        use_case_id,
        admin.tenant_id,
    )
    return own


async def _save_parts(
    conn: asyncpg.Connection, use_case_id: UUID, body: UseCase, admin: Principal
) -> None:
    if unknown := set(body.tools) - admin.tools:  # an admin has every tool there is
        raise HTTPException(422, f"Unknown tools: {', '.join(sorted(unknown))}")
    files = await lifecycle.require_ready_files(conn, admin.tenant_id, body.file_ids)
    await conn.executemany(
        "INSERT INTO use_case_tools VALUES ($1, $2)", [(use_case_id, t) for t in set(body.tools)]
    )
    await conn.executemany(
        "INSERT INTO use_case_files VALUES ($1, $2)", [(use_case_id, f) for f in files]
    )


async def _read(
    conn: asyncpg.Connection | asyncpg.Pool, principal: Principal, use_case_id: UUID | None = None
) -> list[dict[str, Any]]:
    rows = await conn.fetch(
        """
        SELECT u.id, u.name, u.instructions, u.tenant_id IS NULL AS built_in,
               ARRAY(SELECT t.tool FROM use_case_tools t
                     WHERE t.use_case_id = u.id ORDER BY t.tool) AS tools,
               ARRAY(SELECT f.id FROM use_case_files uf JOIN files f ON f.id = uf.file_id
                     WHERE uf.use_case_id = u.id AND f.tenant_id = $1 AND f.status <> 'deleted'
                     ORDER BY f.created_at, f.id) AS file_ids
        FROM use_cases u
        WHERE (u.tenant_id IS NULL OR u.tenant_id = $1) AND ($2::uuid IS NULL OR u.id = $2)
          AND NOT EXISTS (SELECT 1 FROM use_cases o WHERE o.replaces = u.id AND o.tenant_id = $1)
        ORDER BY u.tenant_id IS NOT NULL AND u.replaces IS NULL, u.created_at
        """,
        principal.tenant_id,
        use_case_id,
    )
    return [dict(r) for r in rows]


def _name_taken() -> HTTPException:
    return HTTPException(409, "There is already an agent with this name")
