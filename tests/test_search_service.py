"""The search service on its own."""

from uuid import uuid4

import httpx
import pytest

from shared.identity import Identity, sign
from shared.search import Chunk, SearchClient
from tests.conftest import SECRET

ALICE = Identity(tenant_id="acme", user_id="alice")
CAROL = Identity(tenant_id="acme", user_id="carol")
BOB = Identity(tenant_id="globex", user_id="bob")


@pytest.fixture
async def search(search_url):
    client = SearchClient(search_url, SECRET)
    yield client
    await client.close()


def chunk(text: str) -> list[Chunk]:
    return [Chunk(location="page 1", content=text)]


async def test_index_search_replace_and_delete(search):
    file_id = uuid4()
    await search.replace_file(ALICE, file_id, chunk("Annual leave is 15 days"))
    [hit] = await search.search(ALICE, [file_id], "annual leave")
    assert (hit.file_id, hit.location, hit.keyword_match) == (file_id, "page 1", True)

    await search.replace_file(ALICE, file_id, chunk("Parking is on floor B2"))
    [hit] = await search.search(ALICE, [file_id], "parking")
    assert hit.content == "Parking is on floor B2"

    await search.delete_file(ALICE, file_id)
    assert await search.search(ALICE, [file_id], "parking") == []


async def test_a_shorter_version_leaves_no_old_chunks(search):
    file_id = uuid4()
    long = [Chunk(location=f"line {i}", content=f"parking rule {i}") for i in range(120)]
    await search.replace_file(ALICE, file_id, long)
    await search.replace_file(ALICE, file_id, long[:2])
    found = await search.search(ALICE, [file_id], "parking rule", 20)
    assert {p.location for p in found} == {"line 0", "line 1"}


async def test_a_question_without_any_word_still_works(search):
    file_id = uuid4()
    await search.replace_file(ALICE, file_id, chunk("Annual leave is 15 days"))
    [hit] = await search.search(ALICE, [file_id], "?!")
    assert not hit.keyword_match


async def test_another_tenant_cannot_read_replace_or_delete(search):
    file_id = uuid4()
    await search.replace_file(ALICE, file_id, chunk("Annual leave is 15 days"))
    assert await search.search(BOB, [file_id], "annual leave") == []
    await search.delete_file(BOB, file_id)
    await search.replace_file(BOB, file_id, chunk("Annual leave is 0 days"))
    [hit] = await search.search(ALICE, [file_id], "annual leave")
    assert hit.content == "Annual leave is 15 days"


async def test_a_colleague_can_search_but_not_delete(search):
    file_id = uuid4()
    await search.replace_file(ALICE, file_id, chunk("Annual leave is 15 days"))
    await search.delete_file(CAROL, file_id)
    [hit] = await search.search(CAROL, [file_id], "annual leave")
    assert hit.content == "Annual leave is 15 days"


@pytest.mark.parametrize("token", ["", "nonsense", sign(ALICE, "files", SECRET)])
async def test_only_tokens_made_for_the_search_service_work(search_url, token):
    body = {"query": "leave", "file_ids": [str(uuid4())]}
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx.AsyncClient(base_url=search_url) as client:
        assert (await client.post("/search", json=body, headers=headers)).status_code == 401
