"""The connections the tools use. Opened when the server starts and closed when it stops."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass

from shared.search import SearchClient
from tool_server.config import Settings


@dataclass
class Deps:
    search: SearchClient


# Tools are registered before the connections are open, so they ask for them on each call.
GetDeps = Callable[[], Deps]


@asynccontextmanager
async def open_deps(settings: Settings) -> AsyncIterator[Deps]:
    secret = settings.internal_token_secret.get_secret_value()
    search = SearchClient(settings.search_url, secret)
    try:
        yield Deps(search)
    finally:
        await search.close()
