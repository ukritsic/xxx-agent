"""Copies uploaded files here for as long as a tool needs them."""

from collections.abc import AsyncIterator, Iterable
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

from shared.identity import AllowedFile
from shared.storage import FileStore, FileStoreError
from tool_server.results import Refused


@asynccontextmanager
async def local_copies(store: FileStore, files: Iterable[AllowedFile]) -> AsyncIterator[list[Path]]:
    """One path per file, in the same order."""
    async with AsyncExitStack() as stack:
        try:
            paths = [await stack.enter_async_context(store.open_local(f.id)) for f in files]
        except FileNotFoundError as exc:  # deleted after this run started
            raise Refused("FILE_NOT_FOUND", "The file was deleted.") from exc
        except FileStoreError as exc:
            raise Refused("FILES_UNAVAILABLE", "The files cannot be read right now.") from exc
        yield paths
