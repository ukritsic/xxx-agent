"""Streams the model's text to the client while it is being written."""

import time

from agent_runtime.jobs import Lease
from agent_runtime.runs import events

FLUSH_S = 0.08


class Interrupted(Exception):
    """The user cancelled while the model was still writing."""


class TokenBuffer:
    """Groups tokens into small batches, so streaming does not mean one write per token."""

    def __init__(self, lease: Lease, step: int):
        self._lease = lease
        self._step = step
        self._pending = ""
        self._flushed_at = time.monotonic()
        self.text = ""

    async def reset_if_needed(self) -> None:
        """Tell the client to drop text from an earlier attempt at this same step."""
        async with self._lease.tx() as conn:
            last = await conn.fetchrow(
                "SELECT type, data FROM run_events WHERE run_id = $1 ORDER BY seq DESC LIMIT 1",
                self._lease.ref_id,
            )
            if last and last["type"] == "token" and last["data"]["step"] == self._step:
                await events.append(conn, self._lease.ref_id, "step_reset", {"step": self._step})

    async def write(self, text: str) -> None:
        self.text += text
        self._pending += text
        if time.monotonic() - self._flushed_at >= FLUSH_S:
            await self.flush()

    async def flush(self) -> None:
        if not self._pending:
            return
        async with self._lease.tx() as conn:
            await events.append(
                conn, self._lease.ref_id, "token", {"step": self._step, "text": self._pending}
            )
            cancelled = await conn.fetchval(
                "SELECT cancel_requested FROM runs WHERE id = $1", self._lease.ref_id
            )
        self._pending = ""
        self._flushed_at = time.monotonic()
        if cancelled:
            raise Interrupted
