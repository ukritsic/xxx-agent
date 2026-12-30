"""A rule-based chat model, so the tests run the whole system without a key or a network.

It is not a language model. It picks a tool from the file list, writes a simple calculation,
and quotes what the tool returned.
"""

import json
import re
from typing import Any
from uuid import uuid4

NAME = "demo-rules"
_AGGREGATES = [
    ("mean", r"average|mean|เฉลี่ย"),
    ("count", r"how many|count|number of|กี่|จำนวน"),
    ("max", r"highest|largest|maximum|\bmax\b|สูงสุด"),
    ("min", r"lowest|smallest|minimum|\bmin\b|ต่ำสุด"),
    ("sum", r"total|sum|รวม|ยอด"),
]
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
    previous = next((m["content"] for m in reversed(history) if m["role"] == "assistant"), "")
    if "save_report" in tools and previous and re.search(r"\bsave\b|บันทึก", question, re.I):
        return _call("save_report", title="Saved answer", body=previous)
    if "web_search" in tools and re.search(r"\bweb\b|internet|online|เว็บ", question, re.I):
        return _call("web_search", query=question)

    sheets = [f for f in files if "run_python" in f["use_tools"]]
    documents = [f for f in files if "search_document" in f["use_tools"]]
    wants_number = any(re.search(p, question, re.I) for _, p in _AGGREGATES)
    if sheets and (wants_number or not documents):
        code = _code(sheets[-1]["sheets"][0], question)
        return _call("run_python", file_ids=[sheets[-1]["file_id"]], code=code)
    if documents:
        ids = [f["file_id"] for f in documents]
        return _call("search_document", query=question, file_ids=ids)
    return _text("There is no file in this chat that I can read.")


def _after_tool(call: Block, result: str, tools: list[str]) -> Block:
    if re.match(r"[A-Z_]+: ", result):  # a failed tool starts with its error code
        return _text(f"I could not do that. {result}")
    if call["name"] == "save_report":
        return _text("The report is saved.")
    data = json.loads(result)
    if call["name"] == "run_python":
        return _text(f"{data['output'].strip()} (Source: {'; '.join(data['sources'])})")
    if call["name"] == "web_search":
        if not data["results"] or "web_fetch" not in tools:
            return _text("I found nothing about that on the web.")
        return _call("web_fetch", url=data["results"][0]["url"])
    if call["name"] == "web_fetch":
        return _text(f"{data['text'].splitlines()[0]} (Source: {data['source']})")
    if not data["passages"]:
        return _text("I could not find anything about that in the document.")
    # The line closest to the question, taken from the best passage.
    best = next((p for p in data["passages"] if p["keyword_match"]), data["passages"][0])
    wanted = _trigrams(json.loads(call["arguments"])["query"])
    lines = [line for line in best["text"].split("\n") if line]
    line = max(lines, key=lambda t: len(wanted & _trigrams(t)))
    return _text(f"{line} (Source: {best['source']})")


def _code(sheet: dict[str, Any], question: str) -> str:
    asked = question.lower()
    function = next((name for name, p in _AGGREGATES if re.search(p, asked)), "count")
    numeric = [c["name"] for c in sheet["columns"] if c["type"] == "number"]
    named = [c for c in numeric if any(w in asked for w in re.findall(r"\w{3,}", c.lower()))]
    column = (named or numeric[-1:] or [None])[0]
    if function == "count" or column is None:
        result = 'print("Rows:", len(df))'
    else:
        result = f'print({f"{function} of {column}:"!r}, df[{column!r}].{function}(), "from", len(df), "rows")'  # noqa: E501
    return f"""import pandas as pd

df = {sheet["read_with"]}
question = {asked!r}
for column in df.select_dtypes(exclude="number"):
    mentioned = [v for v in df[column].unique() if isinstance(v, str) and v.lower() in question]
    if mentioned:
        df = df[df[column].isin(mentioned)]
{result}
"""


def _trigrams(text: str) -> set[str]:
    """Works for Thai too, which has no spaces between words."""
    text = text.lower()
    return {text[i : i + 3] for i in range(len(text) - 2)}


def _text(text: str) -> Block:
    return {"type": "text", "text": text}


def _call(name: str, **arguments: Any) -> Block:
    return {"type": "tool_use", "id": f"call_{uuid4().hex}", "name": name, "input": arguments}
