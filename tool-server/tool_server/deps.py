"""The connections the tools use. Opened when the server starts and closed when it stops."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import asyncpg

from shared.db import open_database
from shared.search import SearchClient
from shared.storage import FileStore
from tool_server.clients.sandbox import Sandbox
from tool_server.clients.web import Web
from tool_server.config import Settings

MIGRATIONS = Path(__file__).parent.parent / "migrations"


@dataclass
class Deps:
    pool: asyncpg.Pool
    search: SearchClient
    store: FileStore
    sandbox: Sandbox
    web: Web


# Tools are registered before the connections are open, so they ask for them on each call.
GetDeps = Callable[[], Deps]


@asynccontextmanager
async def open_deps(settings: Settings) -> AsyncIterator[Deps]:
    secret = settings.internal_token_secret.get_secret_value()
    pool = await open_database(settings.database_url.get_secret_value(), MIGRATIONS)
    search = SearchClient(settings.search_url, secret)
    sandbox, web = Sandbox(settings.sandbox_url), Web(settings.web_search_url)
    try:
        yield Deps(pool, search, FileStore(settings), sandbox, web)
    finally:
        await search.close()
        await sandbox.close()
        await web.close()
        await pool.close()
