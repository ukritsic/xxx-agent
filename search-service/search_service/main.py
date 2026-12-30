"""The search service: the only owner of the vector database.

Every request carries a signed identity. The tenant and user come from it, never from the body.
"""

from contextlib import asynccontextmanager
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from qdrant_client import AsyncQdrantClient

from search_service.config import Settings
from search_service.embeddings import Embedder
from search_service.index import SearchIndex
from shared.identity import Identity, verify
from shared.search import AUDIENCE, ChunkList, SearchRequest, SearchResponse

_bearer = HTTPBearer(auto_error=False)


def get_index(request: Request) -> SearchIndex:
    return request.app.state.index


def get_identity(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Identity:
    who = credentials and verify(credentials.credentials, AUDIENCE, request.app.state.secret)
    if not who:
        raise HTTPException(401, "Invalid or missing token", {"WWW-Authenticate": "Bearer"})
    return who


IndexDep = Annotated[SearchIndex, Depends(get_index)]
IdentityDep = Annotated[Identity, Depends(get_identity)]


def create_app(settings: Settings | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        config = settings or Settings()
        qdrant = AsyncQdrantClient(
            url=config.qdrant_url, api_key=config.qdrant_api_key.get_secret_value(), timeout=30
        )
        embedder = Embedder(config)
        app.state.secret = config.internal_token_secret.get_secret_value()
        app.state.index = SearchIndex(qdrant, embedder)
        try:
            await app.state.index.prepare()
            yield
        finally:
            await embedder.close()
            await qdrant.close()

    app = FastAPI(title="Search service", lifespan=lifespan)

    @app.post("/search")
    async def search(body: SearchRequest, who: IdentityDep, index: IndexDep) -> SearchResponse:
        """Hybrid search by meaning and by exact words, in the files of the caller's tenant."""
        found = await index.search(who.tenant_id, body.file_ids, body.query, body.limit)
        return SearchResponse(passages=found)

    @app.put("/files/{file_id}/chunks", status_code=204)
    async def replace_chunks(
        file_id: UUID, body: ChunkList, who: IdentityDep, index: IndexDep
    ) -> None:
        """Embed and store a file's text. Repeating it replaces the earlier chunks."""
        await index.replace_file(who.tenant_id, who.user_id, file_id, body.chunks)

    @app.delete("/files/{file_id}/chunks", status_code=204)
    async def delete_chunks(file_id: UUID, who: IdentityDep, index: IndexDep) -> None:
        await index.delete_file(who.tenant_id, who.user_id, file_id)

    @app.get("/healthz")
    async def healthz(index: IndexDep) -> dict:
        await index.ping()
        return {"status": "ok"}

    return app
