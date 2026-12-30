"""The real adapters, against a fake server. No key and no network."""

import json

import httpx
import httpx2
import openai
import pytest

from agent_runtime.models.base import ModelRejected, ModelUnavailable
from agent_runtime.models.litellm import LiteLLMModel
from search_service.config import Settings as SearchSettings
from search_service.embeddings import Embedder

TOOL = {"name": "search_document", "description": "d", "input_schema": {"type": "object"}}


def stream_body(*deltas, finish: str | None) -> str:
    """What LiteLLM streams: OpenAI chunks, then one with only the usage."""
    choices = [[{"index": 0, "delta": d, "finish_reason": None}] for d in deltas]
    if finish:
        choices.append([{"index": 0, "delta": {}, "finish_reason": finish}])
    common = {"id": "c1", "object": "chat.completion.chunk", "created": 1, "model": "answered-by"}
    chunks = [common | {"choices": c} for c in choices]
    usage = {"prompt_tokens": 12, "completion_tokens": 34, "total_tokens": 46}
    chunks.append(common | {"choices": [], "usage": usage})
    return "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"


def streams(body: str):
    headers = {"content-type": "text/event-stream"}
    return lambda _: httpx2.Response(200, text=body, headers=headers)


def tool_part(**function):
    return {"tool_calls": [{"index": 0, "function": function}]}


def gateway(handler) -> LiteLLMModel:
    client = openai.AsyncOpenAI(
        api_key="test",
        base_url="http://litellm.test/v1",
        max_retries=0,
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
    )
    return LiteLLMModel("claude-opus-5-6", "medium", 1000, client)


async def call(model: LiteLLMModel, messages=None):
    seen = []

    async def on_text(text):
        seen.append(text)

    messages = messages or [{"role": "user", "content": "hi"}]
    reply = await model.stream("sys", messages, [TOOL], on_text)
    return reply, seen


async def test_a_reply_is_put_together_and_sent_back_unchanged():
    requests = []
    first = {"index": 0, "id": "call_1", "type": "function"}
    body = stream_body(
        {"role": "assistant", "content": ""},
        {"thinking_blocks": [{"type": "thinking", "thinking": "Hm", "signature": None}]},
        {"thinking_blocks": [{"type": "thinking", "thinking": "m", "signature": None}]},
        {"thinking_blocks": [{"type": "thinking", "thinking": "", "signature": "sig1"}]},
        {"thinking_blocks": [{"type": "thinking", "thinking": "", "signature": "sig2"}]},
        {"thinking_blocks": [{"type": "redacted_thinking", "data": "x"}]},
        {"content": "Let me "},
        {"content": "look"},
        {"tool_calls": [first | {"function": {"name": "search_document", "arguments": ""}}]},
        tool_part(arguments='{"query": '),
        tool_part(arguments='"ลา"}'),
        {"tool_calls": [{"index": 1, "id": "call_2", "function": {"name": "list_all"}}]},
        finish="tool_calls",
    )

    def handler(request):
        assert request.headers["authorization"] == "Bearer test"
        requests.append((request.url.path, json.loads(request.content)))
        return streams(body)(request)

    model = gateway(handler)
    reply, seen = await call(model)
    assert seen == ["Let me ", "look"]
    assert (reply.stop, reply.model) == ("tool_use", "answered-by")
    assert (reply.input_tokens, reply.output_tokens) == (12, 34)
    thinking = [
        {"type": "thinking", "thinking": "Hmm", "signature": "sig1"},
        {"type": "thinking", "thinking": "", "signature": "sig2"},
        {"type": "redacted_thinking", "data": "x"},
    ]
    assert reply.content == [
        *thinking,
        {"type": "text", "text": "Let me look"},
        {
            "type": "tool_use",
            "id": "call_1",
            "name": "search_document",
            "input": {"query": "ลา"},
        },
        {"type": "tool_use", "id": "call_2", "name": "list_all", "input": {}},
    ]
    path, sent = requests[0]
    assert path == "/v1/chat/completions"
    assert (sent["model"], sent["reasoning_effort"]) == ("claude-opus-5-6", "medium")
    assert sent["stream_options"] == {"include_usage": True}
    assert sent["messages"] == [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "hi"},
    ]
    function = {"name": "search_document", "description": "d", "parameters": {"type": "object"}}
    assert sent["tools"] == [{"type": "function", "function": function}]

    results = [
        {"type": "tool_result", "tool_use_id": "call_1", "content": "found", "is_error": False},
        {"type": "tool_result", "tool_use_id": "call_2", "content": "BAD: no", "is_error": True},
    ]
    history = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": reply.content},
        {"role": "user", "content": results},
    ]
    await call(model, history)
    _, _, assistant, *answers = requests[1][1]["messages"]
    assert assistant["content"] == "Let me look"
    assert assistant["thinking_blocks"] == thinking
    assert [c["id"] for c in assistant["tool_calls"]] == ["call_1", "call_2"]
    assert json.loads(assistant["tool_calls"][0]["function"]["arguments"]) == {"query": "ลา"}
    assert answers == [
        {"role": "tool", "tool_call_id": "call_1", "content": "found"},
        {"role": "tool", "tool_call_id": "call_2", "content": "BAD: no"},
    ]


