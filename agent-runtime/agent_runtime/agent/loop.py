"""The agent loop.

Each pass does one thing: stop, run one tool call, pause for approval, or call the model. The
result is saved before the next pass, and the next action is worked out only from saved steps.
A fresh run, a run resumed after a crash and a run resumed after approval are the same code.
"""

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import asyncpg

from agent_runtime.agent.context import build_messages, load_files
from agent_runtime.agent.gateway import ToolGateway, ToolResult
from agent_runtime.agent.token_buffer import Interrupted, TokenBuffer
from agent_runtime.agent.tools import ToolRef, load_tools
from agent_runtime.config import Settings
from agent_runtime.jobs import Lease
from agent_runtime.models.base import (
    Model,
    ModelRejected,
    ModelReply,
    ModelUnavailable,
    ToolCall,
    calls_of,
    text_of,
)
from agent_runtime.runs import events, lifecycle
from shared.identity import AllowedFile, Identity

log = logging.getLogger(__name__)

MODEL_RETRY_DELAYS_S = (1, 2, 4, 8)
# They come after the instructions of every use case, whoever wrote those.
RULES = Path(__file__).with_name("rules.md").read_text().strip()


@dataclass(frozen=True)
class AgentRunner:
    model: Model
    settings: Settings

    async def run(self, lease: Lease) -> None:
        run = await self._start(lease)
        if run is not None:
            await _Execution(self, lease, run, await self.gateway(lease.pool, run)).loop()

    async def gateway(self, pool: asyncpg.Pool, run: asyncpg.Record) -> ToolGateway:
        return ToolGateway(
            await load_tools(pool, run["tools"]),
            self.settings.mcp_servers,
            self.settings.internal_token_secret.get_secret_value(),
        )

    async def _start(self, lease: Lease) -> asyncpg.Record | None:
        run = await lease.pool.fetchrow("SELECT * FROM runs WHERE id = $1", lease.ref_id)
        if run is None:  # its chat was deleted just before this job was taken
            async with lease.tx() as conn:
                await lease.complete(conn)
            return None
        tools = None
        if run["context"] is None and run["status"] not in lifecycle.TERMINAL:
            # A network call, so it happens before the transaction. The definitions are saved
            # with the run: a tool server deployed mid-run cannot change what the model was told.
            who = Identity(tenant_id=run["tenant_id"], user_id=run["user_id"], run_id=run["id"])
            gateway = await self.gateway(lease.pool, run)
            tools = await gateway.fetch_definitions(who)
        async with lease.tx() as conn:
            run = await conn.fetchrow("SELECT * FROM runs WHERE id = $1", lease.ref_id)
            if run["status"] in lifecycle.TERMINAL:
                await lease.complete(conn)
                return None
            if run["context"] is None:
                files = await load_files(conn, run["conversation_id"], run["tenant_id"])
                instructions = await conn.fetchval(
                    "SELECT u.instructions FROM use_cases u JOIN conversations c "
                    "ON c.use_case_id = u.id WHERE c.id = $1",
                    run["conversation_id"],
                )
                context = {
                    "system": f"{instructions}\n\n{RULES}",
                    "tools": tools,
                    "messages": await build_messages(
                        conn, run["conversation_id"], files, {tool["name"] for tool in tools}
                    ),
                }
                await conn.execute("UPDATE runs SET context = $2 WHERE id = $1", run["id"], context)
            return await lifecycle.start(conn, run["id"])


