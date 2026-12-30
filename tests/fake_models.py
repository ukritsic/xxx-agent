"""Stands in for LiteLLM in the tests: a rule-based chat model and simple embeddings, in LiteLLM's
format. No key and no network.
"""

import asyncio
import hashlib
import json
import math
import re
import time
from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from tests import demo_model

EMBEDDING = "test-embedding"
DIMENSIONS = 768


def create_app() -> FastAPI:
    app = FastAPI(title="Fake LiteLLM")

    @app.post("/v1/chat/completions")
    async def chat(request: Request) -> Response:
        body = await request.json()
        if body.get("model") != demo_model.NAME:
            return _unknown(body)
        tools = [t["function"]["name"] for t in body.get("tools", [])]
        block = demo_model.reply(body["messages"], tools)
        return StreamingResponse(_as_chunks(block), media_type="text/event-stream")

    @app.post("/v1/embeddings")
    async def embeddings(request: Request) -> Response:
        body = await request.json()
        if body.get("model") != EMBEDDING:
            return _unknown(body)
        vectors = [_embed(text) for text in body["input"]]
        rows = [{"object": "embedding", "index": i, "embedding": v} for i, v in enumerate(vectors)]
        usage = {"prompt_tokens": 0, "total_tokens": 0}
        reply = {"object": "list", "model": body["model"], "data": rows, "usage": usage}
        return JSONResponse(reply)

    return app


def _embed(text: str) -> list[float]:
    """Similar spelling gives similar vectors."""
    vector = [0.0] * DIMENSIONS
    text = text.lower()
    for i in range(len(text) - 2):
        digest = hashlib.blake2b(text[i : i + 3].encode(), digest_size=4).digest()
        vector[int.from_bytes(digest) % DIMENSIONS] += 1
    norm = math.sqrt(sum(v * v for v in vector)) or 1
    return [v / norm for v in vector]


def _unknown(body: dict[str, Any]) -> Response:
    message = f"There is no model called {body.get('model')}"
    return JSONResponse({"error": {"message": message, "type": "invalid_request_error"}}, 404)


async def _as_chunks(block: dict[str, Any]) -> AsyncIterator[str]:
    """The same chunks a real model streams, so callers cannot tell the difference."""
    common = {
        "id": f"chatcmpl-{uuid4().hex}",
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": demo_model.NAME,
    }

    def chunk(delta: dict[str, Any], finish: str | None = None) -> str:
        choices = [{"index": 0, "delta": delta, "finish_reason": finish}]
        return f"data: {json.dumps(common | {'choices': choices}, ensure_ascii=False)}\n\n"

    yield chunk({"role": "assistant", "content": ""})
    if block["type"] == "text":
        for word in re.findall(r"\s*\S+\s*", block["text"]):
            yield chunk({"content": word})
            await asyncio.sleep(0.02)
        yield chunk({}, "stop")
    else:
        arguments = json.dumps(block["input"], ensure_ascii=False)
        function = {"name": block["name"], "arguments": arguments}
        call = {"index": 0, "id": block["id"], "type": "function", "function": function}
        yield chunk({"tool_calls": [call]})
        yield chunk({}, "tool_calls")
    usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}  # rules use no tokens
    yield f"data: {json.dumps(common | {'choices': [], 'usage': usage})}\n\n"
    yield "data: [DONE]\n\n"
