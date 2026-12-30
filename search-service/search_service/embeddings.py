import httpx

from search_service.config import Settings

BATCH = 32


class Embedder:
    """Turns text into vectors through LiteLLM."""

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None):
        self.model = settings.embedding_model
        self.dimensions = settings.embedding_dimensions
        self._query_prefix = settings.embedding_query_prefix
        self._passage_prefix = settings.embedding_passage_prefix
        key = settings.litellm_key.get_secret_value()
        self._client = client or httpx.AsyncClient(
            base_url=settings.litellm_url,
            headers={"Authorization": f"Bearer {key}"},
            timeout=120,
        )

    async def embed_passages(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for i in range(0, len(texts), BATCH):
            vectors += await self._embed([self._passage_prefix + t for t in texts[i : i + BATCH]])
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        return (await self._embed([self._query_prefix + text]))[0]

    async def close(self) -> None:
        await self._client.aclose()

    async def _embed(self, texts: list[str]) -> list[list[float]]:
        # Errors propagate: the job queue retries ingestion, and the tool reports to the model.
        response = await self._client.post(
            "/v1/embeddings",
            json={"model": self.model, "input": texts, "encoding_format": "float"},
        )
        response.raise_for_status()
        rows = sorted(response.json()["data"], key=lambda d: d["index"])
        vectors = [row["embedding"] for row in rows]
        if len(vectors) != len(texts) or any(len(v) != self.dimensions for v in vectors):
            raise ValueError(f"{self.model} must return {self.dimensions} numbers per text")
        return vectors
