"""Opens a service's own database: applies new migrations, then returns a connection pool."""

import json
from pathlib import Path

import asyncpg


async def open_database(url: str, migrations: Path) -> asyncpg.Pool:
    await migrate(url, migrations)
    return await asyncpg.create_pool(url, init=_init, min_size=1, max_size=10)


async def migrate(url: str, migrations: Path) -> None:
    """Forward only. The lock lets several replicas start at the same time."""
    scripts = _read(migrations)
    conn = await asyncpg.connect(url)
    try:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(727274)")
            await conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                "name TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
            )
            done = {r["name"] for r in await conn.fetch("SELECT name FROM schema_migrations")}
            for name, sql in scripts:
                if name not in done:
                    await conn.execute(sql)
                    await conn.execute("INSERT INTO schema_migrations VALUES ($1)", name)
    finally:
        await conn.close()


def _read(migrations: Path) -> list[tuple[str, str]]:
    return [(path.name, path.read_text()) for path in sorted(migrations.glob("*.sql"))]


async def _init(conn: asyncpg.Connection) -> None:
    await conn.set_type_codec(
        "jsonb",
        encoder=lambda v: json.dumps(v, ensure_ascii=False, default=str),
        decoder=json.loads,
        schema="pg_catalog",
    )
