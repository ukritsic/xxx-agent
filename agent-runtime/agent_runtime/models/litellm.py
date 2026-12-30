"""LiteLLM speaks the OpenAI chat format for every provider.

The agent loop and the database keep their own block format. It is translated only here, so
saved chats and paused runs do not depend on it.
"""

import json
from typing import Any

import httpx2
import openai

from agent_runtime.models.base import ModelRejected, ModelReply, ModelUnavailable, OnText

THINKING = ("thinking", "redacted_thinking")


class LiteLLMModel:
    """Any chat model, by the name it has in LiteLLM. LiteLLM holds the provider's key."""

    def __init__(self, name: str, effort: str, max_tokens: int, client: openai.AsyncOpenAI):
        self.name = name
        self._effort = effort
        self._max_tokens = max_tokens
        self._client = client

    async def stream(
        self,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        on_text: OnText,
    ) -> ModelReply:
        reply = _ReplyBuilder(self.name)
        try:
            async with await self._client.chat.completions.create(
                model=self.name,
                max_tokens=self._max_tokens,
                messages=to_openai(system, messages),
                tools=[_tool(t) for t in tools] or openai.omit,
                reasoning_effort=self._effort,
                stream=True,
                stream_options={"include_usage": True},
            ) as stream:
                async for chunk in stream:
                    if text := reply.add(chunk):
                        await on_text(text)
        except (openai.APIConnectionError, openai.RateLimitError) as exc:
            raise ModelUnavailable(type(exc).__name__) from exc
        except openai.APIStatusError as exc:
            if exc.status_code >= 500 or exc.status_code in (408, 409):
                raise ModelUnavailable(type(exc).__name__) from exc
            raise ModelRejected(f"{type(exc).__name__}: {exc.message}") from exc
        except (openai.APIError, httpx2.HTTPError) as exc:  # broke after the stream had started
            raise ModelUnavailable(type(exc).__name__) from exc
        except openai.OpenAIError as exc:
            raise ModelRejected(str(exc)) from exc
        return reply.build()


class _ReplyBuilder:
    """Puts the streamed pieces together."""

    def __init__(self, model: str):
        self._model = model
        self._text = ""
        self._thinking: list[dict[str, Any]] = []
        self._calls: dict[int, dict[str, str]] = {}
        self._finish: str | None = None
        self._usage: Any = None

    def add(self, chunk: Any) -> str:
        """Returns the new text, if any."""
        self._model = chunk.model or self._model
        self._usage = chunk.usage or self._usage
        if not chunk.choices:  # the last chunk carries only the usage
            return ""
        choice = chunk.choices[0]
        self._finish = choice.finish_reason or self._finish
        for part in choice.delta.tool_calls or []:
            call = self._calls.setdefault(part.index, {"id": "", "name": "", "arguments": ""})
            call["id"] = part.id or call["id"]
            if part.function:
                call["name"] = part.function.name or call["name"]
                call["arguments"] += part.function.arguments or ""
        # LiteLLM's own field. Claude needs its thinking back, unchanged, with the tool results.
        for part in getattr(choice.delta, "thinking_blocks", None) or []:
            self._add_thinking(part)
        text = choice.delta.content or ""
        self._text += text
        return text

    def _add_thinking(self, part: dict[str, Any]) -> None:
        if part["type"] != "thinking":
            self._thinking.append(part)
            return
        last = self._thinking[-1] if self._thinking else None
        if last is None or last["type"] != "thinking" or last["signature"]:  # signature = finished
            last = {"type": "thinking", "thinking": "", "signature": ""}
            self._thinking.append(last)
        last["thinking"] += part.get("thinking") or ""
        last["signature"] += part.get("signature") or ""

    def build(self) -> ModelReply:
        if self._finish is None:
            raise ModelUnavailable("the reply ended early")
        content = list(self._thinking)
        if self._text:
            content.append({"type": "text", "text": self._text})
        if self._finish in ("length", "content_filter"):  # its tool calls may be incomplete
            stop = "truncated" if self._finish == "length" else "refused"
        else:
            stop = "tool_use" if self._calls else "end"
            try:
                content += [
                    {
                        "type": "tool_use",
                        "id": call["id"],
                        "name": call["name"],
                        "input": json.loads(call["arguments"] or "{}"),
                    }
                    for _, call in sorted(self._calls.items())
                ]
            except ValueError as exc:  # not JSON at all: ask again
                raise ModelUnavailable("unreadable tool input") from exc
        return ModelReply(
            stop=stop,
            content=content,
            input_tokens=self._usage.prompt_tokens if self._usage else 0,
            output_tokens=self._usage.completion_tokens if self._usage else 0,
            model=self._model,
        )


def to_openai(system: str, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = [{"role": "system", "content": system}]
    for message in messages:
        content = message["content"]
        if isinstance(content, str):
            result.append({"role": message["role"], "content": content})
        elif message["role"] == "assistant":
            result.append(_assistant(content))
        else:
            # There is no error flag in this format. A failed result starts with its error code.
            result += [
                {"role": "tool", "tool_call_id": b["tool_use_id"], "content": b["content"]}
                for b in content
            ]
    return result


def _assistant(blocks: list[dict[str, Any]]) -> dict[str, Any]:
    text = "".join(b["text"] for b in blocks if b["type"] == "text")
    message: dict[str, Any] = {"role": "assistant", "content": text or None}
    if thinking := [b for b in blocks if b["type"] in THINKING]:
        message["thinking_blocks"] = thinking
    calls = [
        {
            "id": b["id"],
            "type": "function",
            "function": {
                "name": b["name"],
                "arguments": json.dumps(b["input"], ensure_ascii=False),
            },
        }
        for b in blocks
        if b["type"] == "tool_use"
    ]
    if calls:
        message["tool_calls"] = calls
    return message


def _tool(tool: dict[str, Any]) -> dict[str, Any]:
    function = {
        "name": tool["name"],
        "description": tool["description"],
        "parameters": tool["input_schema"],
    }
    return {"type": "function", "function": function}
