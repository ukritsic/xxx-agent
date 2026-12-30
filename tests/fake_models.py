"""Stands in for LiteLLM in the tests: simple embeddings, in LiteLLM's format. No key and no
network.
"""

import hashlib
import math
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

EMBEDDING = "test-embedding"
DIMENSIONS = 768


def create_app() -> FastAPI:
    app = FastAPI(title="Fake LiteLLM")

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
