"""A rule-based chat model, so the tests run the whole system without a key or a network.

It is not a language model. It picks a tool from the file list and quotes what the tool returned.
"""

import json
import re
from typing import Any
from uuid import uuid4

NAME = "demo-rules"
Block = dict[str, Any]


def reply(messages: list[dict[str, Any]], tools: list[str]) -> Block:
    """The next tool call, or the answer. Messages are in the OpenAI chat format."""
    last = messages[-1]
    if last["role"] == "tool":
        call = next(m for m in reversed(messages) if m.get("tool_calls"))["tool_calls"][0]
        return _after_tool(call["function"], last["content"], tools)
    return _first_step(last["content"], messages[:-1], tools)


def _first_step(content: str, history: list[dict[str, Any]], tools: list[str]) -> Block:
    listing, _, question = content.removeprefix("<files>\n").partition("\n</files>\n\n")
    files = json.loads(listing)

    documents = [f for f in files if "search_document" in f["use_tools"]]
    if documents:
        ids = [f["file_id"] for f in documents]
        return _call("search_document", query=question, file_ids=ids)
    return _text("There is no file in this chat that I can read.")


def _after_tool(call: Block, result: str, tools: list[str]) -> Block:
    if re.match(r"[A-Z_]+: ", result):  # a failed tool starts with its error code
        return _text(f"I could not do that. {result}")
    data = json.loads(result)
    if not data["passages"]:
        return _text("I could not find anything about that in the document.")
    # The line closest to the question, taken from the best passage.
    best = next((p for p in data["passages"] if p["keyword_match"]), data["passages"][0])
    wanted = _trigrams(json.loads(call["arguments"])["query"])
    lines = [line for line in best["text"].split("\n") if line]
    line = max(lines, key=lambda t: len(wanted & _trigrams(t)))
    return _text(f"{line} (Source: {best['source']})")


def _trigrams(text: str) -> set[str]:
    """Works for Thai too, which has no spaces between words."""
    text = text.lower()
    return {text[i : i + 3] for i in range(len(text) - 2)}


def _text(text: str) -> Block:
    return {"type": "text", "text": text}


def _call(name: str, **arguments: Any) -> Block:
    return {"type": "tool_use", "id": f"call_{uuid4().hex}", "name": name, "input": arguments}
