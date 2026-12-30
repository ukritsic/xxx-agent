import asyncio
import hashlib
import logging
from pathlib import PurePath
from typing import Any
from uuid import UUID, uuid4

import asyncpg
from fastapi import APIRouter, HTTPException, UploadFile
from pydantic import TypeAdapter, ValidationError

from agent_runtime import jobs
from agent_runtime.api.deps import PrincipalDep, ResourcesDep
from agent_runtime.auth import Principal
from agent_runtime.ingestion.source import read_source
from shared.storage import FileStoreError
from shared.tables import RowFilter

log = logging.getLogger(__name__)
router = APIRouter(prefix="/files", tags=["files"])

READ_BYTES = 1024 * 1024
FILTERS = TypeAdapter(list[RowFilter])
KINDS = {".pdf": "pdf", ".txt": "text", ".md": "text", ".xlsx": "excel", ".csv": "csv"}
SIGNATURES = {"pdf": b"%PDF-", "excel": b"PK\x03\x04"}
FIELDS = "id, owner_id, name, kind, size_bytes, status, error, capabilities, details, created_at"


@router.post("", status_code=202)
async def upload(file: UploadFile, principal: PrincipalDep, resources: ResourcesDep) -> dict:
    """Store the file and queue it for ingestion. Poll GET /files/{id} until it is ready."""
    # Keep only the last path part, and no control characters, for display and citations.
    raw_name = PurePath((file.filename or "").replace("\\", "/")).name
    name = "".join(c for c in raw_name if c.isprintable())[-200:]
    kind = KINDS.get(PurePath(name).suffix.lower())
    if kind is None:
        raise HTTPException(415, f"Supported files: {', '.join(KINDS)}")

    limit = resources.settings.max_upload_mb * 1024 * 1024
    size, digest = await _check(file, kind, limit)
    file_id = uuid4()
    store = resources.services.store
    try:
        await store.save(file_id, file.file)
        async with resources.services.pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                "INSERT INTO files (id, tenant_id, owner_id, name, kind, size_bytes, sha256) "  # noqa: S608
                f"VALUES ($1, $2, $3, $4, $5, $6, $7) RETURNING {FIELDS}",
                file_id,
                principal.tenant_id,
                principal.user_id,
                name,
                kind,
                size,
                digest,
            )
            await jobs.enqueue(conn, "ingest", file_id)
    except BaseException:
        try:
            await store.delete(file_id)
        except FileStoreError:
            log.warning("file %s may be left in the store without a record", file_id)
        raise
    return _shown(row, principal)


def _shown(row: asyncpg.Record, principal: Principal) -> dict[str, Any]:
    """Colleagues see each other's files, so say which ones the caller may delete."""
    file = dict(row)
    file["mine"] = file.pop("owner_id") == principal.user_id
    file["can_delete"] = file["mine"] or principal.is_admin
    return file


async def _check(file: UploadFile, kind: str, limit: int) -> tuple[int, str]:
    """The size and hash. Refuses a file we cannot use, before anything is stored."""
    digest = hashlib.sha256()
    size = 0
    while block := await file.read(READ_BYTES):
        if size == 0 and not block.startswith(SIGNATURES.get(kind, b"")):
            raise HTTPException(415, "The file content does not match its extension")
        size += len(block)
        if size > limit:
            raise HTTPException(413, f"The limit is {limit // 1024 // 1024} MB")
        digest.update(block)
    if size == 0:
        raise HTTPException(422, "The file is empty")
    await file.seek(0)
    return size, digest.hexdigest()


@router.get("")
async def list_files(principal: PrincipalDep, resources: ResourcesDep) -> list[dict[str, Any]]:
    """Every file of the tenant, whoever uploaded it."""
    rows = await resources.services.pool.fetch(
        f"SELECT {FIELDS} FROM files WHERE tenant_id = $1 "  # noqa: S608
        "AND status <> 'deleted' ORDER BY created_at DESC",
        principal.tenant_id,
    )
    return [_shown(r, principal) for r in rows]


@router.get("/{file_id}")
async def get_file(file_id: UUID, principal: PrincipalDep, resources: ResourcesDep) -> dict:
    row = await resources.services.pool.fetchrow(
        f"SELECT {FIELDS} FROM files WHERE id = $1 AND tenant_id = $2 "  # noqa: S608
        "AND status <> 'deleted'",
        file_id,
        principal.tenant_id,
    )
    if row is None:
        raise HTTPException(404, "File not found")
    return _shown(row, principal)


@router.get("/{file_id}/source")
async def get_source(
    file_id: UUID,
    principal: PrincipalDep,
    resources: ResourcesDep,
    location: str = "",
    filters: str = "[]",
) -> dict[str, Any]:
    """The page, lines or sheet that a citation names, for reading next to the answer.

    `filters` is the citation's own list, as JSON. It chooses the rows of a sheet.
    """
    try:
        wanted = FILTERS.validate_json(filters)
    except ValidationError as exc:
        raise HTTPException(422, "The filters are not valid") from exc
    file = await get_file(file_id, principal, resources)
    if file["status"] != "ready":
        raise HTTPException(404, "File not found")
    try:
        async with resources.services.store.open_local(file_id) as path:
            found = await asyncio.to_thread(
                read_source, path, file["kind"], file["details"], location, wanted
            )
    except FileNotFoundError as exc:  # deleted while we were reading
        raise HTTPException(404, "File not found") from exc
    if found is None:
        raise HTTPException(404, "The file has no such place")
    return {"name": file["name"]} | found


@router.delete("/{file_id}", status_code=202)
async def delete_file(file_id: UUID, principal: PrincipalDep, resources: ResourcesDep) -> dict:
    """Hide the file from every tool now. A job then erases its chunks and stored data.

    Only the person who uploaded a file, or an admin of the tenant, may delete it.
    """
    if not (await get_file(file_id, principal, resources))["can_delete"]:
        raise HTTPException(403, "Only an admin or the person who uploaded this file can delete it")
    async with resources.services.pool.acquire() as conn, conn.transaction():
        found = await conn.fetchval(
            "UPDATE files SET status = 'deleted' WHERE id = $1 AND tenant_id = $2 "
            "AND status <> 'deleted' RETURNING 1",
            file_id,
            principal.tenant_id,
        )
        if not found:
            raise HTTPException(404, "File not found")
        await jobs.enqueue(conn, "purge", file_id)
    return {"id": file_id, "status": "deleted"}
