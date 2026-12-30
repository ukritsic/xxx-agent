"""The upload → ask → answer flow through the real API, queue, worker and databases.

Only the model is fake.
"""

import asyncio
import json
from dataclasses import replace

import httpx
import pytest
from mcp.server import MCPServer

from agent_runtime import jobs
from agent_runtime.agent import loop, token_buffer
from agent_runtime.jobs import LeaseLost
from agent_runtime.main import create_app
from agent_runtime.models import build_model
from agent_runtime.models.base import ModelUnavailable
from agent_runtime.reindex import requeue
from agent_runtime.worker import Worker
from shared.identity import Identity
from tests.conftest import (
    ADMIN,
    ALICE,
    BOB,
    HANDBOOK,
    ask,
    parse_sse,
    sales_xlsx,
    say,
    serve,
    upload,
    use,
)
from tests.test_ingestion import pdf_bytes


def types(events):
    return [e["type"] for e in events]


async def test_text_file_is_searched_and_cited(client, running, model):
    file = await upload(client, "handbook.txt", HANDBOOK.encode())
    assert (file["status"], file["capabilities"]) == ("ready", ["search_document"])

    model.script = [
        use("search_document", query="annual leave after 3 years", file_ids=[file["id"]]),
        say("You get 15 days (handbook.txt, lines 1-9)."),
    ]
    events = await ask(client, "How many leave days after 3 years?", file["id"])

    assert types(events) == ["run_started", "tool_started", "tool_finished", "token", "done"]
    assert "15 days of annual leave" in model.last_tool_result()["content"]
    done = events[-1]["data"]
    assert (done["status"], done["usage"]["steps"]) == ("completed", 3)
    assert [c["label"] for c in done["citations"]] == ["handbook.txt, lines 1-9"]


async def test_a_source_no_tool_returned_is_not_reported_as_a_citation(client, running, model):
    file = await upload(client, "handbook.txt", HANDBOOK.encode())
    model.script = [say("It is 99 days (handbook.txt, page 7).")]
    events = await ask(client, "How many?", file["id"])
    assert events[-1]["data"]["citations"] == []


async def test_a_cited_place_can_be_read_inside_its_tenant_only(client, running):
    text = await upload(client, "handbook.txt", HANDBOOK.encode())
    book = await upload(client, "sales.xlsx", sales_xlsx())
    table = await upload(client, "stock.csv", b"Item;Units\nMouse;nan\n\nLaptop;3\n")
    pdf = await upload(client, "rules.pdf", pdf_bytes("first page", "second page"))

    async def source(file, location, headers=ALICE):
        params = {"location": location}
        return await client.get(f"/files/{file['id']}/source", params=params, headers=headers)

    found = (await source(text, "lines 3-4")).json()
    assert (found["name"], found["position"]) == ("handbook.txt", "Lines 3-4 of 10")
    assert found["lines"][0] == "Annual leave" and "15 days" in found["lines"][1]
    found = (await source(pdf, "page 2")).json()
    assert (found["position"], found["lines"]) == ("Page 2 of 2", ["second page"])

    found = (await source(book, 'sheet "Sales"')).json()["table"]
    assert found["header"] == ["Date", "Branch", "Product", "Units", "Amount (THB)"]
    assert found["rows"][0] == ["2026-01-05", "Bangkok", "Laptop", "3", "75000"]
    assert found["row_count"] == 4
    found = (await source(table, "")).json()["table"]
    assert found["rows"] == [["Mouse", "nan"], ["Laptop", "3"]]

    for file, wrong in ((pdf, "page 3"), (pdf, "page 0"), (text, "lines 90-99"), (book, "x")):
        assert (await source(file, wrong)).status_code == 404
    assert (await source(text, "lines 3-4", BOB)).status_code == 404
    await client.delete(f"/files/{text['id']}", headers=ALICE)
    assert (await source(text, "lines 3-4")).status_code == 404


