"""The file store against the real container, and its failures against a stand-in."""

import io
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI, Response

from shared.storage import FileStore, FileStoreError, FileStoreSettings
from tests.conftest import ALICE, HANDBOOK, serve


def store(settings: dict, **changes) -> FileStore:
    return FileStore(FileStoreSettings(**settings | changes))


async def read(files: FileStore, file_id) -> bytes:
    async with files.open_local(file_id) as path:
        return path.read_bytes()


async def test_a_file_is_saved_read_and_deleted(file_store):
    files, file_id = store(file_store["writer"]), uuid4()
    content = bytes(range(256)) * 40_000  # about 10 MB
    await files.save(file_id, io.BytesIO(content))
    async with files.open_local(file_id) as path:
        assert path.read_bytes() == content
    assert not path.exists()  # the local copy is temporary

    await files.delete(file_id)
    await files.delete(file_id)
    with pytest.raises(FileNotFoundError):
        await read(files, file_id)


async def test_the_tool_servers_key_can_only_read(file_store):
    writer, reader, file_id = store(file_store["writer"]), store(file_store["reader"]), uuid4()
    await writer.save(file_id, io.BytesIO(b"kept"))
    assert await read(reader, file_id) == b"kept"
    with pytest.raises(FileStoreError):
        await reader.save(file_id, io.BytesIO(b"changed"))
    with pytest.raises(FileStoreError):
        await reader.delete(file_id)
    assert await read(writer, file_id) == b"kept"


async def test_a_wrong_key_is_refused(file_store):
    with pytest.raises(FileStoreError):
        await read(store(file_store["writer"], files_key_secret="c" * 64), uuid4())


async def test_deleting_a_missing_file_is_fine_when_the_store_reports_it(file_store):
    """Google Cloud Storage answers 404 here, where S3 and Garage answer 204."""
    app = FastAPI()

    @app.delete("/{path:path}")
    def missing(path: str) -> Response:
        return Response("<Error><Code>NoSuchKey</Code></Error>", 404, media_type="application/xml")

    async with serve(app) as url:
        await store(file_store["writer"], files_endpoint=url).delete(uuid4())


async def test_an_upload_fails_cleanly_when_the_store_is_down(
    client, resources, file_store, monkeypatch
):
    down = store(file_store["writer"], files_endpoint="http://127.0.0.1:1")
    monkeypatch.setattr(resources.services.store, "_s3", down._s3)
    reply: httpx.Response = await client.post(
        "/files", files={"file": ("handbook.txt", HANDBOOK.encode())}, headers=ALICE
    )
    assert reply.status_code == 503
    assert await resources.services.pool.fetchval("SELECT count(*) FROM files") == 0


async def test_a_refused_file_is_never_stored(client, resources, monkeypatch):
    async def unexpected(*_):
        raise AssertionError("stored")

    monkeypatch.setattr(type(resources.services.store), "save", unexpected)
    reply = await client.post("/files", files={"file": ("a.pdf", b"not a pdf")}, headers=ALICE)
    assert reply.status_code == 415
