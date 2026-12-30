"""Builds the objects both processes share. The only place that picks implementations."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import asyncpg

from agent_runtime.auth import OidcVerifier
from agent_runtime.config import Settings
from shared.db import open_database
from shared.search import SearchClient
from shared.storage import FileStore

MIGRATIONS = Path(__file__).parent.parent / "migrations"


@dataclass(frozen=True)
class Services:
    pool: asyncpg.Pool
    search: SearchClient
    store: FileStore
    oidc: OidcVerifier


@dataclass(frozen=True)
class Resources:
    settings: Settings
    services: Services


@asynccontextmanager
async def open_resources(settings: Settings) -> AsyncIterator[Resources]:
    secret = settings.internal_token_secret.get_secret_value()
    pool = await open_database(settings.database_url.get_secret_value(), MIGRATIONS)
    search = SearchClient(settings.search_url, secret)
    try:
        services = Services(
            pool=pool,
            search=search,
            store=FileStore(settings),
            oidc=OidcVerifier(settings.oidc_issuer, settings.oidc_audience, settings.oidc_jwks_url),
        )
        yield Resources(settings, services)
    finally:
        await search.close()
        await pool.close()
