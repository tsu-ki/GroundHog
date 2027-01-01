"""Anthropic Messages API adapter. `to_request` and `from_response` are pure."""

import json
from typing import Any, Literal

import anthropic

from redeliverbench.models.base import ToolCall, Turn, Usage

_STOP: dict[str, Literal["end", "tool_use", "max_tokens"]] = {
    "end_turn": "end",
    "tool_use": "tool_use",
    "max_tokens": "max_tokens",
}


# The dumped response carries null fields (caller, toolset_name, citations) that the request type refuses.
_KEYS = {
    "text": ("type", "text"),
    "tool_use": ("type", "id", "name", "input"),
    "thinking": ("type", "thinking", "signature"),
    "redacted_thinking": ("type", "data"),
}


def _assistant_blocks(turn: dict) -> list[dict]:
    raw_content = (turn.get("raw") or {}).get("content")
    if isinstance(raw_content, list):
        return [
            {k: b[k] for k in _KEYS[b["type"]]}
            for b in raw_content
            if b.get("type") in _KEYS and not (b["type"] == "text" and not b["text"])
        ]
    blocks: list[dict] = []
    if turn["text"]:
        blocks.append({"type": "text", "text": turn["text"]})
    for c in turn["tool_calls"]:
        blocks.append({"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["args"] or {}})
    return blocks


def to_request(system: str, messages: list[dict], tools: list[dict], max_tokens: int) -> dict:
    """Build the `messages.create` keyword arguments, except `model`, from neutral messages.

    Consecutive tool messages become one user message of `tool_result` blocks.
    """
    out: list[dict] = []
    for m in messages:
        if m["role"] == "tool":
            block = {"type": "tool_result", "tool_use_id": m["call_id"], "content": m["content"]}
            last = out[-1] if out else None
            if last and last["role"] == "user" and isinstance(last["content"], list):
                last["content"].append(block)
            else:
                out.append({"role": "user", "content": [block]})
        elif m["role"] == "assistant":
            blocks = _assistant_blocks(m["turn"])
            if blocks:
                out.append({"role": "assistant", "content": blocks})
        else:
            out.append({"role": "user", "content": m["content"]})
    return {
        "system": system,
        "max_tokens": max_tokens,
        "tools": [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in tools],
        "messages": out,
    }


def from_response(resp: dict) -> Turn:
    """Map a `Message.model_dump()` dict to a Turn."""
    text = "".join(b["text"] for b in resp["content"] if b["type"] == "text")
    calls = [
        ToolCall(b["id"], b["name"], b["input"] if isinstance(b["input"], dict) else None, json.dumps(b["input"]))
        for b in resp["content"]
        if b["type"] == "tool_use"
    ]
    u = resp["usage"]
    tokens = (
        (u["input_tokens"] or 0) + (u.get("cache_creation_input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0)
    )
    return Turn(
        text=text,
        tool_calls=calls,
        usage=Usage(tokens, u["output_tokens"]),
        model_id=resp["model"],
        stop=_STOP.get(resp["stop_reason"], "other"),
        raw=resp,
    )


class AnthropicModel:
    """Claude through the Messages API. The client is created on first use, with the SDK's default credentials."""

    vendor = "anthropic"

    def __init__(self, name: str):
        self.name = name
        self._client: anthropic.Anthropic | None = None

    def complete(self, system: str, messages: list[dict], tools: list[dict], max_tokens: int) -> Turn:
        """Send one request and return the turn. SDK exceptions propagate."""
        if self._client is None:
            self._client = anthropic.Anthropic()
        kwargs: dict[str, Any] = to_request(system, messages, tools, max_tokens)
        resp = self._client.messages.create(model=self.name, **kwargs)
        return from_response(resp.model_dump(mode="json"))
