"""OpenID proves who somebody is. The members and role_tools tables say what they may do."""

import time

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from tests.conftest import (
    ADMIN,
    ALICE,
    ALL_TOOLS,
    BOB,
    CAROL,
    HANDBOOK,
    READER,
    ask,
    parse_sse,
    sales_xlsx,
    say,
    signed_in,
    upload,
    use,
    user_token,
)

OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.mark.parametrize(
    ("token", "status"),
    [
        ("nonsense", 401),
        (user_token(exp=int(time.time()) - 60), 401),
        (user_token(exp=None), 401),
        (user_token(aud="client-app"), 401),  # an ID token, or one for another API
        (user_token(iss="http://evil.test"), 401),
        (user_token(key=OTHER_KEY), 401),
        (user_token(key="x" * 32, algorithm="HS256"), 401),
        (user_token(email=None), 403),
        (user_token(email="stranger@acme.example"), 403),
        (user_token(email_verified=False), 403),
        (user_token(email_verified="true"), 403),
        (user_token(email="stranger@acme.example", tenant_id="acme", tools=["x"]), 403),
        (user_token(email="Alice@ACME.example"), 200),
        (user_token(), 200),
    ],
    ids=[
        "garbage",
        "expired",
        "no expiry",
        "audience",
        "issuer",
        "forged",
        "hs256",
        "no email",
        "not a member",
        "email not verified",
        "verified is not true",
        "claims give no access",
        "capital letters",
        "ok",
    ],
)
async def test_only_a_genuine_token_with_a_tenant_is_accepted(client, token, status):
    response = await client.get("/files", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == status


async def test_identity_provider_outage_is_not_reported_as_a_bad_token(client, resources):
    resources.services.oidc._keys.uri = "http://127.0.0.1:9/certs"
    assert (await client.get("/files", headers=ALICE)).status_code == 503


async def test_access_changes_in_the_table_work_at_once(client, resources):
    token = signed_in(sub="new", email="new@acme.example")
    assert (await client.get("/me", headers=token)).status_code == 403
    pool = resources.services.pool
    await pool.execute("INSERT INTO members VALUES ('new@acme.example', 'acme', 'reader')")
    me = (await client.get("/me", headers=token)).json()
    assert me == {"tenant_id": "acme", "role": "reader", "tools": ["files:search_document"]}
    await pool.execute("DELETE FROM members WHERE email = 'new@acme.example'")
    assert (await client.get("/me", headers=token)).status_code == 403


async def test_a_tool_the_user_may_not_use_does_not_exist_for_the_agent(
    client, running, model, resources
):
    file = await upload(client, "sales.xlsx", sales_xlsx())
    call = use("run_python", file_ids=[file["id"]], code="print(1)")
    model.script = [call, say("I can't read that file.")]
    body = {"question": "Total?", "file_ids": [file["id"]]}
    headers = READER
    events = parse_sse((await client.post("/ask", json=body, headers=headers)).text)

    assert events[-1]["data"]["status"] == "completed"
    assert model.last_tool_result()["content"] == "UNKNOWN_TOOL: Available tools: search_document"
    assert '"use_tools": []' in model.requests[0][-1]["content"]
    context = await resources.services.pool.fetchval("SELECT context FROM runs")
    assert [tool["name"] for tool in context["tools"]] == ["search_document"]


async def test_tool_permission_never_widens_data_permission(client, running, model):
    """Bob may use every tool, but only on his own tenant's data."""
    file = await upload(client, "handbook.txt", HANDBOOK.encode())
    body = {"question": "?", "file_ids": [file["id"]]}
    assert (await client.post("/ask", json=body, headers=BOB)).status_code == 404

    same_name = signed_in(sub="alice", email="bob@globex.example")
    assert (await client.get(f"/files/{file['id']}", headers=same_name)).status_code == 404


async def test_files_are_shared_within_a_tenant(client, running, model):
    file = await upload(client, "handbook.txt", HANDBOOK.encode())
    assert file["mine"] and "owner_id" not in file
    url = f"/files/{file['id']}"

    [listed] = (await client.get("/files", headers=CAROL)).json()
    assert (listed["id"], listed["mine"]) == (file["id"], False)
    assert (await client.get(url, headers=CAROL)).json() == listed
    source = await client.get(f"{url}/source?location=lines 3-4", headers=CAROL)
    assert "15 days" in source.json()["lines"][1]

    model.script = [
        use("search_document", query="annual leave", file_ids=[file["id"]]),
        say("You get 15 days (handbook.txt, lines 1-9)."),
    ]
    body = {"question": "How many leave days?", "file_ids": [file["id"]]}
    events = parse_sse((await client.post("/ask", json=body, headers=CAROL)).text)
    assert "15 days of annual leave" in model.last_tool_result()["content"]
    assert [c["file_id"] for c in events[-1]["data"]["citations"]] == [file["id"]]
    # The file is shared. What Carol asked about it is not.
    assert (await client.get("/conversations", headers=ALICE)).json() == []

    assert (await client.get("/files", headers=BOB)).json() == []


async def test_only_an_admin_or_the_person_who_uploaded_a_file_can_delete_it(client, running):
    file = await upload(client, "handbook.txt", HANDBOOK.encode())
    url = f"/files/{file['id']}"
    assert (await client.delete(url, headers=CAROL)).status_code == 403
    assert (await client.delete(url, headers=BOB)).status_code == 404
    assert (await client.get(url, headers=ALICE)).json()["status"] == "ready"
    assert (await client.delete(url, headers=ALICE)).status_code == 202
    assert (await client.get("/files", headers=CAROL)).json() == []

    file = await upload(client, "handbook.txt", HANDBOOK.encode())
    [listed] = (await client.get("/files", headers=ADMIN)).json()
    assert (listed["mine"], listed["can_delete"]) == (False, True)
    assert (await client.delete(f"/files/{file['id']}", headers=ADMIN)).status_code == 202
    others = await upload(client, "handbook.txt", HANDBOOK.encode(), headers=BOB)
    assert (await client.delete(f"/files/{others['id']}", headers=ADMIN)).status_code == 404


async def test_an_admin_has_every_tool_also_a_new_one(client, resources):
    async def tools() -> list[str]:
        return (await client.get("/me", headers=ADMIN)).json()["tools"]

    assert await tools() == sorted(ALL_TOOLS)
    await resources.services.pool.execute("INSERT INTO tools VALUES ('crm:find_customer', true)")
    assert await tools() == sorted([*ALL_TOOLS, "crm:find_customer"])


async def test_approval_needs_the_tool_permission_at_that_moment(client, running, model):
    file = await upload(client, "handbook.txt", HANDBOOK.encode())
    model.script = [use("save_report", title="t", body="b"), say("Saved")]
    events = await ask(client, "Save it", file["id"])
    run_id = events[0]["data"]["run_id"]
    url = f"/runs/{run_id}/approvals/{events[-1]['data']['approval_id']}"

    revoked = READER
    assert (await client.post(url, json={"approved": True}, headers=revoked)).status_code == 403
    assert (await client.post(url, json={"approved": True}, headers=ALICE)).status_code == 202


async def test_conversations_are_listed_for_their_owner_only(client, running, model):
    file = await upload(client, "handbook.txt", HANDBOOK.encode())
    model.script = [say("ok")]
    started = (await ask(client, "What is the leave policy?", file["id"]))[0]["data"]
    mine = (await client.get("/conversations", headers=ALICE)).json()
    assert [(c["id"], c["title"]) for c in mine] == [
        (started["conversation_id"], "What is the leave policy?")
    ]
    assert (await client.get("/conversations", headers=BOB)).json() == []
