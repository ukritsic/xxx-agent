"""Client for the search service, and the shapes both sides exchange."""

from uuid import UUID

import httpx
from pydantic import BaseModel, Field

from shared.identity import Identity, sign

AUDIENCE = "search"


class Chunk(BaseModel):
    location: str  # "page 12" or "lines 40-58"
    content: str


class Passage(BaseModel):
    file_id: UUID
    location: str
    content: str
    keyword_match: bool


class ChunkList(BaseModel):
    chunks: list[Chunk]


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    file_ids: list[UUID] = Field(min_length=1, max_length=20)
    limit: int = Field(default=6, ge=1, le=30)


class SearchResponse(BaseModel):
    passages: list[Passage]


class SearchClient:
    """Errors propagate: the job queue retries ingestion, and a tool reports to the model."""

    def __init__(self, base_url: str, secret: str):
        self._secret = secret
        # Indexing embeds a whole file in one request, so it can take a while.
        self._http = httpx.AsyncClient(base_url=base_url, timeout=600)

    async def replace_file(self, who: Identity, file_id: UUID, chunks: list[Chunk]) -> None:
        await self._send("PUT", f"/files/{file_id}/chunks", who, ChunkList(chunks=chunks))

    async def delete_file(self, who: Identity, file_id: UUID) -> None:
        await self._send("DELETE", f"/files/{file_id}/chunks", who)

    async def search(
        self, who: Identity, file_ids: list[UUID], query: str, limit: int = 6
    ) -> list[Passage]:
        body = SearchRequest(query=query, file_ids=file_ids, limit=limit)
        reply = await self._send("POST", "/search", who, body)
        return SearchResponse.model_validate_json(reply.content).passages

    async def close(self) -> None:
        await self._http.aclose()

    async def _send(
        self, method: str, path: str, who: Identity, body: BaseModel | None = None
    ) -> httpx.Response:
        reply = await self._http.request(
            method,
            path,
            json=body.model_dump(mode="json") if body else None,
            headers={"Authorization": f"Bearer {sign(who, AUDIENCE, self._secret)}"},
        )
        reply.raise_for_status()
        return reply