async def test_excel_answer_comes_from_the_real_cells(client, running, model):
    file = await upload(client, "sales.xlsx", sales_xlsx())
    assert file["capabilities"] == ["run_python", "show_rows"]

    async def analyze(messages, _):
        """Uses the load call the runtime wrote for the model."""
        listing = messages[-1]["content"].split("\n")[1]
        [sheet] = json.loads(listing)[0]["sheets"]
        assert {"name": "Amount (THB)", "type": "number"} in sheet["columns"]
        code = f"""import pandas as pd
df = {sheet["read_with"]}
bangkok = df[df["Branch"] == "Bangkok"]
print(bangkok["Amount (THB)"].sum(), len(bangkok), len(df))"""
        return use("run_python", file_ids=[file["id"]], code=code)

    model.script = [analyze, say('130,000 THB (sales.xlsx, sheet "Sales")')]
    events = await ask(client, "Total for Bangkok?", file["id"])

    result = json.loads(model.last_tool_result()["content"])
    assert result["output"].split() == ["130000", "3", "4"]  # without the total row
    assert [c["label"] for c in events[-1]["data"]["citations"]] == ['sales.xlsx, sheet "Sales"']


async def test_the_user_sees_only_the_rows_they_asked_for(client, running, model):
    file = await upload(client, "sales.xlsx", sales_xlsx())
    filters = [
        {"column": "Branch", "op": "is", "values": ["bangkok"]},
        {"column": "Amount (THB)", "op": "at least", "values": [50000]},
    ]
    look = 'import pandas as pd\nprint("looked")'
    model.script = [
        use("show_rows", file_id=file["id"], sheet="Sales", filters=filters),
        # The whole sheet, cited afterwards under the same name, does not undo the filter.
        use("run_python", file_ids=[file["id"]], code=look),
        say("Two sales, now in the table."),  # shown even if the answer does not name the source
    ]
    events = await ask(client, "Show Bangkok sales of 50,000 or more", file["id"])
    counted = json.loads(model.requests[1][-1]["content"][0]["content"])
    assert (counted["matching_rows"], counted["all_rows"]) == (2, 4)  # no total row

    [citation] = events[-1]["data"]["citations"]
    chat = events[0]["data"]["conversation_id"]
    saved = (await client.get(f"/conversations/{chat}/messages", headers=ALICE)).json()
    assert saved[-1]["citations"] == [citation]

    url = f"/files/{file['id']}/source"
    place = {"location": citation["location"], "filters": json.dumps(citation["filters"])}
    table = (await client.get(url, params=place, headers=ALICE)).json()["table"]
    assert [row[0] for row in table["rows"]] == ["2026-01-05", "2026-02-03"]
    assert (table["row_count"], table["filter"]) == (
        2,
        {"conditions": ["Branch is bangkok", "Amount (THB) at least 50000"], "all_rows": 4},
    )
    assert (await client.get(url, params=place, headers=BOB)).status_code == 404
    for bad, status in (("nonsense", 422), ('[{"column":"X","op":"is","values":["1"]}]', 404)):
        assert (
            await client.get(url, params=place | {"filters": bad}, headers=ALICE)
        ).status_code == status


async def test_a_filter_that_cannot_work_is_explained_to_the_model(client, running, model):
    file = await upload(client, "sales.xlsx", sales_xlsx())
    text = await upload(client, "handbook.txt", HANDBOOK.encode())

    def show(file_id=file["id"], sheet="Sales", column="Branch", value="Bangkok"):
        wanted = [{"column": column, "op": "is", "values": [value]}]
        return use("show_rows", file_id=file_id, sheet=sheet, filters=wanted)

    tries = [show(value="Phuket"), show(column="City"), show(sheet="May"), show(text["id"])]
    model.script = [*tries, say("Sorry.")]
    await ask(client, "?", file["id"], text["id"])
    errors = [request[-1]["content"][0]["content"] for request in model.requests[1:]]
    assert [e.split(":")[0] for e in errors] == [
        "NO_ROWS",
        "UNKNOWN_COLUMN",
        "UNKNOWN_SHEET",
        "WRONG_TOOL",
    ]
    assert "Bangkok, Chiang Mai" in errors[0]  # so it can correct the value


