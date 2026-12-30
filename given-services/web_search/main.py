"""Web search stand-in: made-up pages, realistic delay, and failures on request."""

import asyncio
import json
import random
import re
from pathlib import Path

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings

PAGES = json.loads((Path(__file__).parent / "pages.json").read_text())


class Settings(BaseSettings):
    web_delay_s: float = 1.0
    web_failure_rate: float = 0.0


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)


class FetchRequest(BaseModel):
    url: str


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings or Settings()
    app = FastAPI(title="Web search API (stand-in)")

    async def behave_like_the_web() -> None:
        await asyncio.sleep(config.web_delay_s)
        if random.random() < config.web_failure_rate:  # noqa: S311 - not security
            raise HTTPException(502, "The page did not answer")

    @app.post("/search")
    async def search(body: SearchRequest) -> dict:
        await behave_like_the_web()
        words = set(re.findall(r"\w{4,}", body.query.lower()))
        scored = [(sum(w in f"{p['title']} {p['text']}".lower() for w in words), p) for p in PAGES]
        found = [p for score, p in sorted(scored, key=lambda s: -s[0]) if score]
        return {
            "results": [
                {"title": p["title"], "url": p["url"], "snippet": p["text"][:120]} for p in found
            ]
        }

    @app.post("/fetch")
    async def fetch(body: FetchRequest) -> dict:
        await behave_like_the_web()
        page = next((p for p in PAGES if p["url"] == body.url), None)
        if page is None:
            raise HTTPException(404, "Page not found")
        return page

    @app.get("/healthz")
    async def healthz() -> dict:
        return {"status": "ok"}

    return app
