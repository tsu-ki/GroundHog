"""Gemini `generate_content` adapter.

Reads `function_call` parts (`id`, `name`, `args`), `function_response` parts,
`usage_metadata.prompt_token_count`/`candidates_token_count`/`thoughts_token_count` and `finish_reason`.

The model's parts are sent back whole because they carry `thought_signature`.
"""

import json
from typing import Any, Literal

from google import genai
from google.genai import types

from redeliverbench.models.base import ToolCall, Turn, Usage


def _parts(raw: dict) -> list[dict]:
    """The first candidate's content parts in a dumped response, or [] when there are none."""
    candidates = raw.get("candidates") or []
    return ((candidates[0].get("content") if candidates else None) or {}).get("parts") or []


def _model_content(turn: dict) -> types.Content | None:
    """The turn's own candidate content, every part unchanged, or None when the turn has nothing to send."""
    raw = turn.get("raw") or {}
    if _parts(raw):
        return types.Content.model_validate(raw["candidates"][0]["content"])
    parts: list[types.Part] = []
    if turn["text"]:
        parts.append(types.Part(text=turn["text"]))
    for c in turn["tool_calls"]:
        parts.append(types.Part(function_call=types.FunctionCall(name=c["name"], args=c["args"] or {})))
    return types.Content(role="model", parts=parts) if parts else None


def _vendor_call_ids(turn: dict) -> set[str]:
    return {p["function_call"]["id"] for p in _parts(turn.get("raw") or {}) if (p.get("function_call") or {}).get("id")}


def to_request(system: str, messages: list[dict], tools: list[dict], max_tokens: int) -> dict:
    """Build the `generate_content` keyword arguments, except `model`, from neutral messages.

    Consecutive tool messages become one user content of function-response parts.
    A call's `id` is echoed only when the vendor sent one.

    Raises ValueError when tool content is not a JSON object.
    """
    contents: list[types.Content] = []
    echo: set[str] = set()
    for m in messages:
        if m["role"] == "tool":
            part = types.Part(
                function_response=types.FunctionResponse(
                    id=m["call_id"] if m["call_id"] in echo else None,
                    name=m["name"],
                    response=json.loads(m["content"]),
                )
            )
            last = contents[-1] if contents else None
            if last and last.role == "user" and last.parts and all(p.function_response for p in last.parts):
                last.parts.append(part)
            else:
                contents.append(types.Content(role="user", parts=[part]))
        elif m["role"] == "assistant":
            echo = _vendor_call_ids(m["turn"])
            content = _model_content(m["turn"])
            if content:
                contents.append(content)
        else:
            contents.append(types.Content(role="user", parts=[types.Part(text=m["content"])]))
    config = types.GenerateContentConfig(
        system_instruction=system,
        max_output_tokens=max_tokens,
        tools=[
            types.Tool(
                function_declarations=[
                    types.FunctionDeclaration(
                        name=t["name"], description=t["description"], parameters_json_schema=t["parameters"]
                    )
                    for t in tools
                ]
            )
        ]
        if tools
        else None,
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
    )
    return {"contents": contents, "config": config}


def from_response(resp: dict) -> Turn:
    """Map a `GenerateContentResponse.model_dump(mode="json", exclude_none=True)` dict to a Turn.

    Raises ValueError for a response with no `usage_metadata` or `prompt_token_count`.
    """
    u = resp.get("usage_metadata")
    if not u or u.get("prompt_token_count") is None:
        raise ValueError(f"response has no {'prompt_token_count' if u else 'usage_metadata'}")
    candidates = resp.get("candidates") or []
    cand = candidates[0] if candidates else {}
    parts = _parts(resp)
    text = "".join(p["text"] for p in parts if p.get("text") and not p.get("thought") and not p.get("function_call"))
    calls: list[ToolCall] = []
    for p in parts:
        fc = p.get("function_call")
        if fc is None:
            continue
        args = fc.get("args")
        raw_args = "" if args is None else json.dumps(args)
        calls.append(
            ToolCall(
                fc.get("id") or f"call_{len(calls)}", fc["name"], args if isinstance(args, dict) else None, raw_args
            )
        )
    reason = cand.get("finish_reason")
    stop: Literal["end", "tool_use", "max_tokens", "other"]
    if reason == "MAX_TOKENS":
        stop = "max_tokens"
    elif reason == "STOP":
        stop = "tool_use" if calls else "end"
    else:
        stop = "other"
    return Turn(
        text=text,
        tool_calls=calls,
        usage=Usage(
            u["prompt_token_count"], (u.get("candidates_token_count") or 0) + (u.get("thoughts_token_count") or 0)
        ),
        model_id=resp.get("model_version") or "",
        stop=stop,
        raw=resp,
    )


# The SDK retries only when given retry options; without them a 429 reaches the harness,
# which re-runs the episode at once.
# Eight attempts wait about two minutes in all (1, 2, 4, ... 60 s), longer than a per-minute quota window.
RETRY = types.HttpRetryOptions(
    attempts=8, initial_delay=1.0, max_delay=60.0, http_status_codes=[408, 429, 500, 502, 503, 504]
)


class GeminiModel:
    """A Gemini model through `generate_content`.

    The client is created on first use, with the SDK's default credentials.
    """

    vendor = "google"

    def __init__(self, name: str):
        self.name = name
        self._client: genai.Client | None = None

    def complete(self, system: str, messages: list[dict], tools: list[dict], max_tokens: int) -> Turn:
        """Send one request and return the turn. SDK exceptions propagate."""
        if self._client is None:
            self._client = genai.Client(http_options=types.HttpOptions(retry_options=RETRY))
        kwargs: dict[str, Any] = to_request(system, messages, tools, max_tokens)
        resp = self._client.models.generate_content(model=self.name, **kwargs)
        return from_response(resp.model_dump(mode="json", exclude_none=True))
