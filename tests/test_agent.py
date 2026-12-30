"""The upload flow through the real API, queue, worker and databases."""

from shared.identity import Identity
from tests.conftest import (
    ALICE,
    HANDBOOK,
    upload,
)


async def test_hybrid_search_finds_thai_words(client, running, resources):
    file = await upload(client, "handbook.txt", ("filler line\n" * 300 + HANDBOOK).encode())
    alice = Identity(tenant_id="acme", user_id="alice")
    hits = await resources.services.search.search(alice, [file["id"]], "ลาป่วยได้กี่วัน", 3)
    assert "ลาป่วย" in hits[0].content and hits[0].keyword_match


async def test_bad_uploads_are_refused(client, running, settings):
    settings.max_upload_mb = 1

    async def status(name, content):
        response = await client.post("/files", files={"file": (name, content)}, headers=ALICE)
        return response.status_code

    assert await status("a.exe", b"MZ") == 415
    assert await status("a.pdf", b"not a pdf") == 415
    assert await status("a.txt", b"") == 422
    assert await status("a.txt", b"x" * (1024 * 1024 + 1)) == 413
