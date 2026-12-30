"""The MCP server on its own: who may call it, and for which files."""

import re
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from mcp import Client

from agent_runtime.agent.gateway import _Bearer
from shared import identity as identity_module
from shared.identity import AllowedFile, Identity, sign
from tests.conftest import ALICE, ALL_TOOLS, HANDBOOK, SECRET, upload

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


async def test_file_access_comes_from_the_token_and_not_the_arguments(
    client, running, tool_server_url
):
    file = await upload(client, "handbook.txt", HANDBOOK.encode(), headers=ALICE)
    arguments = {"query": "annual leave", "file_ids": [file["id"]]}
    allowed = [AllowedFile(id=file["id"], name="handbook.txt", capabilities=["search_document"])]

    async def call(who):
        auth = _Bearer(sign(who, "files", SECRET))
        async with Client(f"{tool_server_url}/mcp", auth=auth) as mcp:
            return await mcp.call_tool("search_document", arguments)

    assert "15 days" in (await call(identity(files=allowed))).content[0].text
    refused = await call(identity(files=[]))
    assert refused.is_error and refused.structured_content["error_code"] == "FILE_NOT_FOUND"
    # Even a token that wrongly lists the file finds nothing under another tenant.
    other = await call(identity(files=allowed, tenant_id="globex", user_id="bob"))
    assert '"passages": []' in other.content[0].text


def test_services_do_not_import_each_other():
    packages = {
        "agent_runtime": "agent-runtime",
        "search_service": "search-service",
        "tool_server": "tool-server",
        "web_search": "given-services",
        "sandbox": "given-services",
        "shared": "shared",
    }
    for own, folder in packages.items():
        files = list((ROOT / folder / own).rglob("*.py"))
        assert files, own
        text = "\n".join(p.read_text() for p in files)
        imported = set(re.findall(r"^\s*(?:from|import) (\w+)", text, re.M))
        assert not (set(packages) - {own, "shared"}) & imported, own


async def test_a_file_missing_from_the_store_is_reported(tool_server_url):
    """For example, deleted while a run was using it."""
    sheet = AllowedFile(id=uuid4(), name="sales.xlsx", capabilities=["run_python"])
    auth = _Bearer(sign(identity(files=[sheet]), "files", SECRET))
    async with Client(f"{tool_server_url}/mcp", auth=auth) as mcp:
        reply = await mcp.call_tool("run_python", {"file_ids": [str(sheet.id)], "code": "print(1)"})
    assert reply.is_error and reply.structured_content["error_code"] == "FILE_NOT_FOUND"
