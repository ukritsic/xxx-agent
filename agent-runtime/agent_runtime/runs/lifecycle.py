"""Every way a run changes state. The API and the worker both go through here.

    create   -> queued
    start    queued -> running
    pause    running -> waiting_for_user
    decide   waiting_for_user -> queued, after the last decision
    cancel   waiting_for_user -> cancelled. A running run is only asked to stop
    expire   waiting_for_user -> expired
    finish   any of these -> completed, stopped_by_limit, failed, cancelled or expired
    delete   any state -> gone, together with its chat

A change and its events are saved in one transaction, by whoever holds the run's row lock.
"""

from collections.abc import Collection
from typing import Any
from uuid import UUID, uuid4

import asyncpg

from agent_runtime import jobs
from agent_runtime.auth import Principal
from agent_runtime.models.base import ToolCall
from agent_runtime.runs import events

DEFAULT_USE_CASE = UUID("00000000-0000-4000-8000-000000000001")  # built in, see 008_use_cases.sql
TERMINAL = ("completed", "stopped_by_limit", "failed", "cancelled", "expired")

NOTICES = {
    "step_limit": "I stopped because this run reached its step limit.",
    "time_limit": "I stopped because this run reached its time limit.",
    "cost_limit": "I stopped because this run reached its cost limit.",
    "output_limit": "The answer was cut off because it was too long.",
    "refused": "I can't help with this request.",
    "model_unavailable": "The AI service is not available right now. Please try again.",
    "internal_error": "Something went wrong on our side. Please try again.",
    "cancelled": "Stopped at your request.",
    "approval_expired": "The approval request expired, so nothing was done.",
}


class NotFound(Exception):
    """It does not exist, or it belongs to somebody else."""


class Conflict(Exception):
    """Not possible in the current state."""


class NotAllowed(Exception):
    """The user does not have the permission."""


async def require_ready_files(
    conn: asyncpg.Connection, tenant_id: str, file_ids: Collection[UUID]
) -> set[UUID]:
    """The IDs without repeats. Raises unless each is a file of the tenant that can be used."""
    ids = set(file_ids)
    rows = await conn.fetch(
        "SELECT id, name, status FROM files WHERE id = ANY($1::uuid[]) AND tenant_id = $2 "
        "AND status <> 'deleted'",
        list(ids),
        tenant_id,
    )
    if len(rows) != len(ids):
        raise NotFound("File not found")
    for row in rows:
        if row["status"] != "ready":
            raise Conflict(f"{row['name']} is not ready (status: {row['status']})")
    return ids


async def find_use_case(conn: asyncpg.Connection, tenant_id: str, use_case_id: UUID) -> UUID:
    """The use case for a new chat: the tenant's own version, if it changed a built-in one."""
    # The lock makes an admin's first change wait, so it also moves the chat that is starting.
    found = await conn.fetchval(
        "SELECT id FROM use_cases WHERE id = $1 AND (tenant_id IS NULL OR tenant_id = $2) "
        "FOR KEY SHARE",
        use_case_id,
        tenant_id,
    )
    if found is None:
        raise NotFound("Use case not found")
    own = await conn.fetchval(
        "SELECT id FROM use_cases WHERE replaces = $1 AND tenant_id = $2", use_case_id, tenant_id
    )
    return own or found


