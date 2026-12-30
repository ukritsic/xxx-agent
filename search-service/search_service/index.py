"""Hybrid search over one tenant's chunks in Qdrant.

Each chunk has two vectors: a dense one for its meaning, and a sparse one for its words. Qdrant
ranks by both and merges the rankings with reciprocal rank fusion.
"""

import asyncio
import hashlib
import re
from collections import Counter
from uuid import UUID, uuid5

from qdrant_client import AsyncQdrantClient, models
from qdrant_client.http.exceptions import UnexpectedResponse

from search_service.embeddings import Embedder
from search_service.tokenizer import tokenize
from shared.search import Chunk, Passage

CANDIDATES = 30
RRF_K = 60
BATCH = 100


class SearchIndex:
    def __init__(self, client: AsyncQdrantClient, embedder: Embedder):
        self._client = client
        self._embedder = embedder
        # A new embedding model gets a new collection, filled by ingesting the files again.
        self.collection = "chunks-" + re.sub(r"[^\w-]+", "-", embedder.model)

    async def prepare(self) -> None:
        """Create the collection if it is missing. Safe to run in several replicas."""
        if await self._client.collection_exists(self.collection):
            return
        try:
            await self._client.create_collection(
                self.collection,
                vectors_config={
                    "meaning": models.VectorParams(
                        size=self._embedder.dimensions, distance=models.Distance.COSINE
                    )
                },
                # Qdrant adds IDF: a rare word counts more than a common one.
                sparse_vectors_config={
                    "words": models.SparseVectorParams(modifier=models.Modifier.IDF)
                },
                # Every search is inside one tenant, so build a graph per tenant and no global one.
                hnsw_config=models.HnswConfigDiff(m=0, payload_m=16),
            )
        except UnexpectedResponse as exc:
            if exc.status_code != 409:  # another replica created it first
                raise
        tenant = models.KeywordIndexParams(type="keyword", is_tenant=True)
        await self._client.create_payload_index(self.collection, "tenant_id", tenant)
        for field in ("owner_id", "file_id"):
            await self._client.create_payload_index(self.collection, field, "keyword")

    async def replace_file(
        self, tenant_id: str, owner_id: str, file_id: UUID, chunks: list[Chunk]
    ) -> None:
        """Safe to repeat: IDs are fixed, so a retry overwrites, then leftovers are removed."""
        vectors = await self._embedder.embed_passages([c.content for c in chunks])
        words = await asyncio.to_thread(lambda: [_word_vector(c.content) for c in chunks])
        points = [
            models.PointStruct(
                # The owner is part of the ID, so nobody can overwrite another user's chunk.
                id=str(uuid5(file_id, f"{tenant_id}/{owner_id}/{i}")),
                vector={"meaning": vector, "words": sparse},
                payload={
                    "tenant_id": tenant_id,
                    "owner_id": owner_id,
                    "file_id": str(file_id),
                    "ordinal": i,
                    "location": chunk.location,
                    "content": chunk.content,
                },
            )
            for i, (chunk, vector, sparse) in enumerate(zip(chunks, vectors, words, strict=True))
        ]
        for i in range(0, len(points), BATCH):
            await self._client.upsert(self.collection, points[i : i + BATCH], wait=True)
        scope = _owned(tenant_id, owner_id, file_id)
        leftover = models.FieldCondition(key="ordinal", range=models.Range(gte=len(points)))
        scope.must.append(leftover)
        await self._client.delete(self.collection, models.FilterSelector(filter=scope), wait=True)

    async def delete_file(self, tenant_id: str, owner_id: str, file_id: UUID) -> None:
        scope = _owned(tenant_id, owner_id, file_id)
        await self._client.delete(self.collection, models.FilterSelector(filter=scope), wait=True)

    async def search(
        self, tenant_id: str, file_ids: list[UUID], query: str, limit: int
    ) -> list[Passage]:
        scope = _scope(tenant_id, file_ids)
        found = await self._client.query_points(
            self.collection,
            prefetch=[
                models.Prefetch(
                    query=vector, using=using, filter=scope, limit=max(CANDIDATES, limit)
                )
                for using, vector in (
                    ("meaning", await self._embedder.embed_query(query)),
                    ("words", _word_vector(query)),
                )
            ],
            query=models.RrfQuery(rrf=models.Rrf(k=RRF_K)),
            limit=limit,
            with_payload=True,
        )
        wanted = set(tokenize(query))
        return [
            Passage(
                file_id=point.payload["file_id"],
                location=point.payload["location"],
                content=point.payload["content"],
                keyword_match=bool(wanted & set(tokenize(point.payload["content"]))),
            )
            for point in found.points
        ]

    async def ping(self) -> None:
        await self._client.collection_exists(self.collection)


def _scope(tenant_id: str, file_ids: list[UUID]) -> models.Filter:
    """The data permission. A tenant's files are shared, so every read stops at the tenant."""
    return models.Filter(
        must=[
            models.FieldCondition(key="tenant_id", match=models.MatchValue(value=tenant_id)),
            models.FieldCondition(
                key="file_id", match=models.MatchAny(any=[str(i) for i in file_ids])
            ),
        ]
    )


def _owned(tenant_id: str, owner_id: str, file_id: UUID) -> models.Filter:
    """Only the owner's chunks can be replaced or deleted."""
    scope = _scope(tenant_id, [file_id])
    owner = models.FieldCondition(key="owner_id", match=models.MatchValue(value=owner_id))
    scope.must.append(owner)
    return scope


def _word_vector(text: str) -> models.SparseVector:
    """BM25-style weights: repeating a word helps less each time."""
    weights: dict[int, float] = {}
    for word, count in Counter(tokenize(text)).items():
        slot = int.from_bytes(hashlib.blake2b(word.encode(), digest_size=4).digest())
        weights[slot] = weights.get(slot, 0) + count * 2.2 / (count + 1.2)
    return models.SparseVector(indices=list(weights), values=list(weights.values()))