@pytest.mark.parametrize(
    ("reason", "stop"),
    [("stop", "end"), ("length", "truncated"), ("content_filter", "refused")],
)
async def test_stop_reasons(reason, stop):
    reply, _ = await call(gateway(streams(stream_body({"content": "x"}, finish=reason))))
    assert reply.stop == stop


async def test_a_tool_call_cut_off_by_the_output_limit_is_dropped():
    body = stream_body(tool_part(name="search_document", arguments='{"que'), finish="length")
    reply, _ = await call(gateway(streams(body)))
    assert (reply.stop, reply.content) == ("truncated", [])


@pytest.mark.parametrize(
    "body",
    [
        stream_body({"content": "x"}, finish=None),
        stream_body(tool_part(name="search_document", arguments="{oops"), finish="tool_calls"),
        'data: {"error": {"message": "provider failed", "code": "500"}}\n\n',
    ],
    ids=["ended early", "arguments are not JSON", "error inside the stream"],
)
async def test_a_broken_stream_is_tried_again(body):
    with pytest.raises(ModelUnavailable):
        await call(gateway(streams(body)))


@pytest.mark.parametrize(
    ("status", "error"),
    [(529, ModelUnavailable), (503, ModelUnavailable), (429, ModelUnavailable),
     (401, ModelRejected), (400, ModelRejected), (404, ModelRejected)],
)  # fmt: skip
async def test_errors_are_sorted_into_retry_or_not(status, error):
    body = {"error": {"type": "x", "message": "m"}}
    with pytest.raises(error):
        await call(gateway(lambda _: httpx2.Response(status, json=body)))


async def test_embedder_batches_keeps_order_and_checks_size():
    batches = []

    def handler(request):
        texts = json.loads(request.content)["input"]
        batches.append(len(texts))
        rows = [
            {"index": i, "embedding": [float(t.removeprefix("passage: "))] * 768}
            for i, t in enumerate(texts)
        ]
        return httpx.Response(200, json={"data": rows[::-1]})

    def embedder(handle):
        client = httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="http://e/")
        settings = SearchSettings(
            qdrant_url="", qdrant_api_key="", internal_token_secret="",
            litellm_url="", litellm_key="",
            embedding_model="e", embedding_dimensions=768,
            embedding_passage_prefix="passage: ",
        )  # fmt: skip
        return Embedder(settings, client)

    vectors = await embedder(handler).embed_passages([str(i) for i in range(70)])
    assert batches == [32, 32, 6]
    assert [v[0] for v in vectors] == list(range(70))

    def wrong(_):
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0]}]})

    with pytest.raises(ValueError, match="768"):
        await embedder(wrong).embed_query("1")
