"""The stand-ins behave like the services they replace."""

from pathlib import Path

import httpx
import pytest
import yaml

from agent_runtime.config import Settings
from sandbox import main as sandbox_module
from tests.conftest import serve
from web_search.main import Settings as WebSettings
from web_search.main import create_app as create_web_search


@pytest.fixture
async def sandbox(sandbox_url):
    async with httpx.AsyncClient(base_url=sandbox_url, timeout=30) as http:
        id_ = (await http.post("/sandboxes")).json()["id"]
        http.base_url = f"{sandbox_url}/sandboxes/{id_}"
        yield http
        assert (await http.delete(f"{sandbox_url}/sandboxes/{id_}")).status_code == 204


async def test_sandbox_files_go_in_and_out(sandbox):
    assert (await sandbox.put("/files/in.txt", content=b"abc")).status_code == 204
    code = "open('out.txt', 'w').write(open('in.txt').read().upper()); print('ok')"
    result = (await sandbox.post("/execute", json={"code": code})).json()
    assert (result["exit_code"], result["stdout"]) == (0, "ok\n")
    assert (await sandbox.get("/files/out.txt")).content == b"ABC"
    await sandbox.delete(str(sandbox.base_url).rstrip("/"))
    assert (await sandbox.post("/execute", json={"code": "print(1)"})).status_code == 404


async def test_sandbox_stops_slow_code_and_reports_errors(sandbox):
    async def run(code, timeout_s=30):
        reply = await sandbox.post("/execute", json={"code": code, "timeout_s": timeout_s})
        return reply.json()

    assert (await run("while True: pass", 0.5))["timed_out"]
    failed = await run("1 / 0")
    assert failed["exit_code"] == 1 and "ZeroDivisionError" in failed["stderr"]
    much = await run("print('x' * 1_000_000)")
    assert len(much["stdout"]) == sandbox_module.MAX_OUTPUT_CHARS


async def test_code_cannot_see_the_service_settings_or_read_through_a_link(sandbox, monkeypatch):
    monkeypatch.setenv("SOME_SECRET", "do-not-show")
    code = "import os; print(dict(os.environ)); os.symlink('/etc/hosts', 'link')"
    result = (await sandbox.post("/execute", json={"code": code})).json()
    assert result["exit_code"] == 0 and "do-not-show" not in result["stdout"]
    assert (await sandbox.get("/files/link")).status_code == 404
    assert (await sandbox.put("/files/..%2Fescape", content=b"x")).status_code in (404, 422)


async def test_sandbox_ends_after_its_lifetime(sandbox_url, monkeypatch):
    monkeypatch.setattr(sandbox_module, "LIFETIME_S", -1)
    async with httpx.AsyncClient(base_url=sandbox_url) as http:
        id_ = (await http.post("/sandboxes")).json()["id"]
        reply = await http.post(f"/sandboxes/{id_}/execute", json={"code": "print(1)"})
    assert reply.status_code == 404


async def test_web_calls_can_fail():
    async with serve(create_web_search(WebSettings(web_delay_s=0, web_failure_rate=1))) as url:
        async with httpx.AsyncClient(base_url=url) as http:
            assert (await http.post("/search", json={"query": "laptop"})).status_code == 502


def test_litellm_offers_the_default_chat_model():
    path = Path(__file__).parent.parent / "given-services/llm_gateway/config.yaml"
    offered = {m["model_name"] for m in yaml.safe_load(path.read_text())["model_list"]}
    assert Settings.model_fields["model_name"].default in offered
