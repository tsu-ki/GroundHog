"""Chat Completions adapter for the vendors in `VENDORS`.

Reads `choices[0].message` (`content`, `tool_calls`), `finish_reason` and `usage.prompt_tokens`/`completion_tokens`/
`total_tokens`. An answer is sent back with its reasoning fields, which these vendors ask for in tool loops.
"""

import os
from typing import Any, Literal

import openai

from redeliverbench.models.base import ToolCall, Turn, Usage
from redeliverbench.models.openai import parse_args

# Vendor: base URL and the environment variable that holds its key.
VENDORS: dict[str, tuple[str, str]] = {
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    "zai": ("https://api.z.ai/api/paas/v4", "ZAI_API_KEY"),
    "kilo": ("https://api.kilo.ai/api/gateway", "KILO_API_KEY"),
}
# Vendors that serve their free models without a key too, with one quota for everyone behind a network address.
KEY_OPTIONAL = {"kilo"}

# Six retries wait about 20 seconds in all. A quota that refills later is the runner's to wait for, because a refused
# call can count against a daily allowance.
MAX_RETRIES = 6


class AnswerError(ValueError):
    """An error that a vendor sent with HTTP 200, in place of an answer or beside a partial one.

    `code` is the vendor's, as a rule an HTTP status.
    """

    def __init__(self, text: str, code: object):
        super().__init__(text)
        self.code = code


_REASONING = ("reasoning_content", "reasoning", "reasoning_details")


def _assistant(turn: dict) -> dict:
    """The turn's own message with its text, calls and reasoning, or one rebuilt from the turn when `raw` has none."""
    choices = (turn.get("raw") or {}).get("choices") or [{}]
    own = choices[0].get("message") or {}
    calls = own.get("tool_calls") or [
        {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["raw_args"]}}
        for c in turn["tool_calls"]
    ]
    message = {"role": "assistant", "content": turn["text"], **{k: own[k] for k in _REASONING if k in own}}
    return {**message, "tool_calls": calls} if calls else message


def to_request(system: str, messages: list[dict], tools: list[dict], max_tokens: int) -> dict:
    """Build the `chat.completions.create` keyword arguments, except `model`, from neutral messages."""
    out: list[dict] = [{"role": "system", "content": system}]
    for m in messages:
        if m["role"] == "tool":
            out.append({"role": "tool", "tool_call_id": m["call_id"], "content": m["content"]})
        elif m["role"] == "assistant":
            out.append(_assistant(m["turn"]))
        else:
            out.append({"role": "user", "content": m["content"]})
    request: dict[str, Any] = {"messages": out, "max_tokens": max_tokens}
    if tools:
        request["tools"] = [
            {"type": "function", "function": {k: t[k] for k in ("name", "description", "parameters")}} for t in tools
        ]
    return request


def from_response(resp: dict) -> Turn:
    """Map a `ChatCompletion.model_dump(mode="json", exclude_none=True)` dict to a Turn.

    Output tokens are the larger of `completion_tokens` and `total_tokens - prompt_tokens`, because a vendor may leave
    reasoning out of the first. Raises AnswerError for a response with an error or no answer, and ValueError for one
    without the three integer counts.
    """
    head = f"response {resp.get('id')}: "
    choice = (resp.get("choices") or [{}])[0]
    error = resp.get("error") or choice.get("error")
    if error or "message" not in choice or choice.get("finish_reason") == "error":
        raise AnswerError(f"{head}no answer, error {error!r}", error.get("code") if isinstance(error, dict) else None)
    u = resp.get("usage") or {}
    prompt, completion, total = (u.get(k) for k in ("prompt_tokens", "completion_tokens", "total_tokens"))
    if type(prompt) is not int or type(completion) is not int or type(total) is not int:
        raise ValueError(f"{head}usage needs integer prompt_tokens, completion_tokens and total_tokens, got {u!r}")
    message = choice["message"]
    calls = [
        ToolCall(c["id"], c["function"]["name"], parse_args(c["function"]["arguments"]), c["function"]["arguments"])
        for c in message.get("tool_calls") or []
    ]
    stop: Literal["end", "tool_use", "max_tokens", "other"]
    if choice.get("finish_reason") == "length":
        stop = "max_tokens"
    elif choice.get("finish_reason") in ("stop", "tool_calls"):
        stop = "tool_use" if calls else "end"
    else:
        stop = "other"
    return Turn(
        text=message.get("content") or "",
        tool_calls=calls,
        usage=Usage(prompt, max(completion, total - prompt)),
        model_id=resp["model"],
        stop=stop,
        raw=resp,
    )


class ChatModel:
    """The model `name` through the Chat Completions endpoint of `vendor`, a key of `VENDORS`.

    Raises RuntimeError at construction when the vendor needs a key and it is missing or empty. The client is built on
    first use, which reads the key again; the key is not kept on the instance.

    `max_price` is the most OpenRouter may charge, as US$ per million input and output tokens. It refuses a call that no
    provider serves within that price.
    """

    def __init__(self, vendor: str, name: str, max_price: tuple[float, float] | None = None):
        self.vendor = vendor
        self.name = name
        self.max_price = max_price
        self._client: openai.OpenAI | None = None
        self._key()

    def _key(self) -> str | None:
        variable = VENDORS[self.vendor][1]
        key = os.environ.get(variable) or None
        if key is None and self.vendor not in KEY_OPTIONAL:
            raise RuntimeError(f"{variable} is not set")
        return key

    def complete(self, system: str, messages: list[dict], tools: list[dict], max_tokens: int) -> Turn:
        """Send one request and return the turn.

        Raises ValueError for a response `from_response` rejects. SDK exceptions propagate.
        """
        key = self._key()
        if self._client is None:
            # Without a value for api_key the SDK would read OPENAI_API_KEY.
            self._client = openai.OpenAI(
                base_url=VENDORS[self.vendor][0], api_key=key or "none", max_retries=MAX_RETRIES
            )
        # Omit() drops a header the SDK would send: an OpenAI account's ids, and the placeholder for a missing key.
        # Any because the SDK types header values as str.
        drop: Any = {"OpenAI-Organization": openai.Omit(), "OpenAI-Project": openai.Omit()}
        if key is None:
            drop["Authorization"] = openai.Omit()
        kwargs: dict[str, Any] = to_request(system, messages, tools, max_tokens)
        if self.max_price is not None:
            prompt, completion = self.max_price
            kwargs["extra_body"] = {"provider": {"max_price": {"prompt": prompt, "completion": completion}}}
        resp = self._client.chat.completions.create(model=self.name, extra_headers=drop, **kwargs)
        return from_response(resp.model_dump(mode="json", exclude_none=True))
