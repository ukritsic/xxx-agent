"""Index every document again, after the embedding model changes. The worker does the work.

A new model gets its own Qdrant collection, so old and new vectors never mix.
Run it with: python -m agent_runtime.reindex
"""

import asyncio

import asyncpg

from agent_runtime.config import Settings


async def requeue(conn: asyncpg.Connection) -> int:
    done = await conn.execute(
        """
        WITH again AS (
            UPDATE files SET status = 'queued'
            WHERE status = 'ready' AND 'search_document' = ANY(capabilities) RETURNING id
        )
        INSERT INTO jobs (kind, ref_id) SELECT 'ingest', id FROM again
        """
    )
    return int(done.split()[-1])


async def main() -> None:
    conn = await asyncpg.connect(Settings().database_url.get_secret_value())
    print(f"{await requeue(conn)} documents queued")
    await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
