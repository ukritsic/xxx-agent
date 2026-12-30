"""The connections the tools use. Opened when the server starts and closed when it stops."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass

from shared.search import SearchClient
from shared.storage import FileStore
from tool_server.clients.sandbox import Sandbox
from tool_server.config import Settings


@dataclass
class Deps:
    search: SearchClient
    store: FileStore
    sandbox: Sandbox


# Tools are registered before the connections are open, so they ask for them on each call.
GetDeps = Callable[[], Deps]


@asynccontextmanager
async def open_deps(settings: Settings) -> AsyncIterator[Deps]:
    secret = settings.internal_token_secret.get_secret_value()
    search = SearchClient(settings.search_url, secret)
    sandbox = Sandbox(settings.sandbox_url)
    try:
        yield Deps(search, FileStore(settings), sandbox)
    finally:
        await search.close()
        await sandbox.close()
