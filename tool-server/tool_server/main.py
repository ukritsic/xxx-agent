"""The MCP server that holds the agent's tools. It runs in its own container.

It cannot reach the runtime database or Qdrant, and it mounts uploaded files read-only.
To add a tool, write it in tools/ and add its module to TOOLS.
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from mcp.server import MCPServer
from mcp.server.auth.settings import AuthSettings
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette

from tool_server.access import SERVER_NAME, Access
from tool_server.config import Settings
from tool_server.deps import Deps, open_deps
from tool_server.tools import documents, python, reports, tables, web

TOOLS = (documents, python, tables, web, reports)


def create_app(settings: Settings) -> Starlette:
    access = Access(settings.internal_token_secret.get_secret_value())
    deps: Deps

    @asynccontextmanager
    async def lifespan(_: MCPServer) -> AsyncIterator[None]:
        nonlocal deps
        async with open_deps(settings) as deps:
            yield

    server = MCPServer(
        SERVER_NAME,
        lifespan=lifespan,
        token_verifier=access,
        # Tokens come from the runtime itself, so there is no OAuth server to discover.
        auth=AuthSettings(issuer_url="http://agent-runtime", resource_server_url=None),
    )
    for module in TOOLS:
        module.register(server, access, lambda: deps)

    return server.streamable_http_app(
        stateless_http=True,  # any replica can serve any call
        json_response=True,
        # This check protects browsers' localhost. Here every request needs a signed token.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )


def app() -> Starlette:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    return create_app(Settings())
