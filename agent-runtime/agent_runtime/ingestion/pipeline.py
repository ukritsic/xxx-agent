"""Turn an uploaded file into something a tool can use, and undo that on deletion."""

import asyncio
import logging
from pathlib import Path

from agent_runtime.ingestion.errors import IngestError
from agent_runtime.ingestion.spreadsheet import describe_csv, describe_excel
from agent_runtime.ingestion.text import parse_pdf, parse_text
from agent_runtime.jobs import Lease
from shared.identity import Identity
from shared.search import SearchClient
from shared.storage import FileStore, sandbox_name

log = logging.getLogger(__name__)


class Ingestion:
    def __init__(self, store: FileStore, search: SearchClient, max_pages: int):
        self._store = store
        self._search = search
        self._max_pages = max_pages

    async def ingest(self, lease: Lease) -> None:
        file_id = lease.ref_id
        async with lease.tx() as conn:
            file = await conn.fetchrow(
                "UPDATE files SET status = 'processing' "
                "WHERE id = $1 AND status IN ('queued', 'processing') RETURNING *",
                file_id,
            )
            if file is None:  # deleted before we started
                await lease.complete(conn)
                return
        try:
            capabilities, details = await self._process(file)
        except IngestError as exc:
            await self.fail(lease, str(exc))
            return
        async with lease.tx() as conn:
            kept = await conn.fetchval(
                "UPDATE files SET status = 'ready', capabilities = $2, details = $3 "
                "WHERE id = $1 AND status = 'processing' RETURNING 1",
                file_id,
                capabilities,
                details,
            )
            await lease.complete(conn)
        if not kept:  # deleted while we were working
            await self._erase(file)

    async def _process(self, file) -> tuple[list[str], dict]:
        async with self._store.open_local(file["id"]) as path:
            return await self._read(file, path)

    async def _read(self, file, path: Path) -> tuple[list[str], dict]:
        if file["kind"] in ("excel", "csv"):
            # Only the layout is kept. The cells stay in the file, and the sandbox reads them.
            describe = describe_excel if file["kind"] == "excel" else describe_csv
            name = sandbox_name(file["id"], file["name"])
            return ["run_python", "show_rows"], await asyncio.to_thread(describe, path, name)
        if file["kind"] == "pdf":
            chunks, details = await asyncio.to_thread(parse_pdf, path, self._max_pages)
        else:
            chunks, details = await asyncio.to_thread(parse_text, path)
        await self._search.replace_file(_owner(file), file["id"], chunks)
        return ["search_document"], details | {"chunks": len(chunks)}

    async def fail(self, lease: Lease, message: str) -> None:
        async with lease.tx() as conn:
            await conn.execute(
                "UPDATE files SET status = 'failed', error = $2 "
                "WHERE id = $1 AND status <> 'deleted'",
                lease.ref_id,
                message,
            )
            await lease.complete(conn, "failed")

    async def purge(self, lease: Lease) -> None:
        await self._erase(
            await lease.pool.fetchrow("SELECT * FROM files WHERE id = $1", lease.ref_id)
        )
        async with lease.tx() as conn:
            await lease.complete(conn)

    async def _erase(self, file) -> None:
        await self._search.delete_file(_owner(file), file["id"])
        await self._store.delete(file["id"])


def _owner(file) -> Identity:
    return Identity(tenant_id=file["tenant_id"], user_id=file["owner_id"])
