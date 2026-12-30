"""Builds the model input: earlier messages, the files in this chat, and the question."""

import json
from collections.abc import Collection
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import asyncpg

HISTORY_MESSAGES = 20
HISTORY_CHARS = 40_000


@dataclass(frozen=True)
class FileRef:
    id: UUID
    name: str
    capabilities: list[str]
    details: dict[str, Any]


async def load_files(conn, conversation_id: UUID, tenant_id: str) -> list[FileRef]:
    """The files added to the chat, and the ones its use case has now."""
    rows = await conn.fetch(
        """
        SELECT f.id, f.name, f.capabilities, f.details
        FROM files f
        WHERE f.tenant_id = $2 AND f.status = 'ready' AND f.id IN (
            SELECT file_id FROM conversation_files WHERE conversation_id = $1
            UNION
            SELECT u.file_id FROM use_case_files u
            JOIN conversations c ON c.use_case_id = u.use_case_id WHERE c.id = $1
        )
        ORDER BY f.created_at, f.id
        """,
        conversation_id,
        tenant_id,
    )
    return [FileRef(**dict(r)) for r in rows]


async def build_messages(
    conn: asyncpg.Connection, conversation_id: UUID, files: list[FileRef], tools: Collection[str]
) -> list[dict[str, Any]]:
    rows = await conn.fetch(
        "SELECT role, content FROM messages WHERE conversation_id = $1 ORDER BY seq DESC LIMIT $2",
        conversation_id,
        HISTORY_MESSAGES + 1,
    )
    question, history = rows[0], rows[1:]
    kept: list[dict[str, Any]] = []
    size = 0
    for row in history:
        size += len(row["content"])
        if size > HISTORY_CHARS:
            break
        kept.insert(0, {"role": row["role"], "content": row["content"]})
    while kept and kept[0]["role"] != "user":  # a conversation must open with the user
        kept.pop(0)

    # File names, headers and cell values come from users, so they sit in the user turn as
    # data and never in the system prompt.
    text = f"<files>\n{describe_files(files, tools)}\n</files>\n\n{question['content']}"
    return [*kept, {"role": "user", "content": text}]


def describe_files(files: list[FileRef], tools: Collection[str]) -> str:
    entries = [
        {
            "file_id": str(f.id),
            "name": f.name,
            "use_tools": [tool for tool in f.capabilities if tool in tools],
        }
        | ({"sheets": f.details["sheets"]} if "sheets" in f.details else {})
        for f in files
    ]
    # Escaping "<" stops a file name or cell from closing the <files> block.
    return json.dumps(entries, ensure_ascii=False).replace("<", "\\u003c")