async def test_the_whole_flow_works_with_the_demo_model(settings, resources):
    """No scripted model here: text, Excel, web and saving, through the fake LiteLLM."""
    demo = replace(resources, model=build_model(settings))
    task = asyncio.create_task(Worker(demo).run_forever())
    transport = httpx.ASGITransport(create_app(demo))
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=30) as client:
        text = await upload(client, "handbook.txt", HANDBOOK.encode())
        sheet = await upload(client, "sales.xlsx", sales_xlsx())

        async def answer(question, *files, conversation_id=None):
            events = await ask(client, question, *files, conversation_id=conversation_id)
            return events[-1]["data"], events[0]["data"]["conversation_id"]

        done, _ = await answer("What about annual leave after 3 years of service?", text["id"])
        assert "15 days" in done["answer"] and "handbook.txt, lines" in done["answer"]
        done, chat = await answer("Total amount for Bangkok?", sheet["id"])
        assert "130000" in done["answer"] and 'sheet "Sales"' in done["answer"]
        done, _ = await answer("Search the web for laptop price", text["id"])
        assert "25,000 THB" in done["answer"]
        assert done["citations"][0]["location"] == "https://it-prices.example/laptops"
        waiting, _ = await answer("Save it", conversation_id=chat)
        assert "130000" in waiting["input"]["body"]
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def test_tool_errors_go_back_to_the_model(client, running, model):
    sheet = await upload(client, "sales.xlsx", sales_xlsx())
    text = await upload(client, "handbook.txt", HANDBOOK.encode())
    seen = []

    def then(reply):
        async def step(messages, _):
            seen.append(messages[-1]["content"][0])
            return reply

        return step

    model.script = [
        use("run_python", file_ids=[text["id"]], code="print(1)"),
        then(use("run_python", file_ids=[sheet["id"]], code="print({}['city'])")),
        then(use("run_python", file_ids=[sheet["id"]])),
        then(use("delete_everything")),
        then(use("search_document", query="x", file_ids=["not-a-file"])),
        then(say("Sorry.")),
    ]
    events = await ask(client, "?", sheet["id"], text["id"])

    assert events[-1]["data"]["status"] == "completed"
    assert all(s["is_error"] for s in seen)
    codes = [s["content"].split(":")[0] for s in seen]
    assert codes == [
        "WRONG_TOOL",
        "PYTHON_FAILED",
        "INVALID_ARGUMENTS",
        "UNKNOWN_TOOL",
        "FILE_NOT_FOUND",
    ]
    assert "KeyError: 'city'" in seen[1]["content"]  # the model sees the real error


async def test_loop_stops_at_the_step_limit(client, running, model, settings):
    settings.run_step_limit = 4
    file = await upload(client, "sales.xlsx", sales_xlsx())
    model.script = [use("run_python", file_ids=[file["id"]], code="print(1)") for _ in range(10)]
    events = await ask(client, "Loop forever", file["id"])
    done = events[-1]["data"]
    assert (done["status"], done["stop_reason"]) == ("stopped_by_limit", "step_limit")
    assert done["usage"]["steps"] == 4 and len(model.requests) == 2
    assert "step limit" in done["answer"]


async def test_loop_stops_at_time_and_cost_limits(client, running, model, settings):
    file = await upload(client, "handbook.txt", HANDBOOK.encode())

    async def slow(_, on_text):
        await on_text("Part of the answer")
        await asyncio.sleep(30)

    settings.run_time_limit_s = 0.5
    model.script = [slow]
    done = (await ask(client, "?", file["id"]))[-1]["data"]
    assert done["stop_reason"] == "time_limit"
    assert done["answer"].startswith("Part of the answer")

    settings.run_time_limit_s = 60
    settings.run_cost_limit_usd = 0.000001
    model.script = [use("search_document", query="x", file_ids=[file["id"]])]
    done = (await ask(client, "?", file["id"]))[-1]["data"]
    assert done["stop_reason"] == "cost_limit"


