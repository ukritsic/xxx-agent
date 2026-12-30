"""Builds the objects both processes share. The only place that picks implementations."""

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import asyncpg

from agent_runtime.agent.use_case import UseCase
from agent_runtime.auth import OidcVerifier
from agent_runtime.config import Settings
from agent_runtime.models import build_model
from agent_runtime.models.base import Model
from agent_runtime.use_cases import discover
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
    model: Model
    use_cases: Mapping[str, UseCase]


@asynccontextmanager
async def open_resources(
    settings: Settings, model: Model | None = None
) -> AsyncIterator[Resources]:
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
        yield Resources(settings, services, model or build_model(settings), discover())
    finally:
        await search.close()
        await pool.close()