async def create(
    conn: asyncpg.Connection,
    principal: Principal,
    question: str,
    file_ids: Collection[UUID],
    use_case_id: UUID,
    conversation_id: UUID | None = None,
) -> UUID:
    """Save the question and queue a run for it. Without a conversation, start a new one."""
    who = (principal.tenant_id, principal.user_id)
    ids = await require_ready_files(conn, principal.tenant_id, file_ids)

    if conversation_id is None:
        use_case_id = await find_use_case(conn, principal.tenant_id, use_case_id)
        conversation_id = uuid4()
        await conn.execute(
            "INSERT INTO conversations (id, tenant_id, user_id, use_case_id, title) "
            "VALUES ($1, $2, $3, $4, $5)",
            conversation_id,
            *who,
            use_case_id,
            question.strip()[:80],
        )
    else:
        use_case_id = await conn.fetchval(
            "SELECT use_case_id FROM conversations "
            "WHERE id = $1 AND tenant_id = $2 AND user_id = $3 FOR NO KEY UPDATE",
            conversation_id,
            *who,
        )
        if use_case_id is None:
            raise NotFound("Conversation not found")

    await conn.executemany(
        "INSERT INTO conversation_files VALUES ($1, $2) ON CONFLICT DO NOTHING",
        [(conversation_id, i) for i in ids],
    )
    run_id = uuid4()
    try:
        # The worker has no user token, so the run carries its tools: those of the use case that
        # this user may use.
        await conn.execute(
            "INSERT INTO runs (id, conversation_id, tenant_id, user_id, tools) "
            "VALUES ($1, $2, $3, $4, ARRAY(SELECT tool FROM use_case_tools "
            "WHERE use_case_id = $5 AND tool = ANY($6::text[]) ORDER BY tool))",
            run_id,
            conversation_id,
            *who,
            use_case_id,
            list(principal.tools),
        )
    except asyncpg.UniqueViolationError as exc:
        if exc.constraint_name != "one_active_run":
            raise
        raise Conflict("This chat is still working on the last question") from exc
    await conn.execute(
        "INSERT INTO messages (id, conversation_id, run_id, seq, role, content) "
        "SELECT $1::uuid, $2::uuid, $3::uuid, COALESCE(MAX(seq), 0) + 1, 'user', $4::text "
        "FROM messages WHERE conversation_id = $2",
        uuid4(),
        conversation_id,
        run_id,
        question,
    )
    await events.append(
        conn,
        run_id,
        "run_started",
        {"run_id": str(run_id), "conversation_id": str(conversation_id)},
    )
    await jobs.enqueue(conn, "run", run_id)
    return run_id


async def owned(
    conn: asyncpg.Connection | asyncpg.Pool, run_id: UUID, principal: Principal, lock: bool = False
) -> asyncpg.Record:
    row = await conn.fetchrow(
        "SELECT * FROM runs WHERE id = $1 AND tenant_id = $2 AND user_id = $3"  # noqa: S608
        + (" FOR UPDATE" if lock else ""),
        run_id,
        principal.tenant_id,
        principal.user_id,
    )
    if row is None:
        raise NotFound("Run not found")
    return row


async def start(conn: asyncpg.Connection, run_id: UUID) -> asyncpg.Record:
    return await conn.fetchrow(
        "UPDATE runs SET status = 'running' WHERE id = $1 RETURNING *", run_id
    )


async def pause(
    conn: asyncpg.Connection, run_id: UUID, calls: Collection[ToolCall], ttl_s: float
) -> None:
    """Ask the user to approve these calls. No worker holds the run while it waits."""
    for call in calls:
        row = await conn.fetchrow(
            "INSERT INTO approvals (id, run_id, tool_call_id, tool, arguments, expires_at) "
            "VALUES ($1, $2, $3, $4, $5, now() + $6 * interval '1 second') "
            "ON CONFLICT (run_id, tool_call_id) DO NOTHING RETURNING id, expires_at",
            uuid4(),
            run_id,
            call.id,
            call.name,
            call.input,
            ttl_s,
        )
        if row:
            await events.append(
                conn,
                run_id,
                "approval_required",
                {
                    "approval_id": str(row["id"]),
                    "tool": call.name,
                    "input": call.input,
                    "expires_at": row["expires_at"].isoformat(),
                },
            )
    await conn.execute("UPDATE runs SET status = 'waiting_for_user' WHERE id = $1", run_id)


async def decide(
    conn: asyncpg.Connection,
    run_id: UUID,
    approval_id: UUID,
    approved: bool,
    principal: Principal,
) -> str:
    """Approve or reject one call. After the last decision the run is queued again."""
    run = await owned(conn, run_id, principal, lock=True)
    if approved:
        # Checked against today's token: the permission may be gone since the question.
        tool = await conn.fetchval(
            "SELECT tool FROM approvals WHERE id = $1 AND run_id = $2", approval_id, run_id
        )
        if any(p.split(":")[1] == tool and p not in principal.tools for p in run["tools"]):
            raise NotAllowed(f"You no longer have permission to use {tool}")
    status = "approved" if approved else "rejected"
    decided = await conn.fetchval(
        "UPDATE approvals SET status = $3, decided_at = now() WHERE id = $1 AND run_id = $2 "
        "AND status = 'pending' AND expires_at > now() RETURNING 1",
        approval_id,
        run_id,
        status,
    )
    if not decided:
        raise Conflict("There is no pending approval with this ID")
    waiting = await conn.fetchval(
        "SELECT COUNT(*) FROM approvals WHERE run_id = $1 AND status = 'pending'", run_id
    )
    if waiting == 0:
        await conn.execute("UPDATE runs SET status = 'queued' WHERE id = $1", run_id)
        await jobs.enqueue(conn, "run", run_id)
    return status