async def test_follow_up_sees_the_conversation(client, running, model):
    file = await upload(client, "handbook.txt", HANDBOOK.encode())
    model.script = [say("15 days"), say("Yes")]
    events = await ask(client, "How many leave days?", file["id"])
    conversation = events[0]["data"]["conversation_id"]
    await ask(client, "Can I carry them over?", conversation_id=conversation)

    assert [m["role"] for m in model.requests[1]] == ["user", "assistant", "user"]
    assert model.requests[1][0]["content"] == "How many leave days?"
    assert model.requests[1][2]["content"].endswith("Can I carry them over?")
    saved = (await client.get(f"/conversations/{conversation}/messages", headers=ALICE)).json()
    assert [m["content"] for m in saved][1::2] == ["15 days", "Yes"]


async def test_gateway_restart_resets_partial_text_and_retries(client, running, model, monkeypatch):
    monkeypatch.setattr(loop, "MODEL_RETRY_DELAYS_S", (0, 0))
    monkeypatch.setattr(token_buffer, "FLUSH_S", 0)
    file = await upload(client, "handbook.txt", HANDBOOK.encode())

    async def dies_midway(_, on_text):
        await on_text("Half an ans")
        return ModelUnavailable("restarting")

    model.script = [dies_midway, say("Full answer")]
    events = await ask(client, "?", file["id"])
    assert types(events) == ["run_started", "token", "step_reset", "token", "done"]
    assert events[-1]["data"]["answer"] == "Full answer"

    model.script = [ModelUnavailable("down")] * 3
    done = (await ask(client, "?", file["id"]))[-1]["data"]
    assert (done["status"], done["stop_reason"]) == ("failed", "model_unavailable")


async def pause_for_approval(client, model):
    file = await upload(client, "handbook.txt", HANDBOOK.encode())
    model.script = [use("save_report", title="Leave", body="15 days")]
    events = await ask(client, "Save it", file["id"])
    assert types(events) == ["run_started", "approval_required"]
    run_id, request = events[0]["data"]["run_id"], events[-1]["data"]
    assert request["input"] == {"title": "Leave", "body": "15 days"}
    assert (await client.get("/reports", headers=ALICE)).json() == []
    return run_id, f"/runs/{run_id}/approvals/{request['approval_id']}", events[-1]["id"]


async def follow(client, run_id, after):
    headers = ALICE | {"Last-Event-ID": str(after)}
    return parse_sse((await client.get(f"/runs/{run_id}/events", headers=headers)).text)


async def test_approved_tool_runs_once_and_the_run_continues(client, running, model):
    run_id, url, last = await pause_for_approval(client, model)
    model.script = [say("Saved.")]
    other = await client.post(url, json={"approved": True}, headers=BOB)
    assert other.status_code == 404
    assert (await client.post(url, json={"approved": True}, headers=ALICE)).status_code == 202
    assert (await client.post(url, json={"approved": True}, headers=ALICE)).status_code == 409

    events = await follow(client, run_id, last)
    assert types(events) == ["tool_started", "tool_finished", "token", "done"]
    saved = (await client.get("/reports", headers=ALICE)).json()
    assert [r["title"] for r in saved] == ["Leave"]
    assert (await client.get("/reports", headers=BOB)).json() == []


async def test_rejected_tool_never_runs(client, running, model):
    run_id, url, last = await pause_for_approval(client, model)
    model.script = [say("OK, not saved.")]
    await client.post(url, json={"approved": False}, headers=ALICE)
    events = await follow(client, run_id, last)
    assert events[-1]["data"]["status"] == "completed"
    assert model.last_tool_result()["content"].startswith("REJECTED_BY_USER")
    assert (await client.get("/reports", headers=ALICE)).json() == []


async def test_unanswered_approval_expires(client, running, model, resources, worker):
    run_id, url, last = await pause_for_approval(client, model)
    await resources.services.pool.execute("UPDATE approvals SET expires_at = now() - interval '1s'")
    await worker.expire_once()
    assert (await client.post(url, json={"approved": True}, headers=ALICE)).status_code == 409
    events = await follow(client, run_id, last)
    assert events[-1]["data"]["status"] == "expired"


