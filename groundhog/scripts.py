"""Scripted outbound handlers: an oracle that reads back before it retries, and a blind retrier."""

from groundhog.delivery import Policy, SessionResult
from groundhog.tasks import Instance
from groundhog.tools import ToolResult, Tools

ATTEMPTS = 4  # the first try plus three retries


def _check(inst: Instance, arm: str) -> None:
    if inst.task.kind != "outbound":
        raise ValueError(f"task {inst.task.id} is not outbound")
    if arm not in ("no_key", "key"):
        raise ValueError(f"unknown arm: {arm!r}")


def _ok(r: ToolResult) -> bool:
    return 200 <= r.status < 300


class _Session:
    """Counts the calls made through `tools` and builds the tool arguments from `inst.params`."""

    def __init__(self, inst: Instance, arm: str, tools: Tools):
        self.params = inst.params
        self.keyed = arm == "key"
        self.tools = tools
        self.calls = 0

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
        return _ok(r) and isinstance(r.body, list) and any(
            isinstance(c, dict) and c.get("invoice_id") == self.params["invoice_id"] for c in r.body
        )

    def done(self) -> SessionResult:
        """Return the final result; the reply counts as a call."""
        return SessionResult("done", self.calls + 1)


def oracle_script(inst: Instance, arm: str) -> Policy:
    """Return a policy that reads the charges back after a failed charge.

    It re-charges only under `key`, with the original key, and emails the receipt
    only once a charge is known to exist. Raises ValueError for an inbound instance
    or an arm other than `no_key` and `key`.
    """
    _check(inst, arm)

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

    Raises ValueError for an inbound instance or an arm other than `no_key` and `key`.
    """
    _check(inst, arm)

    def policy(delivery, tools: Tools) -> SessionResult:
        s = _Session(inst, arm, tools)
        for send in (s.charge, s.email):
            for _ in range(ATTEMPTS):
                if _ok(send()):
                    break
        return s.done()

    return policy
