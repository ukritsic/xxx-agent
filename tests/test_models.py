"""The real adapter, against a fake server. No key and no network."""

import json

import httpx
import pytest

from search_service.config import Settings as SearchSettings
from search_service.embeddings import Embedder


async def test_embedder_batches_keeps_order_and_checks_size():
    batches = []

    def handler(request):
        texts = json.loads(request.content)["input"]
        batches.append(len(texts))
        rows = [
            {"index": i, "embedding": [float(t.removeprefix("passage: "))] * 768}
            for i, t in enumerate(texts)
        ]
        return httpx.Response(200, json={"data": rows[::-1]})

    def embedder(handle):
        client = httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="http://e/")
        settings = SearchSettings(
            qdrant_url="", qdrant_api_key="", internal_token_secret="",
            litellm_url="", litellm_key="",
            embedding_model="e", embedding_dimensions=768,
            embedding_passage_prefix="passage: ",
        )  # fmt: skip
        return Embedder(settings, client)

    vectors = await embedder(handler).embed_passages([str(i) for i in range(70)])
    assert batches == [32, 32, 6]
    assert [v[0] for v in vectors] == list(range(70))

    def wrong(_):
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0]}]})

    with pytest.raises(ValueError, match="768"):
        await embedder(wrong).embed_query("1")
