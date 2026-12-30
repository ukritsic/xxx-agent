"""What the loop needs from a model. Messages are lists of blocks: text, thinking,
tool_use and tool_result. `litellm.py` translates them."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

OnText = Callable[[str], Awaitable[None]]


class ModelUnavailable(Exception):
    """Temporary failure, such as LiteLLM restarting. Worth retrying."""


class ModelRejected(Exception):
    """The request itself failed, such as a bad key. Retrying will not help."""


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    input: Any


@dataclass
class ModelReply:
    # tool_use: run the calls. end: final answer. truncated / refused: stop here.
    stop: Literal["tool_use", "end", "truncated", "refused"]
    content: list[dict[str, Any]] = field(default_factory=list)  # replayed unchanged
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""  # the one that answered, which LiteLLM can change to a fallback


class Model(Protocol):
    name: str

    async def stream(
        self,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        on_text: OnText,
    ) -> ModelReply: ...


def text_of(content: list[dict[str, Any]]) -> str:
    return "\n".join(b["text"] for b in content if b["type"] == "text").strip()


def calls_of(content: list[dict[str, Any]]) -> list[ToolCall]:
    return [ToolCall(b["id"], b["name"], b["input"]) for b in content if b["type"] == "tool_use"]
