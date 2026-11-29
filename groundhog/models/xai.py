"""xAI through the OpenAI Responses adapter. Differences from it:

- the base URL is `https://api.x.ai/v1` and the key is `XAI_API_KEY`, never `OPENAI_API_KEY`;
- every request asks for `reasoning.encrypted_content`, so reasoning survives a stateless tool loop;
- billed output is `total_tokens - input_tokens`, which counts reasoning tokens whether or not `output_tokens` does.
"""

import dataclasses
import os
from typing import Any

import openai

from groundhog.models import openai as openai_adapter
from groundhog.models.base import Turn, Usage

BASE_URL = "https://api.x.ai/v1"
KEY_ENV = "XAI_API_KEY"


def to_request(system: str, messages: list[dict], tools: list[dict], max_tokens: int) -> dict:
    """Return the OpenAI request with `include` added."""
    return {**openai_adapter.to_request(system, messages, tools, max_tokens), "include": ["reasoning.encrypted_content"]}


def from_response(resp: dict) -> Turn:
    """Map a response dict to a Turn whose output tokens are `total_tokens - input_tokens`.

    Raises ValueError for an error object, a status other than completed or incomplete, an incomplete reason
    other than `max_output_tokens`, a missing usage or `total_tokens`, and a total that contradicts the counts.
    """
    head = f"response {resp.get('id')}: "
    status = resp.get("status")
    if resp.get("error") or status not in ("completed", "incomplete"):
        raise ValueError(f"{head}status {status!r}, error {resp.get('error')!r}")
    reason = (resp.get("incomplete_details") or {}).get("reason")
    if status == "incomplete" and reason != "max_output_tokens":
        raise ValueError(f"{head}incomplete for reason {reason!r}")
    turn = openai_adapter.from_response(resp)
    u = resp["usage"]
    total = u.get("total_tokens")
    if not isinstance(total, int) or isinstance(total, bool):
        raise ValueError(f"{head}total_tokens is {total!r}")
    billed = total - u["input_tokens"]
    if billed < u["output_tokens"]:
        raise ValueError(
            f"{head}counts contradict: input {u['input_tokens']}, output {u['output_tokens']}, total {total}"
        )
    return dataclasses.replace(turn, usage=Usage(u["input_tokens"], billed))


def _key() -> str:
    key = os.environ.get(KEY_ENV)
    if not key:
        raise RuntimeError(f"{KEY_ENV} is not set")
    return key


class XaiModel:
    """A Grok model through the Responses API.

    Raises RuntimeError at construction when `XAI_API_KEY` is missing or empty. The client is built on first
    use, which reads the key again; the key is not kept on the instance.
    """

    vendor = "xai"

    def __init__(self, name: str):
        _key()
        self.name = name
        self._client: openai.OpenAI | None = None

    def complete(self, system: str, messages: list[dict], tools: list[dict], max_tokens: int) -> Turn:
        """Send one request and return the turn. Raises RuntimeError when the key is missing or empty; SDK exceptions propagate."""
        if self._client is None:
            # Omit() removes the headers the SDK would send from OPENAI_ORG_ID and OPENAI_PROJECT_ID; its stubs type
            # the values as str only.
            drop: Any = {"OpenAI-Organization": openai.Omit(), "OpenAI-Project": openai.Omit()}
            self._client = openai.OpenAI(
                base_url=BASE_URL,
                api_key=_key(),
                default_headers=drop,
            )
        kwargs: dict[str, Any] = to_request(system, messages, tools, max_tokens)
        resp = self._client.responses.create(model=self.name, **kwargs)
        return from_response(resp.model_dump(mode="json", exclude_none=True))
