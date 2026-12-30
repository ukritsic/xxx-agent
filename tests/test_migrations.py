"""An existing database moves to the new version without losing files."""

import asyncpg

from agent_runtime.runs.lifecycle import DEFAULT_USE_CASE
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

    # Spreadsheets that are already there can be filtered without a new upload.
    await conn.execute("UPDATE files SET capabilities = '{run_python}' WHERE name = 'a.xlsx'")
    for step in STEPS[3:6]:
        await conn.execute(step)
    await conn.execute("INSERT INTO members VALUES ('eve@t.example', 't', 'reader')")
    await conn.execute(
        """
        INSERT INTO conversations (id, tenant_id, user_id, use_case, title)
        VALUES (gen_random_uuid(), 't', 'u', 'file_assistant', 'An old chat')
        """
    )
    for step in STEPS[6:]:
        await conn.execute(step)
    found = await conn.fetch("SELECT capabilities FROM files ORDER BY name")
    assert [r["capabilities"] for r in found] == [["run_python", "show_rows"], []]
    roles = await conn.fetch("SELECT role FROM role_tools WHERE tool = 'files:show_rows'")
    assert [r["role"] for r in roles] == ["analyst"]

    # The demo users become admins, and nobody else.
    found = await conn.fetch("SELECT email, role FROM members ORDER BY email")
    assert [tuple(r) for r in found] == [
        ("admin_t1@t1.example", "admin"),
        ("admin_t2@t2.example", "admin"),
        ("eve@t.example", "reader"),
    ]
    # An old chat goes on with the use case that was in code.
    chat = await conn.fetchrow(
        "SELECT c.title, u.id, u.name FROM conversations c JOIN use_cases u ON u.id = c.use_case_id"
    )
    assert tuple(chat) == ("An old chat", DEFAULT_USE_CASE, "File assistant")
    await conn.close()
