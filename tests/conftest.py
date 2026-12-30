import asyncio
import contextlib
import io
import json
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import asyncpg
import httpx
import jwt
import openpyxl
import pytest
import uvicorn
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from testcontainers.community.postgres import PostgresContainer
from testcontainers.core.container import DockerContainer
from testcontainers.core.image import DockerImage
from testcontainers.core.wait_strategies import HealthcheckWaitStrategy, HttpWaitStrategy

from agent_runtime.config import Settings
from agent_runtime.main import create_app
from agent_runtime.models.base import ModelReply
from agent_runtime.services import open_resources
from agent_runtime.worker import Worker
from sandbox.main import create_app as create_sandbox
from search_service.config import Settings as SearchSettings
from search_service.main import create_app as create_search_service
from tests import demo_model, fake_models
from tool_server.config import Settings as ToolSettings
from tool_server.main import create_app as create_tool_server
from web_search.main import Settings as WebSettings
from web_search.main import create_app as create_web_search

SECRET = "test-secret-that-is-long-enough-for-hs256"  # not a real secret
ISSUER = "http://identity.test/realms/file-agent"
LITELLM_KEY = "test-litellm-key"  # not a real secret
ALL_TOOLS = [
    f"files:{t}"
    for t in (
        "search_document",
        "run_python",
        "show_rows",
        "web_search",
        "web_fetch",
        "save_report",
    )
]
SIGNING_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def user_token(key=SIGNING_KEY, algorithm="RS256", **changes: Any) -> str:
    """An access token as the identity provider would issue it. None removes a claim."""
    claims = {
        "iss": ISSUER,
        "aud": "agent-runtime",
        "exp": int(time.time()) + 3600,
        "sub": "alice",
        "email": "alice@acme.example",
        "email_verified": True,
    }
    claims = {k: v for k, v in (claims | changes).items() if v is not None}
    return jwt.encode(claims, key, algorithm, headers={"kid": "test-key"})


def signed_in(**claims: Any) -> dict[str, str]:
    return {"Authorization": f"Bearer {user_token(**claims)}"}


ALICE = signed_in()
BOB = signed_in(sub="bob", email="bob@globex.example")
CAROL = signed_in(sub="carol", email="carol@acme.example")  # Alice's colleague
ADMIN = signed_in(sub="dave", email="dave@acme.example")  # runs Alice's tenant
READER = signed_in(email="carol@acme.example")  # Alice's ID with a role that may only search

MEMBERS = [
    ("alice@acme.example", "acme", "analyst"),
    ("carol@acme.example", "acme", "reader"),
    ("dave@acme.example", "acme", "admin"),
    ("bob@globex.example", "globex", "analyst"),
]

HANDBOOK = """Employee handbook

Annual leave
After 3 years of service you get 15 days of annual leave per year.

Parking
Staff parking is on floor B2.

พนักงานลาป่วยได้ไม่เกิน 30 วันต่อปี
"""

SALES = [
    (datetime(2026, 1, 5), "Bangkok", "Laptop", 3, 75000),
    (datetime(2026, 1, 12), "Chiang Mai", "Laptop", 1, 25000),
    (datetime(2026, 1, 20), "Bangkok", "Mouse", 10, 5000),
    (datetime(2026, 2, 3), "Bangkok", "Laptop", 2, 50000),
    ("Total", None, None, 16, 155000),
]


def sales_xlsx() -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Sales"
    sheet.append(["Date", "Branch", "Product", "Units", "Amount (THB)"])
    for row in SALES:
        sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def say(text: str) -> ModelReply:
    return ModelReply("end", [{"type": "text", "text": text}], 100, 10)


def use(tool: str, **arguments: Any) -> ModelReply:
    call = {"type": "tool_use", "id": f"call_{uuid4().hex}", "name": tool, "input": arguments}
    return ModelReply("tool_use", [call], 100, 10)