async def cancel(conn: asyncpg.Connection, run_id: UUID, principal: Principal) -> None:
    run = await owned(conn, run_id, principal, lock=True)
    if run["status"] == "waiting_for_user":  # no worker holds it, so end it here
        await conn.execute(
            "UPDATE approvals SET status = 'cancelled', decided_at = now() "
            "WHERE run_id = $1 AND status = 'pending'",
            run_id,
        )
        await finish(conn, run_id, "cancelled", "cancelled")
    else:
        await conn.execute("UPDATE runs SET cancel_requested = true WHERE id = $1", run_id)


async def delete_conversation(
    conn: asyncpg.Connection, conversation_id: UUID, principal: Principal
) -> None:
    """Erase a chat with everything in it, also while a worker is answering."""
    who = (principal.tenant_id, principal.user_id)
    # Runs, then jobs, then the chat: the order the worker locks them in.
    runs = await conn.fetch(
        "SELECT id FROM runs WHERE conversation_id = $1 AND tenant_id = $2 AND user_id = $3 "
        "ORDER BY id FOR UPDATE",
        conversation_id,
        *who,
    )
    # Without its job, a worker has lost its lease and stops before it saves anything more.
    await conn.execute(
        "DELETE FROM jobs WHERE kind = 'run' AND ref_id = ANY($1::uuid[])", [r["id"] for r in runs]
    )
    deleted = await conn.fetchval(
        "DELETE FROM conversations WHERE id = $1 AND tenant_id = $2 AND user_id = $3 RETURNING 1",
        conversation_id,
        *who,
    )
    if not deleted:
        raise NotFound("Conversation not found")


async def expire_approvals(pool: asyncpg.Pool) -> None:
    """End every run whose user did not answer in time."""
    due = await pool.fetch(
        "SELECT DISTINCT run_id FROM approvals WHERE status = 'pending' AND expires_at < now()"
    )
    for row in due:
        async with pool.acquire() as conn, conn.transaction():
            # The same lock the approval endpoint takes, so only one of them can win.
            status = await conn.fetchval(
                "SELECT status FROM runs WHERE id = $1 FOR UPDATE", row["run_id"]
            )
            expired = await conn.execute(
                "UPDATE approvals SET status = 'expired', decided_at = now() "
                "WHERE run_id = $1 AND status = 'pending' AND expires_at < now()",
                row["run_id"],
            )
            if status == "waiting_for_user" and expired != "UPDATE 0":
                await finish(conn, row["run_id"], "expired", "approval_expired")


async def finish(
    conn: asyncpg.Connection,
    run_id: UUID,
    status: str,
    stop_reason: str,
    text: str = "",
    citations: list[dict[str, Any]] | None = None,
) -> None:
    """End a run: message, status and final event together. Needs the run's row lock."""
    notice = NOTICES.get(stop_reason)
    answer = "\n\n".join(part for part in (text.strip(), notice) if part)
    conversation_id = await conn.fetchval(
        "UPDATE runs SET status = $2, stop_reason = $3, finished_at = now() "
        "WHERE id = $1 RETURNING conversation_id",
        run_id,
        status,
        stop_reason,
    )
    await conn.execute(
        "INSERT INTO messages (id, conversation_id, run_id, seq, role, content, citations) "
        "SELECT $1::uuid, $2::uuid, $3::uuid, COALESCE(MAX(seq), 0) + 1, 'assistant', $4::text, "
        "$5::jsonb FROM messages WHERE conversation_id = $2",
        uuid4(),
        conversation_id,
        run_id,
        answer,
        citations or [],
    )
    usage = await conn.fetchrow(
        "SELECT COUNT(*) AS steps, COALESCE(SUM(input_tokens), 0) AS input_tokens, "
        "COALESCE(SUM(output_tokens), 0) AS output_tokens, "
        "COALESCE(SUM(cost_usd), 0)::text AS cost_usd FROM steps WHERE run_id = $1",
        run_id,
    )
    await events.append(
        conn,
        run_id,
        "done",
        {
            "status": status,
            "stop_reason": stop_reason,
            "answer": answer,
            "citations": citations or [],
            "usage": dict(usage),
        },
    )
