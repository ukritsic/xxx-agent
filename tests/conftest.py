import asyncio
import contextlib
from pathlib import Path

import pytest
import uvicorn
from testcontainers.core.container import DockerContainer
from testcontainers.core.image import DockerImage
from testcontainers.core.wait_strategies import HealthcheckWaitStrategy, HttpWaitStrategy

from search_service.config import Settings as SearchSettings
from search_service.main import create_app as create_search_service
from tests import fake_models

SECRET = "test-secret-that-is-long-enough-for-hs256"  # not a real secret
LITELLM_KEY = "test-litellm-key"  # not a real secret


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


@pytest.fixture(scope="session")
async def litellm_url():
    async with serve(fake_models.create_app()) as url:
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
