"""Model interface: turn types, the Model protocol and a scripted fake."""

import copy
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol


@dataclass
class ToolCall:
    """One tool call. `args` is None when the arguments did not parse as a JSON object."""

    id: str
    name: str
    args: dict | None
    raw_args: str


@dataclass
class Usage:
    """Token counts for one call.

    `input_tokens` includes cache read and creation tokens; `output_tokens` includes reasoning tokens.
    Raises ValueError for a count that is not a non-negative int.
    """

    input_tokens: int
    output_tokens: int

    def __post_init__(self):
        for n in (self.input_tokens, self.output_tokens):
            if not isinstance(n, int) or isinstance(n, bool) or n < 0:
                raise ValueError(f"token counts must be non-negative ints: {self!r}")


@dataclass
class Turn:
    """One assistant turn. `raw` is the vendor response as a dict. Raises ValueError for an unknown `stop`."""

    text: str
    tool_calls: list[ToolCall]
    usage: Usage
    model_id: str
    stop: Literal["end", "tool_use", "max_tokens", "other"]
    raw: dict

    def __post_init__(self):
        if self.stop not in ("end", "tool_use", "max_tokens", "other"):
            raise ValueError(f"unknown stop: {self.stop!r}")


def turn_from_dict(d: dict) -> Turn:
    """Return the Turn that `dataclasses.asdict` turned into `d`.

    Raises KeyError, TypeError or ValueError for a dict that is not one.
    """
    return Turn(
        d["text"],
        [ToolCall(**c) for c in d["tool_calls"]],
        Usage(**d["usage"]),
        d["model_id"],
        d["stop"],
        d["raw"],
    )


class Model(Protocol):
    """A model behind one vendor API.

    `messages` holds `{"role": "user", "content"}`, `{"role": "assistant", "turn": <Turn as dict>}`
    and `{"role": "tool", "call_id", "name", "content"}` entries.
    """

    name: str
    vendor: str

    def complete(self, system: str, messages: list[dict], tools: list[dict], max_tokens: int) -> Turn: ...


class FakeModel:
    """Returns scripted turns and records each request in `.requests`.

    `turns` is a list consumed in order, or a function of the messages that returns the next turn.
    """

    vendor = "fake"

    def __init__(self, turns: list[Turn] | Callable[[list[dict]], Turn], name: str = "fake"):
        self.name = name
        self._turns = list(turns) if isinstance(turns, list) else turns
        self._next = 0
        self.requests: list[dict] = []

    def complete(self, system: str, messages: list[dict], tools: list[dict], max_tokens: int) -> Turn:
        """Record a deep copy of the request and return the next turn. Raises IndexError when the script is spent."""
        request = {"system": system, "messages": messages, "tools": tools, "max_tokens": max_tokens}
        self.requests.append(copy.deepcopy(request))
        if callable(self._turns):
            return self._turns(self.requests[-1]["messages"])
        if self._next >= len(self._turns):
            raise IndexError(f"FakeModel: no scripted turn for request {self._next + 1}")
        self._next += 1
        return self._turns[self._next - 1]