class _Execution:
    """One worker's turn at one run."""

    def __init__(
        self, runner: AgentRunner, lease: Lease, run: asyncpg.Record, gateway: ToolGateway
    ):
        self.model = runner.model
        self.settings = runner.settings
        self.lease = lease
        self.run = run
        self.gateway = gateway
        self.steps: list[dict[str, Any]] = []

    async def loop(self) -> None:
        rows = await self.lease.pool.fetch(
            "SELECT * FROM steps WHERE run_id = $1 ORDER BY seq", self.run["id"]
        )
        self.steps = [dict(r) for r in rows]
        while True:
            if await self._cancel_requested():
                return await self._finish("cancelled", "cancelled", self._last_text())
            if limit := self._limit_reached():
                return await self._finish("stopped_by_limit", limit, self._last_text())

            pending = self._pending_calls()
            if pending:
                if not await self._advance_tools(pending):
                    return None  # waiting for the user; this worker is free
            elif await self._call_model():
                return None

    # --- what the saved steps say -------------------------------------------------------

    def _pending_calls(self) -> list[ToolCall]:
        done = {s["tool_call_id"] for s in self.steps if s["kind"] == "tool"}
        last = next((s for s in reversed(self.steps) if s["kind"] == "model"), None)
        return [c for c in calls_of(last["content"]) if c.id not in done] if last else []

    def _messages(self) -> list[dict[str, Any]]:
        results = {s["tool_call_id"]: s["content"] for s in self.steps if s["kind"] == "tool"}
        messages = list(self.run["context"]["messages"])
        for step in self.steps:
            if step["kind"] != "model":
                continue
            messages.append({"role": "assistant", "content": step["content"]})
            messages.append(
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": call.id,
                            "content": _result_text(results[call.id]),
                            "is_error": not results[call.id]["ok"],
                        }
                        for call in calls_of(step["content"])
                    ],
                }
            )
        return messages

    def _last_text(self) -> str:
        texts = (text_of(s["content"]) for s in reversed(self.steps) if s["kind"] == "model")
        return next((t for t in texts if t), "")

    def _seconds_left(self) -> float:
        # Counts work only. Hours spent waiting for approval add nothing.
        used = sum(s["duration_ms"] for s in self.steps) / 1000
        return self.settings.run_time_limit_s - used

    def _limit_reached(self) -> str | None:
        if len(self.steps) >= self.settings.run_step_limit:
            return "step_limit"
        if self._seconds_left() <= 0:
            return "time_limit"
        if sum(s["cost_usd"] for s in self.steps) >= self.settings.run_cost_limit_usd:
            return "cost_limit"
        return None

    async def _cancel_requested(self) -> bool:
        return await self.lease.pool.fetchval(
            "SELECT cancel_requested FROM runs WHERE id = $1", self.run["id"]
        )

    # --- model --------------------------------------------------------------------------

    async def _call_model(self) -> bool:
        """Returns True when the run has ended."""
        started = time.monotonic()
        number = len(self.steps) + 1
        failures = 0
        while True:
            output = TokenBuffer(self.lease, number)
            await output.reset_if_needed()
            try:
                async with asyncio.timeout(self._seconds_left() - (time.monotonic() - started)):
                    reply = await self._stream(output)
                break
            except TimeoutError:
                await self._finish("stopped_by_limit", "time_limit", output.text)
                return True
            except Interrupted:
                await self._finish("cancelled", "cancelled", output.text)
                return True
            except ModelRejected as exc:
                log.error("model rejected run %s: %s", self.run["id"], exc)
                await self._finish("failed", "internal_error")
                return True
            except ModelUnavailable as exc:
                log.warning("model unavailable for run %s: %s", self.run["id"], exc)
                if failures == len(MODEL_RETRY_DELAYS_S):
                    await self._finish("failed", "model_unavailable")
                    return True
                await asyncio.sleep(MODEL_RETRY_DELAYS_S[failures])
                failures += 1

        step = {
            "kind": "model",
            "name": reply.model or self.model.name,
            "tool_call_id": None,
            "content": reply.content,
            "input_tokens": reply.input_tokens,
            "output_tokens": reply.output_tokens,
            "cost_usd": self._cost(reply),
            "duration_ms": int((time.monotonic() - started) * 1000),
        }
        text = text_of(reply.content)
        async with self.lease.tx() as conn:
            await self._save_step(conn, step)
            if reply.stop == "tool_use":
                return False
            if reply.stop == "end":
                outcome = ("completed", "answered", text)
            elif reply.stop == "refused":
                outcome = ("completed", "refused", "")
            else:
                outcome = ("stopped_by_limit", "output_limit", text)
            await lifecycle.finish(conn, self.run["id"], *outcome, self._citations(text))
            await self.lease.complete(conn)
            return True

    async def _stream(self, output: "TokenBuffer") -> ModelReply:
        reply = await self.model.stream(
            self.run["context"]["system"],
            self._messages(),
            self.run["context"]["tools"],
            output.write,
        )
        await output.flush()
        return reply

    def _cost(self, reply: ModelReply) -> Decimal:
        return (
            reply.input_tokens * self.settings.input_price
            + reply.output_tokens * self.settings.output_price
        ) / 1_000_000

    # --- tools --------------------------------------------------------------------------

    async def _advance_tools(self, pending: list[ToolCall]) -> bool:
        """Finish one call. Returns False if every remaining call needs the user first."""
        rows = await self.lease.pool.fetch(
            "SELECT tool_call_id, status FROM approvals WHERE run_id = $1", self.run["id"]
        )
        decisions = {r["tool_call_id"]: r["status"] for r in rows}
        for call in pending:
            checked = self.gateway.check(call.name, call.input, self.run["context"]["tools"])
            if isinstance(checked, ToolResult):
                await self._record_tool(call, checked, 0)
                return True
            if not checked.needs_approval or decisions.get(call.id) == "approved":
                await self._execute(call, checked)
                return True
            if decisions.get(call.id) == "rejected":
                rejected = ToolResult.error("REJECTED_BY_USER", "The user said no. Do not retry.")
                await self._record_tool(call, rejected, 0)
                return True
        await self._pause(pending)
        return False

    async def _execute(self, call: ToolCall, ref: ToolRef) -> None:
        async with self.lease.tx() as conn:
            await events.append(
                conn, self.run["id"], "tool_started", {"tool": call.name, "input": call.input}
            )
        # Loaded for every call, so a file deleted mid-run stops being readable at once.
        files = await load_files(
            self.lease.pool, self.run["conversation_id"], self.run["tenant_id"]
        )
        who = Identity(
            tenant_id=self.run["tenant_id"],
            user_id=self.run["user_id"],
            run_id=self.run["id"],
            tool_call_id=call.id,
            tools=self.run["tools"],
            files=[
                AllowedFile(
                    id=f.id,
                    name=f.name,
                    capabilities=f.capabilities,
                    sheets=f.details.get("sheets", []),
                )
                for f in files
            ],
        )
        started = time.monotonic()
        result = await self.gateway.execute(ref, call.input, who)
        await self._record_tool(call, result, int((time.monotonic() - started) * 1000))

    async def _record_tool(self, call: ToolCall, result: ToolResult, duration_ms: int) -> None:
        step = {
            "kind": "tool",
            "name": call.name[:100],
            "tool_call_id": call.id,
            "content": {"input": call.input} | result.model_dump(),
            "input_tokens": 0,
            "output_tokens": 0,
            "cost_usd": Decimal(0),
            "duration_ms": duration_ms,
        }
        async with self.lease.tx() as conn:
            await self._save_step(conn, step)
            await events.append(
                conn,
                self.run["id"],
                "tool_finished",
                {
                    "tool": call.name,
                    "ok": result.ok,
                    "error_code": result.error_code,
                    "sources": [c.label for c in result.citations],
                    "duration_ms": duration_ms,
                },
            )

    async def _pause(self, calls: list[ToolCall]) -> None:
        async with self.lease.tx() as conn:
            await lifecycle.pause(conn, self.run["id"], calls, self.settings.approval_ttl_s)
            await self.lease.complete(conn)

    # --- saving -------------------------------------------------------------------------

    async def _save_step(self, conn: asyncpg.Connection, step: dict[str, Any]) -> None:
        await conn.execute(
            "INSERT INTO steps (run_id, seq, kind, name, tool_call_id, content, input_tokens, "
            "output_tokens, cost_usd, duration_ms) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)",
            self.run["id"],
            len(self.steps) + 1,
            *step.values(),
        )
        self.steps.append(step)

    async def _finish(self, status: str, stop_reason: str, text: str = "") -> None:
        async with self.lease.tx() as conn:
            await lifecycle.finish(
                conn, self.run["id"], status, stop_reason, text, self._citations(text)
            )
            await self.lease.complete(conn)

    def _citations(self, text: str) -> list[dict[str, Any]]:
        """Only sources a tool really returned and the answer really names.

        Rows chosen for the user are always included: showing them was the point of the call.
        """
        if not text:
            return []
        seen: dict[str, dict[str, Any]] = {}
        for step in self.steps:
            for c in step["content"]["citations"] if step["kind"] == "tool" else ():
                # The rows chosen for the user win over the whole sheet, in any order of calls.
                if c.get("filters") or not seen.get(c["label"], {}).get("filters"):
                    seen[c["label"]] = c
        # The lookahead stops "page 1" from matching inside "page 12".
        return [
            c
            for label, c in seen.items()
            if c.get("filters") or re.search(re.escape(label) + r"(?![\d-])", text)
        ]


def _result_text(content: dict[str, Any]) -> str:
    return content["content"] if content["ok"] else f"{content['error_code']}: {content['content']}"