async def test_cancel_while_writing_and_while_waiting(client, running, model, resources):
    run_id, _, last = await pause_for_approval(client, model)
    await client.post(f"/runs/{run_id}/cancel", headers=ALICE)
    assert (await follow(client, run_id, last))[-1]["data"]["status"] == "cancelled"

    file = await upload(client, "handbook.txt", HANDBOOK.encode())

    async def endless(_, on_text):
        while True:
            await on_text("word ")
            await asyncio.sleep(0.02)

    model.script = [endless]
    pending = asyncio.create_task(ask(client, "?", file["id"]))
    run_id = None
    while run_id is None:
        await asyncio.sleep(0.05)
        run_id = await resources.services.pool.fetchval(
            "SELECT id FROM runs WHERE status = 'running'"
        )
    await client.post(f"/runs/{run_id}/cancel", headers=ALICE)
    done = (await pending)[-1]["data"]
    assert done["status"] == "cancelled" and done["answer"].startswith("word ")


async def start_without_worker(client, resources, file_id, question="?"):
    """POST /ask streams until the run ends, so run it in the background."""
    task = asyncio.create_task(ask(client, question, file_id))
    while not await resources.services.pool.fetchval(
        "SELECT 1 FROM jobs WHERE kind = 'run' AND status = 'queued'"
    ):
        await asyncio.sleep(0.02)
    return task


async def ingest_now(client, resources, worker):
    file = await upload(client, "handbook.txt", HANDBOOK.encode(), wait=False)
    await worker.process(await jobs.claim(resources.services.pool, 10))
    return file


async def test_run_continues_after_its_worker_dies(client, resources, worker, model):
    file = await ingest_now(client, resources, worker)
    stream = await start_without_worker(client, resources, file["id"])
    stuck = asyncio.Event()

    async def hang(*_):
        stuck.set()
        await asyncio.sleep(60)

    model.script = [use("search_document", query="leave", file_ids=[file["id"]]), hang]
    pool = resources.services.pool
    dead = await jobs.claim(pool, lease_s=60)
    crashed = asyncio.create_task(worker._runner.run(dead))  # no heartbeat: like kill -9
    await stuck.wait()
    assert await jobs.claim(pool, 10) is None  # nobody can take it while the lease is valid
    await pool.execute("UPDATE jobs SET lease_until = now() - interval '1s' WHERE kind = 'run'")

    model.script = [say("15 days")]
    await Worker(resources).process(await jobs.claim(pool, 10))
    events = await stream
    assert types(events).count("tool_started") == 1  # the finished step was not repeated
    assert events[-1]["data"]["answer"] == "15 days"

    with pytest.raises(LeaseLost):  # the old worker wakes up and cannot write
        async with dead.tx():
            pass
    crashed.cancel()


async def test_clean_shutdown_hands_the_run_over_at_once(client, resources, worker, model):
    file = await ingest_now(client, resources, worker)
    stream = await start_without_worker(client, resources, file["id"])
    stuck = asyncio.Event()

    async def hang(*_):
        stuck.set()
        await asyncio.sleep(60)

    model.script = [hang]
    pool = resources.services.pool
    task = asyncio.create_task(worker.process(await jobs.claim(pool, 10)))
    await stuck.wait()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)

    model.script = [say("Done")]
    lease = await jobs.claim(pool, 10)
    assert lease.attempts == 1
    await worker.process(lease)
    assert (await stream)[-1]["data"]["answer"] == "Done"


async def test_a_shutdown_while_a_job_ends_is_not_lost(client, worker, monkeypatch):
    await upload(client, "handbook.txt", HANDBOOK.encode(), wait=False)
    ending = asyncio.Event()

    async def slow_to_stop(_):
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            ending.set()
            await asyncio.sleep(0.1)
            raise

    monkeypatch.setattr(worker, "_heartbeat", slow_to_stop)
    task = asyncio.create_task(worker.run_forever())
    await ending.wait()
    task.cancel()
    stopped, _ = await asyncio.wait({task}, timeout=2)
    task.cancel()
    assert stopped


