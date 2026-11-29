"""Handlers: callables that take a delivery and answer with an HTTP status or None for no answer."""

from collections.abc import Callable

from groundhog.delivery import Delivery, Policy, SessionResult, status_for_reply
from groundhog.tools import Tools

Handler = Callable[[Delivery], int | None]


def policy_handler(policy: Policy, tools: Tools, sessions: list[SessionResult]) -> Handler:
    """Wrap a policy as a handler. Each session result is appended to `sessions`; the reply becomes a status."""

    def handle(delivery: Delivery) -> int:
        result = policy(delivery, tools)
        sessions.append(result)
        return status_for_reply(result.reply)

    return handle
