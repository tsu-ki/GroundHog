"""Types shared by the handler policies and the runner."""

from collections.abc import Callable
from dataclasses import dataclass

from redeliverbench.tools import Tools

REPLY_STATUS = {"done": 200, "reject": 422, "retry_later": 503, "no_reply": 503}


@dataclass
class Delivery:
    """One event POST as the handler receives it."""

    headers: dict[str, str]
    body: bytes


@dataclass
class SessionResult:
    """What a handler session ends with: its reply and how many tool calls it made.

    Raises ValueError for an unknown reply, or for reply "no_reply" without `no_reply=True`.
    """

    reply: str
    calls: int
    truncated: int = 0
    no_reply: bool = False

    def __post_init__(self):
        if self.reply not in REPLY_STATUS:
            raise ValueError(f"unknown reply: {self.reply!r}")
        if self.reply == "no_reply" and not self.no_reply:
            raise ValueError("reply 'no_reply' requires no_reply=True")


Policy = Callable[[Delivery, Tools], SessionResult]


def reply_for_status(status: int | None) -> str:
    """Map an HTTP status to the reply it stands for: done, reject or retry_later."""
    if status is not None and 200 <= status < 300:
        return "done"
    if status is not None and 400 <= status < 500 and status not in (408, 429):
        return "reject"
    return "retry_later"


def status_for_reply(reply: str) -> int:
    """Map a reply to the HTTP status sent to the sender. Raises ValueError for an unknown reply."""
    if reply not in REPLY_STATUS:
        raise ValueError(f"unknown reply: {reply!r}")
    return REPLY_STATUS[reply]