async def test_a_job_that_keeps_crashing_ends_with_an_error(client, resources, worker, model):
    file = await ingest_now(client, resources, worker)
    stream = await start_without_worker(client, resources, file["id"])
    await resources.services.pool.execute("UPDATE jobs SET attempts = 5 WHERE kind = 'run'")
    await worker.process(await jobs.claim(resources.services.pool, 10))
    assert (await stream)[-1]["data"]["status"] == "failed"


async def test_only_one_run_at_a_time_per_conversation(client, running, model):
    file = await upload(client, "handbook.txt", HANDBOOK.encode())
    model.script = [use("save_report", title="a", body="b")]
    events = await ask(client, "Save", file["id"])
    body = {"question": "Again?", "conversation_id": events[0]["data"]["conversation_id"]}
    assert (await client.post("/ask", json=body, headers=ALICE)).status_code == 409


async def test_events_can_be_replayed_from_any_point(client, running, model):
    file = await upload(client, "handbook.txt", HANDBOOK.encode())
    model.script = [use("search_document", query="leave", file_ids=[file["id"]]), say("ok")]
    events = await ask(client, "?", file["id"])
    assert [e["id"] for e in events] == list(range(1, len(events) + 1))
    assert await follow(client, events[0]["data"]["run_id"], 2) == events[2:]


async def test_tenants_cannot_reach_each_other(client, running, model, resources):
    file = await upload(client, "handbook.txt", HANDBOOK.encode())
    model.script = [say("ok")]
    started = (await ask(client, "?", file["id"]))[0]["data"]
    for url in (
        f"/files/{file['id']}",
        f"/runs/{started['run_id']}",
        f"/runs/{started['run_id']}/events",
        f"/conversations/{started['conversation_id']}/messages",
    ):
        assert (await client.get(url, headers=BOB)).status_code == 404
        assert (await client.get(url)).status_code == 401
    body = {"question": "?", "file_ids": [file["id"]]}
    assert (await client.post("/ask", json=body, headers=BOB)).status_code == 404
    bob = Identity(tenant_id="globex", user_id="bob")
    assert await resources.services.search.search(bob, [file["id"]], "leave") == []


async def test_deleted_file_is_hidden_and_erased(client, running, model, resources):
    file = await upload(client, "handbook.txt", HANDBOOK.encode())
    model.script = [say("ok")]
    conversation = (await ask(client, "?", file["id"]))[0]["data"]["conversation_id"]
    assert (await client.delete(f"/files/{file['id']}", headers=ALICE)).status_code == 202
    assert (await client.get(f"/files/{file['id']}", headers=ALICE)).status_code == 404

    model.script = [use("search_document", query="leave", file_ids=[file["id"]]), say("gone")]
    await ask(client, "Still there?", conversation_id=conversation)
    assert model.last_tool_result()["content"].startswith("FILE_NOT_FOUND")
    while await resources.services.pool.fetchval("SELECT 1 FROM jobs WHERE status <> 'done'"):
        await asyncio.sleep(0.05)
    alice = Identity(tenant_id="acme", user_id="alice")
    assert await resources.services.search.search(alice, [file["id"]], "leave") == []
    with pytest.raises(FileNotFoundError):
        async with resources.services.store.open_local(file["id"]):
            pass


async def test_a_chat_can_be_renamed_by_its_owner_only(client, running, model):
    file = await upload(client, "handbook.txt", HANDBOOK.encode())
    model.script = [say("ok")]
    chat = (await ask(client, "?", file["id"]))[0]["data"]["conversation_id"]
    url = f"/conversations/{chat}"
    renamed = await client.patch(url, json={"title": "  Leave policy "}, headers=ALICE)
    assert (renamed.status_code, renamed.json()["title"]) == (200, "Leave policy")
    for title in ("   ", "x" * 81):
        assert (await client.patch(url, json={"title": title}, headers=ALICE)).status_code == 422
    assert (await client.patch(url, json={"title": "Mine"}, headers=BOB)).status_code == 404
    chats = (await client.get("/conversations", headers=ALICE)).json()
    assert [c["title"] for c in chats] == ["Leave policy"]


