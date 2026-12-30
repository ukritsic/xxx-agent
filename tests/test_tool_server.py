"""The MCP server on its own: who may call it, and for which files."""

import re
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from shared import identity as identity_module
from shared.identity import Identity, sign
from tests.conftest import ALL_TOOLS, SECRET

ROOT = Path(__file__).parent.parent


def identity(**changes) -> Identity:
    who = {
        "tenant_id": "acme",
        "user_id": "alice",
        "run_id": uuid4(),
        "tool_call_id": "c1",
        "tools": ALL_TOOLS,
    }
    return Identity(**who | changes)


@pytest.mark.parametrize(
    "token",
    [
        None,
        "nonsense",
        sign(identity(), "files", "a-different-secret-that-is-long-enough"),
        sign(identity(), "another-server", SECRET),
    ],
)
async def test_calls_without_a_valid_token_are_refused(tool_server_url, token):
    headers = {"Accept": "application/json, text/event-stream"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    async with httpx.AsyncClient() as client:
        response = await client.post(f"{tool_server_url}/mcp", json=body, headers=headers)
    assert response.status_code == 401


def test_expired_token_is_refused(monkeypatch):
    monkeypatch.setattr(identity_module, "LIFETIME_S", -1)
    assert identity_module.verify(sign(identity(), "files", SECRET), "files", SECRET) is None


def test_services_do_not_import_each_other():
    packages = {
        "agent_runtime": "agent-runtime",
        "search_service": "search-service",
        "tool_server": "tool-server",
        "shared": "shared",
    }
    for own, folder in packages.items():
        files = list((ROOT / folder / own).rglob("*.py"))
        assert files, own
        text = "\n".join(p.read_text() for p in files)
        imported = set(re.findall(r"^\s*(?:from|import) (\w+)", text, re.M))
        assert not (set(packages) - {own, "shared"}) & imported, own
