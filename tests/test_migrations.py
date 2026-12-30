"""An existing database moves to the new version without losing files."""

import asyncpg

from agent_runtime.services import MIGRATIONS

STEPS = [path.read_text() for path in sorted(MIGRATIONS.glob("*.sql"))]


async def test_old_files_are_ingested_again(database_urls):
    base, _ = database_urls["runtime"].rsplit("/", 1)
    conn = await asyncpg.connect(f"{base}/tools")
    await conn.execute("CREATE DATABASE upgrade")
    await conn.close()

    conn = await asyncpg.connect(f"{base}/upgrade")
    for step in STEPS[:2]:
        await conn.execute(step)
    await conn.execute(
        """
        INSERT INTO files (id, tenant_id, owner_id, name, kind, size_bytes, sha256, status)
        VALUES (gen_random_uuid(), 't', 'u', 'a.xlsx', 'excel', 1, 'x', 'ready'),
               (gen_random_uuid(), 't', 'u', 'b.txt', 'text', 1, 'x', 'deleted')
        """
    )
    await conn.execute(STEPS[2])
    found = await conn.fetch("SELECT name, status FROM files ORDER BY name")
    assert [tuple(r) for r in found] == [("a.xlsx", "queued"), ("b.txt", "deleted")]
    assert await conn.fetchval("SELECT count(*) FROM jobs WHERE kind = 'ingest'") == 1
    await conn.close()