class ScriptedModel:
    """Plays back replies in order and records what it was sent.

    An entry can be a reply, an exception to raise, or a function of (messages, on_text).
    """

    name = "scripted"

    def __init__(self):
        self.script: list[ModelReply | Exception | Callable] = []
        self.requests: list[list[dict]] = []

    async def stream(self, system, messages, tools, on_text) -> ModelReply:
        self.requests.append(json.loads(json.dumps(messages)))
        entry = self.script.pop(0)
        if callable(entry):
            entry = await entry(messages, on_text)
        if isinstance(entry, Exception):
            raise entry
        for block in entry.content:
            if block["type"] == "text":
                await on_text(block["text"])
        return entry

    def last_tool_result(self) -> dict:
        return self.requests[-1][-1]["content"][0]


@pytest.fixture(scope="session")
async def database_urls():
    """One server for the tests, with a separate database for each service."""
    with PostgresContainer("postgres:17", driver=None) as server:
        base = server.get_connection_url().rsplit("/", 1)[0]
        conn = await asyncpg.connect(server.get_connection_url())
        for name in ("runtime", "tools"):
            await conn.execute(f"CREATE DATABASE {name}")
        await conn.close()
        yield {name: f"{base}/{name}" for name in ("runtime", "tools")}


@contextlib.asynccontextmanager
async def serve(app):
    """Run a service on a free port, so calls between services are tested over real HTTP."""
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning"))
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    server.should_exit = True
    await task


async def run_sql(url: str, sql: str) -> list[asyncpg.Record]:
    conn = await asyncpg.connect(url)
    try:
        return await conn.fetch(sql)
    finally:
        await conn.close()


@pytest.fixture(scope="session")
async def jwks_url():
    """Stands in for the identity provider's public keys."""
    app = FastAPI()
    key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(SIGNING_KEY.public_key()))

    @app.get("/certs")
    def certs() -> dict:
        return {"keys": [key | {"kid": "test-key", "use": "sig", "alg": "RS256"}]}

    async with serve(app) as url:
        yield f"{url}/certs"


@pytest.fixture(scope="session")
async def litellm_url():
    async with serve(fake_models.create_app()) as url:
        yield url


@pytest.fixture(scope="session")
async def sandbox_url():
    async with serve(create_sandbox()) as url:
        yield url


@pytest.fixture(scope="session")
async def web_url():
    async with serve(create_web_search(WebSettings(web_delay_s=0))) as url:
        yield url


@pytest.fixture(scope="session")
def qdrant_url():
    ready = HttpWaitStrategy(6333, "/readyz").for_status_code(200)
    server = DockerContainer("qdrant/qdrant:v1.21.0").with_exposed_ports(6333)
    with server.waiting_for(ready):
        yield f"http://{server.get_container_host_ip()}:{server.get_exposed_port(6333)}"


@pytest.fixture(scope="session")
def file_store():
    """The real container. Returns the settings of a writer and a reader."""
    keys = {
        "FILES_KEY_ID": "GK" + "a" * 32,
        "FILES_KEY_SECRET": "a" * 64,
        "FILES_READER_KEY_ID": "GK" + "b" * 32,
        "FILES_READER_KEY_SECRET": "b" * 64,
    }
    folder = Path(__file__).parent.parent / "file-store"
    with DockerImage(path=folder, tag="file-agent/file-store:test", clean_up=False) as image:
        server = DockerContainer(str(image)).with_exposed_ports(3900)
        server.with_envs(FILES_BUCKET="files", **keys)
        server.with_kwargs(healthcheck={"test": ["CMD", "ready.sh"], "interval": 500_000_000})
        with server.waiting_for(HealthcheckWaitStrategy()):
            place = {
                "files_endpoint": f"http://{server.get_container_host_ip()}:{server.get_exposed_port(3900)}",
                "files_region": "garage",
                "files_bucket": "files",
            }
            yield {
                name: place | {"files_key_id": key_id, "files_key_secret": secret}
                for name, key_id, secret in (
                    ("writer", keys["FILES_KEY_ID"], keys["FILES_KEY_SECRET"]),
                    ("reader", keys["FILES_READER_KEY_ID"], keys["FILES_READER_KEY_SECRET"]),
                )
            }