async def test_a_deleted_chat_is_erased_for_its_owner_only(client, running, model, resources):
    file = await upload(client, "handbook.txt", HANDBOOK.encode())
    model.script = [say("one"), say("two")]
    kept, gone = [
        (await ask(client, q, file["id"]))[0]["data"]["conversation_id"] for q in ("Keep", "Drop")
    ]
    assert (await client.delete(f"/conversations/{gone}", headers=BOB)).status_code == 404
    assert (await client.delete(f"/conversations/{gone}", headers=ALICE)).status_code == 204
    assert (await client.delete(f"/conversations/{gone}", headers=ALICE)).status_code == 404
    chats = (await client.get("/conversations", headers=ALICE)).json()
    assert [c["id"] for c in chats] == [kept]
    assert (await client.get(f"/files/{file['id']}", headers=ALICE)).status_code == 200
    pool = resources.services.pool
    assert await pool.fetchval("SELECT COUNT(*) FROM runs") == 1
    assert await pool.fetchval("SELECT COUNT(*) FROM steps") == 1
    assert await pool.fetchval("SELECT COUNT(*) FROM messages") == 2


async def test_deleting_a_chat_stops_the_answer_being_written(client, running, model, resources):
    file = await upload(client, "handbook.txt", HANDBOOK.encode())
    writing, go_on = asyncio.Event(), asyncio.Event()

    async def slow(messages, on_text):
        writing.set()
        await go_on.wait()
        return say("Too late")

    model.script = [slow, say("Still working")]
    first = asyncio.create_task(ask(client, "?", file["id"]))
    await writing.wait()
    chat = (await client.get("/conversations", headers=ALICE)).json()[0]["id"]
    assert (await client.delete(f"/conversations/{chat}", headers=ALICE)).status_code == 204
    go_on.set()
    assert "done" not in [e["type"] for e in await first]

    pool = resources.services.pool
    assert await pool.fetchval("SELECT COUNT(*) FROM runs") == 0
    assert await pool.fetchval("SELECT COUNT(*) FROM jobs WHERE kind = 'run'") == 0
    assert (await ask(client, "?", file["id"]))[-1]["data"]["answer"] == "Still working"


async def test_a_job_whose_chat_is_gone_is_dropped(resources, worker):
    pool = resources.services.pool
    await pool.execute("INSERT INTO jobs (kind, ref_id) VALUES ('run', gen_random_uuid())")
    await worker.process(await jobs.claim(pool, 10))
    assert await pool.fetchval("SELECT status FROM jobs") == "done"


async def test_documents_can_be_indexed_again(client, running, model, resources):
    text = await upload(client, "handbook.txt", HANDBOOK.encode())
    sheet = await upload(client, "sales.xlsx", sales_xlsx())
    alice = Identity(tenant_id="acme", user_id="alice")
    search = resources.services.search
    await search.delete_file(alice, text["id"])  # as if the collection were new and empty
    async with resources.services.pool.acquire() as conn:
        assert await requeue(conn) == 1  # a spreadsheet is not in the index
    while (await client.get(f"/files/{text['id']}", headers=ALICE)).json()["status"] != "ready":
        await asyncio.sleep(0.05)
    assert await search.search(alice, [text["id"]], "leave")
    assert (await client.get(f"/files/{sheet['id']}", headers=ALICE)).json()["status"] == "ready"


async def test_hybrid_search_finds_thai_words(client, running, resources):
    file = await upload(client, "handbook.txt", ("filler line\n" * 300 + HANDBOOK).encode())
    alice = Identity(tenant_id="acme", user_id="alice")
    hits = await resources.services.search.search(alice, [file["id"]], "ลาป่วยได้กี่วัน", 3)
    assert "ลาป่วย" in hits[0].content and hits[0].keyword_match


async def test_bad_uploads_are_refused(client, running, settings):
    settings.max_upload_mb = 1

    async def status(name, content):
        response = await client.post("/files", files={"file": (name, content)}, headers=ALICE)
        return response.status_code

    assert await status("a.exe", b"MZ") == 415
    assert await status("a.pdf", b"not a pdf") == 415
    assert await status("a.txt", b"") == 422
    assert await status("a.txt", b"x" * (1024 * 1024 + 1)) == 413
    broken = await upload(client, "a.xlsx", b"PK\x03\x04 broken")
    assert broken["status"] == "failed" and "damaged" in broken["error"]
    body = {"question": "?", "file_ids": [broken["id"]]}
    assert (await client.post("/ask", json=body, headers=ALICE)).status_code == 409


