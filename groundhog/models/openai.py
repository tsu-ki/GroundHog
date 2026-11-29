"""OpenAI Responses API adapter: `function_call` items (`call_id`, `name`, `arguments`), `function_call_output`, `usage.input_tokens`/`output_tokens`, `incomplete_details.reason`."""

import json
from typing import Any, Literal

import openai

from groundhog.models.base import ToolCall, Turn, Usage


def _strip_none(value: Any) -> Any:
    """Drop null fields; the request types refuse the nulls the response dump carries."""
    if isinstance(value, dict):
        return {k: _strip_none(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_strip_none(v) for v in value]
    return value


def _assistant_items(turn: dict) -> list[dict]:
    output = (turn.get("raw") or {}).get("output")
    if isinstance(output, list):
        return [_strip_none(item) for item in output]
    items: list[dict] = []
    if turn["text"]:
        items.append({"role": "assistant", "content": turn["text"]})
    for c in turn["tool_calls"]:
        items.append({"type": "function_call", "call_id": c["id"], "name": c["name"], "arguments": c["raw_args"]})
    return items


def to_request(system: str, messages: list[dict], tools: list[dict], max_tokens: int) -> dict:
    """Build the `responses.create` keyword arguments, except `model`, from neutral messages.

    The request is stateless (`store=False`): an assistant message is replayed as its turn's own output items.
    """
    items: list[dict] = []
    for m in messages:
        if m["role"] == "tool":
            items.append({"type": "function_call_output", "call_id": m["call_id"], "output": m["content"]})
        elif m["role"] == "assistant":
            items.extend(_assistant_items(m["turn"]))
        else:
            items.append({"role": "user", "content": m["content"]})
    return {
        "instructions": system,
        "input": items,
        "tools": [
            {
                "type": "function",
                "name": t["name"],
                "description": t["description"],
                "parameters": t["parameters"],
                "strict": False,
            }
            for t in tools
        ],
        "max_output_tokens": max_tokens,
        "store": False,
    }


def _parse_args(arguments: str) -> dict | None:
    try:
        parsed = json.loads(arguments)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def from_response(resp: dict) -> Turn:
    """Map a `Response.model_dump(mode="json")` dict to a Turn."""
    output = resp.get("output") or []
    text = "".join(
        part["text"]
        for item in output
        if item["type"] == "message"
        for part in item["content"]
        if part["type"] == "output_text"
    )
    calls = [
        ToolCall(item["call_id"], item["name"], _parse_args(item["arguments"]), item["arguments"])
        for item in output
        if item["type"] == "function_call"
    ]
    u = resp.get("usage")
    if not u:
        raise ValueError(f"response {resp.get('id')} has no usage (status {resp.get('status')})")
    reason = (resp.get("incomplete_details") or {}).get("reason")
    stop: Literal["end", "tool_use", "max_tokens", "other"]
    if resp.get("status") == "incomplete" and reason == "max_output_tokens":
        stop = "max_tokens"
    elif resp.get("status") == "completed":
        stop = "tool_use" if calls else "end"
    else:
        stop = "other"
    return Turn(
        text=text,
        tool_calls=calls,
        usage=Usage(u["input_tokens"], u["output_tokens"]),
        model_id=resp["model"],
        stop=stop,
        raw=resp,
    )


class OpenAIModel:
    """A GPT model through the Responses API. The client is created on first use, with the SDK's default credentials."""

    vendor = "openai"

    def __init__(self, name: str):
        self.name = name
        self._client: openai.OpenAI | None = None

    def complete(self, system: str, messages: list[dict], tools: list[dict], max_tokens: int) -> Turn:
        """Send one request and return the turn. SDK exceptions propagate."""
        if self._client is None:
            self._client = openai.OpenAI()
        kwargs: dict[str, Any] = to_request(system, messages, tools, max_tokens)
        resp = self._client.responses.create(model=self.name, **kwargs)
        return from_response(resp.model_dump(mode="json"))