@pytest.fixture
async def search_url(qdrant_url, litellm_url):
    settings = SearchSettings(
        qdrant_url=qdrant_url,
        qdrant_api_key="",
        internal_token_secret=SECRET,
        litellm_url=litellm_url,
        litellm_key=LITELLM_KEY,
        embedding_model=fake_models.EMBEDDING,
        embedding_dimensions=fake_models.DIMENSIONS,
    )
    async with serve(create_search_service(settings)) as url:  # file IDs are new in every test
        yield url


@pytest.fixture
async def tool_server_url(database_urls, search_url, sandbox_url, web_url, file_store):
    settings = ToolSettings(
        database_url=database_urls["tools"],
        internal_token_secret=SECRET,
        search_url=search_url,
        sandbox_url=sandbox_url,
        web_search_url=web_url,
        **file_store["reader"],
    )
    async with serve(create_tool_server(settings)) as url:
        await run_sql(database_urls["tools"], "TRUNCATE reports")
        yield url


@pytest.fixture
def settings(
    database_urls, search_url, tool_server_url, litellm_url, jwks_url, file_store
) -> Settings:
    return Settings(
        database_url=database_urls["runtime"],
        internal_token_secret=SECRET,
        **file_store["writer"],
        oidc_issuer=ISSUER,
        oidc_jwks_url=jwks_url,
        search_url=search_url,
        reports_url=f"{tool_server_url}/reports",
        mcp_servers={"files": f"{tool_server_url}/mcp"},
        litellm_url=litellm_url,
        litellm_key=LITELLM_KEY,
        model_name=demo_model.NAME,
        lease_s=2,
    )


@pytest.fixture
def model() -> ScriptedModel:
    return ScriptedModel()


@pytest.fixture
async def resources(settings, model):
    async with open_resources(settings, model) as opened:
        pool = opened.services.pool
        await pool.execute("TRUNCATE files, conversations, jobs, members CASCADE")
        await pool.execute("DELETE FROM use_cases WHERE tenant_id IS NOT NULL")
        await pool.execute("DELETE FROM tools WHERE tool NOT LIKE 'files:%'")
        await pool.executemany("INSERT INTO members VALUES ($1, $2, $3)", MEMBERS)
        yield opened


@pytest.fixture
def worker(resources) -> Worker:
    return Worker(resources)


@pytest.fixture
async def client(resources):
    transport = httpx.ASGITransport(create_app(resources))
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=30) as c:
        yield c


@pytest.fixture
async def running(worker):
    """A worker consuming jobs in the background, as in production."""
    task = asyncio.create_task(worker.run_forever())
    yield
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


def parse_sse(text: str) -> list[dict]:
    events = []
    for frame in text.split("\n\n"):
        fields = dict(line.split(": ", 1) for line in frame.splitlines() if ": " in line)
        if "event" in fields:
            events.append(
                {
                    "id": int(fields["id"]),
                    "type": fields["event"],
                    "data": json.loads(fields["data"]),
                }
            )
    return events


async def upload(client, name: str, content: bytes, wait: bool = True, headers=ALICE) -> dict:
    response = await client.post("/files", files={"file": (name, content)}, headers=headers)
    assert response.status_code == 202, response.text
    file = response.json()
    while wait and file["status"] in ("queued", "processing"):
        await asyncio.sleep(0.05)
        file = (await client.get(f"/files/{file['id']}", headers=headers)).json()
    return file


async def ask(client, question: str, *file_ids: str, conversation_id=None) -> list[dict]:
    body = {"question": question, "file_ids": file_ids, "conversation_id": conversation_id}
    response = await client.post("/ask", json=body, headers=ALICE)
    assert response.status_code == 200, response.text
    return parse_sse(response.text)