async def test_a_second_team_adds_its_own_mcp_server(client, running, model, resources, settings):
    """Their server, their tool and their use case. No code of ours changes."""
    theirs = MCPServer("weather")

    @theirs.tool()
    async def forecast(city: str) -> str:
        """Weather for a city."""
        if city == "slow":
            await asyncio.sleep(5)
        if city == "broken":
            raise RuntimeError("secret detail")
        return f"{city}: sunny"

    @theirs.tool()
    async def not_in_the_manifest() -> str:
        """Published by the server but never allowed."""
        return "should not run"

    pool = resources.services.pool
    await pool.execute("INSERT INTO tools VALUES ('weather:forecast', false, 1)")
    await pool.execute(
        "INSERT INTO role_tools VALUES ('analyst', 'weather:forecast') ON CONFLICT DO NOTHING"
    )
    weather = {"name": "Weather", "instructions": "You report weather."}
    created = await client.post(
        "/use-cases", json=weather | {"tools": ["weather:forecast"]}, headers=ADMIN
    )
    file = await upload(client, "handbook.txt", HANDBOOK.encode())
    model.script = [use("forecast", city="slow"), use("forecast", city="broken"),
                    use("forecast", town="x"), use("not_in_the_manifest"),
                    use("forecast", city="Bangkok"), say("Sunny")]  # fmt: skip
    body = {"question": "?", "file_ids": [file["id"]], "use_case_id": created.json()["id"]}
    async with serve(theirs.streamable_http_app(stateless_http=True)) as url:
        settings.mcp_servers["weather"] = f"{url}/mcp"
        events = parse_sse((await client.post("/ask", json=body, headers=ALICE)).text)

    assert events[-1]["data"]["answer"] == "Sunny"
    results = [m["content"][0]["content"] for m in model.requests[-1][2::2]]
    assert results[0].startswith("TIMEOUT")
    assert results[1].startswith("TOOL_FAILED") and "secret detail" not in results[1]
    assert results[2].startswith("INVALID_ARGUMENTS")
    assert results[3].startswith("UNKNOWN_TOOL")
    assert results[4] == "Bangkok: sunny"


async def test_tool_server_outage_is_reported_to_the_model(client, running, model, settings):
    file = await upload(client, "handbook.txt", HANDBOOK.encode())

    async def then_go_down(*_):
        settings.mcp_servers["files"] = "http://127.0.0.1:9/mcp"
        return use("search_document", query="leave", file_ids=[file["id"]])

    model.script = [then_go_down, say("Search is down.")]
    events = await ask(client, "?", file["id"])
    assert events[-1]["data"]["status"] == "completed"
    assert model.last_tool_result()["content"].startswith("TOOL_UNAVAILABLE")


async def test_a_chat_can_start_without_a_file(client, running, model):
    model.script = [say("Please add a file")]
    assert (await ask(client, "Hello"))[-1]["data"]["answer"] == "Please add a file"
    assert model.requests[0][-1]["content"].startswith("<files>\n[]\n</files>")


async def test_the_user_can_switch_tools_off_but_never_add_one(client, running, model, resources):
    async def offered(chosen):
        model.script = [use("search_document", query="x", file_ids=[]), say("Done")]
        body = {"question": "?", "tools": chosen}
        events = parse_sse((await client.post("/ask", json=body, headers=ALICE)).text)
        run_id = events[0]["data"]["run_id"]
        context = await resources.services.pool.fetchval(
            "SELECT context FROM runs WHERE id = $1", run_id
        )
        return {tool["name"] for tool in context["tools"]}

    assert await offered(["files:save_report", "files:made_up"]) == {"save_report"}
    # The model asks for the tool anyway, and it does not run.
    assert model.last_tool_result()["content"].startswith("UNKNOWN_TOOL")
    assert await offered([]) == set()
