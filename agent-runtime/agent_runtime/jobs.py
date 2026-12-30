"""A durable job queue in PostgreSQL.

A worker holds a job through a lease it must keep renewing. Every state change goes through
`Lease.tx`, which fails if the lease was lost, so a worker that stalled and came back
cannot overwrite the work of the one that replaced it.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import UUID

import asyncpg


class LeaseLost(Exception):
    pass


async def enqueue(conn: asyncpg.Connection, kind: str, ref_id: UUID) -> None:
    await conn.execute("INSERT INTO jobs (kind, ref_id) VALUES ($1, $2)", kind, ref_id)


async def claim(pool: asyncpg.Pool, lease_s: float) -> "Lease | None":
    row = await pool.fetchrow(
        """
        UPDATE jobs SET status = 'running', attempts = attempts + 1,
               lease_token = gen_random_uuid(), lease_until = now() + $1 * interval '1 second'
        WHERE id = (
            SELECT id FROM jobs
            WHERE (status = 'queued' AND available_at <= now())
               OR (status = 'running' AND lease_until < now())
            ORDER BY available_at FOR UPDATE SKIP LOCKED LIMIT 1
        )
        RETURNING id, kind, ref_id, attempts, lease_token
        """,
        lease_s,
    )
    return Lease(pool, **dict(row)) if row else None


@dataclass
class Lease:
    pool: asyncpg.Pool
    id: int
    kind: str
    ref_id: UUID
    attempts: int
    lease_token: UUID

    @asynccontextmanager
    async def tx(self) -> AsyncIterator[asyncpg.Connection]:
        async with self.pool.acquire() as conn, conn.transaction():
            # Lock order is always run, then job. The API locks runs first too.
            if self.kind == "run":
                await conn.execute("SELECT 1 FROM runs WHERE id = $1 FOR UPDATE", self.ref_id)
            held = await conn.fetchval(
                "SELECT 1 FROM jobs WHERE id = $1 AND lease_token = $2 AND status = 'running' "
                "FOR UPDATE",
                self.id,
                self.lease_token,
            )
            if not held:
                raise LeaseLost(f"job {self.id}")
            yield conn

    async def renew(self, lease_s: float) -> bool:
        return bool(
            await self.pool.fetchval(
                "UPDATE jobs SET lease_until = now() + $3 * interval '1 second' "
                "WHERE id = $1 AND lease_token = $2 AND status = 'running' RETURNING 1",
                self.id,
                self.lease_token,
                lease_s,
            )
        )

    async def complete(self, conn: asyncpg.Connection, status: str = "done") -> None:
        await conn.execute(
            "UPDATE jobs SET status = $2, lease_token = NULL WHERE id = $1", self.id, status
        )

    async def release(self, delay_s: float = 0, count_attempt: bool = True) -> None:
        """Put the job back. A clean shutdown does not count as a failed attempt."""
        await self.pool.execute(
            "UPDATE jobs SET status = 'queued', lease_token = NULL, attempts = attempts - $4, "
            "available_at = now() + $3 * interval '1 second' WHERE id = $1 AND lease_token = $2",
            self.id,
            self.lease_token,
            delay_s,
            0 if count_attempt else 1,
        )
