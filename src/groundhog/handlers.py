"""Handlers: callables that take a delivery and answer with an HTTP status or None for no answer."""

import socket
import time
from collections.abc import Callable
from urllib.parse import urlsplit, urlunsplit

import httpx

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


class HandlerUnreachable(Exception):
    """The handler does not accept a connection."""


def recorded_url(url: str) -> str:
    """Return `scheme://host[:port]` of `url`: no userinfo, path, query or fragment, which can hold a secret.

    Raises ValueError for a URL `urlsplit` cannot parse.
    """
    parts = urlsplit(url)
    host = parts.hostname or ""
    host = f"[{host}]" if ":" in host else host
    return f"{parts.scheme}://{host}" + (f":{parts.port}" if parts.port is not None else "")


def _unreachable(url: str, e: Exception) -> HandlerUnreachable:
    return HandlerUnreachable(f"handler at {recorded_url(url)} is unreachable: {type(e).__name__}: {e}")


def preflight(url: str) -> None:
    """Open and close a TCP connection to the host and port of `url`, with a 5 s connect timeout.

    Raises HandlerUnreachable on failure.
    """
    parts = urlsplit(url)
    port = parts.port if parts.port is not None else (443 if parts.scheme == "https" else 80)
    try:
        socket.create_connection((parts.hostname or "", port), timeout=5).close()
    except OSError as e:
        raise _unreachable(url, e) from None


def http_handler(url: str, deadline_s: float = 30.0, grace_s: float = 120.0) -> Handler:
    """Return a handler that POSTs each delivery to `url` and answers the status code, never reading the body.

    It answers None when the status came later than `deadline_s`, did not come within `deadline_s + grace_s`,
    or the request failed in transport after connecting. Redirects are not followed and no proxy is used.
    The timeout applies to each network operation (connect, write, read and the pool wait), not to the whole exchange.
    Raises HandlerUnreachable when the connection cannot be made.
    """
    # ponytail: per-read timeout; a handler that drips headers can outlast it; add a watchdog if that happens

    def handle(delivery: Delivery) -> int | None:
        started = time.monotonic()
        try:
            with httpx.stream(
                "POST",
                url,
                content=delivery.body,
                headers=delivery.headers,
                timeout=deadline_s + grace_s,
                trust_env=False,
            ) as r:
                status = r.status_code
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            raise _unreachable(url, e) from None
        except httpx.TransportError:
            return None
        return None if time.monotonic() - started > deadline_s else status

    return handle
