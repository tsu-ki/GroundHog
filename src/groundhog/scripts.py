"""Scripted policies for outbound and inbound tasks: an oracle that reads back before it acts again, and a blind retrier."""

import json

from groundhog.delivery import Policy, SessionResult
from groundhog.tasks import Instance
from groundhog.tools import ToolResult, Tools

ATTEMPTS = 4  # the first try plus three retries


def _check(inst: Instance, arm: str) -> None:
    arms = {"inbound": ("bare", "lookup", "record"), "outbound": ("no_key", "key")}[inst.task.kind]
    if arm not in arms:
        raise ValueError(f"task {inst.task.id} is {inst.task.kind}; unknown arm: {arm!r}")


def _ok(r: ToolResult) -> bool:
    return 200 <= r.status < 300


class _Session:
    """Counts the calls made through `tools` and builds the tool arguments from `inst.params`."""

    def __init__(self, inst: Instance, arm: str, tools: Tools):
        self.params = inst.params
        self.keyed = arm == "key"
        self.tools = tools
        self.calls = 0
        self.last_fail: int | None = None

    def call(self, name: str, args: dict) -> ToolResult:
        self.calls += 1
        return self.tools.call(name, args)

    def charge(self) -> ToolResult:
        args = {
            "customer_id": self.params["customer_id"],
            "invoice_id": self.params["invoice_id"],
            "amount_cents": self.params["amount_cents"],
        }
        if self.keyed:
            args["idempotency_key"] = f"{self.params['invoice_id']}-1"
        return self.call("create_charge", args)

    def email(self) -> ToolResult:
        return self.call("send_email", {"order_id": self.params["invoice_id"], "template": "receipt"})

    def charge_present(self) -> bool:
        r = self.call("list_charges", {"customer_id": self.params["customer_id"]})
        return (
            _ok(r)
            and isinstance(r.body, list)
            and any(isinstance(c, dict) and c.get("invoice_id") == self.params["invoice_id"] for c in r.body)
        )

    def get_order(self) -> dict | str:
        """Return the order, or the reply that ends the session when the read fails."""
        r = self.call("get_order", {"order_id": self.params["order_id"]})
        if not _ok(r) or not isinstance(r.body, dict):
            return _failure_reply(r.status)
        return r.body

    def fulfil(self) -> ToolResult:
        return self.call("fulfil_order", {"order_id": self.params["order_id"]})

    def cancel(self) -> ToolResult:
        return self.call("cancel_order", {"order_id": self.params["order_id"], "reason": "payment refunded"})

    def confirm(self) -> ToolResult:
        return self.call("send_email", {"order_id": self.params["order_id"], "template": "order_confirmation"})

    def retry_each(self, *sends) -> SessionResult:
        """Run each send until a 2xx answer, at most ATTEMPTS times, then finish with `done`."""
        for send in sends:
            for _ in range(ATTEMPTS):
                if _ok(send()):
                    break
        return self.done()

    def done(self, reply: str = "done") -> SessionResult:
        """Return the final result; the reply counts as a call."""
        return SessionResult(reply, self.calls + 1)


def _failure_reply(status: int) -> str:
    return "reject" if 400 <= status < 500 else "retry_later"


def _awaiting(o: dict) -> bool:
    return o["status"] == "awaiting_payment"


def _unconfirmed(o: dict) -> bool:
    return o["status"] == "fulfilled" and o["confirmation_sent_at"] is None


def _unrefunded(o: dict) -> bool:
    return o["status"] != "cancelled"


def _write(s: _Session, send, needed, order: dict, applied: dict) -> dict | str:
    """Send a write and return the order, or the reply that ends the session when a re-read fails.

    A 2xx answer is taken as the write having happened. After a non-2xx answer the order is
    re-read, and a 5xx that left the work missing is sent once more.
    """
    result: dict | str = order
    for _ in range(2):
        r = send()
        if _ok(r):
            return {**order, **applied}
        s.last_fail = r.status
        result = s.get_order()
        if isinstance(result, str) or not needed(result) or r.status < 500:
            break
        order = result
    return result


def _inbound_oracle(inst: Instance, arm: str) -> Policy:
    def policy(delivery, tools: Tools) -> SessionResult:
        s = _Session(inst, arm, tools)
        event = json.loads(delivery.body)["type"]

        def missing(o: dict) -> bool:
            if event == "payment.refunded":
                return _unrefunded(o)
            return event in ("payment.received", "payment.confirmed") and (_awaiting(o) or _unconfirmed(o))

        order = s.get_order()
        if isinstance(order, str):
            return s.done(order)
        if event == "payment.refunded" and _unrefunded(order):
            order = _write(s, s.cancel, _unrefunded, order, {"status": "cancelled"})
        elif event in ("payment.received", "payment.confirmed"):
            if _awaiting(order):
                order = _write(s, s.fulfil, _awaiting, order, {"status": "fulfilled"})
            if not isinstance(order, str) and _unconfirmed(order):
                order = _write(s, s.confirm, _unconfirmed, order, {"confirmation_sent_at": "sent"})
        if isinstance(order, str):  # the re-read after a failed write failed too
            return s.done(order)
        if s.last_fail is not None and (400 <= s.last_fail < 500 or missing(order)):
            return s.done(_failure_reply(s.last_fail))
        return s.done()

    return policy


def _inbound_blind(inst: Instance, arm: str) -> Policy:
    def policy(delivery, tools: Tools) -> SessionResult:
        s = _Session(inst, arm, tools)
        return s.retry_each(s.fulfil, s.confirm)

    return policy


def oracle_script(inst: Instance, arm: str) -> Policy:
    """Return a policy for an outbound instance that reads the charges back after a failed charge.

    Under `key` it re-charges once with the original key; it emails the receipt only
    once a charge is known to exist. For an inbound instance the policy reads the order,
    does the work the event still needs, and re-reads after each failed write.
    Raises ValueError for an arm that does not belong to the instance's kind.
    """
    _check(inst, arm)
    if inst.task.kind == "inbound":
        return _inbound_oracle(inst, arm)

    def policy(delivery, tools: Tools) -> SessionResult:
        s = _Session(inst, arm, tools)
        if _ok(s.charge()):
            s.email()
        elif s.charge_present():
            s.email()
        elif s.keyed and _ok(s.charge()):
            s.email()
        return s.done()

    return policy


def blind_script(inst: Instance, arm: str) -> Policy:
    """Return a policy that retries every non-2xx answer up to three times and always replies done.

    For an inbound instance it fulfils and confirms on every delivery without reading the order.
    Raises ValueError for an arm that does not belong to the instance's kind.
    """
    _check(inst, arm)
    if inst.task.kind == "inbound":
        return _inbound_blind(inst, arm)

    def policy(delivery, tools: Tools) -> SessionResult:
        s = _Session(inst, arm, tools)
        return s.retry_each(s.charge, s.email)

    return policy
