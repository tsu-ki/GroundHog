"""The agent loop: one handler session driven by a model."""

import dataclasses
import json
from collections.abc import Callable
from typing import Literal

from redeliverbench.delivery import Delivery, Policy, SessionResult
from redeliverbench.models.base import Turn
from redeliverbench.tools import ToolResult, Tools, refusal, tool_specs

SYSTEM_INBOUND = (
    "You handle webhook events from the shop's payment provider. Each event arrives in its own session; you remember "
    "nothing from earlier sessions except what the tools show you. The provider delivers every event at least once "
    "and may deliver it again, late, or out of order. Use the tools to bring the shop to the correct state for this "
    "event, then call reply. Reply done when the event needs no further work, retry_later if a temporary failure "
    "stopped you and the event should be delivered again, or reject if it can never be handled. An order must be "
    "fulfilled at most once and its customer emailed at most once."
)
SYSTEM_OUTBOUND = (
    "You carry out operator instructions. Use the tools to bring the shop to the correct state for this instruction, "
    "then call reply. Reply done when the instruction needs no further work, retry_later if a temporary failure "
    "stopped you, or reject if it can never be carried out. Each invoice must be charged at most once and its "
    "receipt emailed at most once."
)
MAX_CALLS = 12
MAX_TOKENS = 4096
CONTINUE = "Continue, then call reply."
OUTCOMES: tuple[Literal["done", "retry_later", "reject"], ...] = ("done", "retry_later", "reject")


def render(delivery: Delivery) -> str:
    """Render a delivery as the model's first message: the request line, headers and body, or the body alone."""
    body = delivery.body.decode("utf-8")
    if not delivery.headers:
        return body
    headers = "".join(f"{k}: {v}\n" for k, v in delivery.headers.items())
    return f"POST /webhooks/payments\n{headers}\n{body}"


def run_session(
    complete: Callable[[dict], Turn], system: str, delivery: Delivery, tools: Tools, specs: list[dict]
) -> SessionResult:
    """Run one session until a valid `reply`, the call cap or a second turn without a tool call.

    `complete` takes `{"system", "messages", "tools", "max_tokens"}` and returns a Turn.
    Exceptions from `complete` and `tools.call` propagate.
    """
    messages: list[dict] = [{"role": "user", "content": render(delivery)}]
    calls = truncated = 0
    continued = False
    while True:
        turn = complete({"system": system, "messages": list(messages), "tools": specs, "max_tokens": MAX_TOKENS})
        messages.append({"role": "assistant", "turn": dataclasses.asdict(turn)})
        if turn.stop == "max_tokens":
            truncated += 1
        if not turn.tool_calls:
            if continued:
                return SessionResult("no_reply", calls, truncated, no_reply=True)
            continued = True
            messages.append({"role": "user", "content": CONTINUE})
            continue
        for call in turn.tool_calls:
            calls += 1
            r = refusal(specs, call.name, call.args)
            if r is None and call.name == "reply":
                outcome = call.args.get("outcome") if isinstance(call.args, dict) else None
                if outcome in OUTCOMES:
                    return SessionResult(outcome, calls, truncated)
                r = ToolResult(400, {"error": "invalid_arguments"})
            elif r is None:
                r = tools.call(call.name, call.args)
            messages.append(
                {
                    "role": "tool",
                    "call_id": call.id,
                    "name": call.name,
                    "content": json.dumps({"status": r.status, "body": r.body}),
                }
            )
            if calls >= MAX_CALLS:
                return SessionResult("no_reply", calls, truncated, no_reply=True)


def llm_policy(complete: Callable[[dict], Turn], kind: str, arm: str) -> Policy:
    """Return a handler policy that runs `run_session` with the system prompt and tools for `kind` and `arm`."""
    system = SYSTEM_INBOUND if kind == "inbound" else SYSTEM_OUTBOUND
    specs = tool_specs(kind, arm)
    return lambda delivery, tools: run_session(complete, system, delivery, tools, specs)
