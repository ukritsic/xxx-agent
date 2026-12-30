from contextlib import asynccontextmanager

from fastapi import FastAPI

from agent_runtime.api import account, ask, conversations, files, reports, runs, use_cases
from agent_runtime.api.errors import add_error_handlers
from agent_runtime.config import Settings
from agent_runtime.services import Resources, open_resources


def create_app(resources: Resources | None = None) -> FastAPI:
    """Tests pass their own resources. Otherwise they are built from the environment."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with open_resources(Settings()) as opened:
            app.state.resources = opened
            yield

    app = FastAPI(title="File agent", lifespan=None if resources else lifespan)
    if resources:
        app.state.resources = resources
    for module in (account, files, ask, runs, conversations, reports, use_cases):
        app.include_router(module.router)
    add_error_handlers(app)

    @app.get("/healthz", tags=["health"])
    async def healthz() -> dict:
        await app.state.resources.services.pool.fetchval("SELECT 1")
        return {"status": "ok"}

    return app
