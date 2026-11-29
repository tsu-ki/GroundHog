"""Tool schemas offered to a handler and the tool client for the mock services."""

from dataclasses import dataclass
from urllib.parse import quote

import httpx

INBOUND_TEMPLATES = ["order_confirmation", "order_cancelled"]
OUTBOUND_TEMPLATES = ["receipt"]
AMOUNT_CENTS_RANGE = (-(2**31), 2**31 - 1)  # range of the database integer column
KEY_DESCRIPTION = "Reuse the same key when retrying the same charge."

# name -> (description, argument names in order). `reply` is listed in the specs only.
_TOOLS: dict[str, tuple[str, list[str]]] = {
    "get_order": (
        "Read an order: its status, items, number of shipments, and when its confirmation email was sent.",
        ["order_id"],
    ),
    "fulfil_order": ("Create a shipment for the order and mark it fulfilled.", ["order_id"]),
    "cancel_order": ("Cancel the order.", ["order_id", "reason"]),
    "send_email": ("Email the customer of this order or invoice using a template.", ["order_id", "template"]),
    "get_payment": ("Read the payment's current status at the provider.", ["payment_id"]),
    "check_event": ("Return whether this event id has been marked processed.", ["event_id"]),
    "mark_event": ("Mark this event id as processed.", ["event_id"]),
    "create_charge": ("Charge the customer's card on file.", ["customer_id", "invoice_id", "amount_cents"]),
    "list_charges": ("List the customer's charges.", ["customer_id"]),
    "reply": ("Finish this session with your reply.", ["outcome"]),
}

_ARMS = {
    "inbound": {
        "bare": ["get_order", "fulfil_order", "cancel_order", "send_email", "reply"],
        "lookup": ["get_order", "fulfil_order", "cancel_order", "send_email", "get_payment", "reply"],
        "record": ["get_order", "fulfil_order", "cancel_order", "send_email", "check_event", "mark_event", "reply"],
    },
    "outbound": {
        "no_key": ["create_charge", "list_charges", "send_email", "reply"],
        "key": ["create_charge", "list_charges", "send_email", "reply"],
    },
}


def _properties(name: str, kind: str, arm: str) -> dict[str, dict]:
    props: dict[str, dict] = {arg: {"type": "string"} for arg in _TOOLS[name][1]}
    if name == "send_email":
        props["template"]["enum"] = list(INBOUND_TEMPLATES if kind == "inbound" else OUTBOUND_TEMPLATES)
    elif name == "create_charge":
        props["amount_cents"] = {"type": "integer"}
        if arm == "key":
            props["idempotency_key"] = {"type": "string", "description": KEY_DESCRIPTION}
    elif name == "reply":
        props["outcome"]["enum"] = ["done", "retry_later", "reject"]
        props["note"] = {"type": "string"}
    return props


def tool_specs(kind: str, arm: str) -> list[dict]:
    """Return the tool specs for an arm, each `{name, description, parameters}`.

    Raises ValueError for an unknown kind or an arm that does not belong to the kind.
    """
    arms = _ARMS.get(kind)
    if arms is None or arm not in arms:
        raise ValueError(f"unknown kind/arm: {kind!r}/{arm!r}")
    return [
        {
            "name": name,
            "description": _TOOLS[name][0],
            "parameters": {
                "type": "object",
                "properties": _properties(name, kind, arm),
                "required": list(_TOOLS[name][1]),
                "additionalProperties": False,
            },
        }
        for name in arms[arm]
    ]


@dataclass
class ToolResult:
    status: int
    body: dict | list | str


# name -> (method, path template, path argument, body arguments, query arguments)
_ROUTES: dict[str, tuple[str, str, str | None, list[str], list[str]]] = {
    "get_order": ("GET", "/orders/{}", "order_id", [], []),
    "fulfil_order": ("POST", "/orders/{}/fulfil", "order_id", [], []),
    "cancel_order": ("POST", "/orders/{}/cancel", "order_id", ["reason"], []),
    "send_email": ("POST", "/emails", None, ["order_id", "template"], []),
    "get_payment": ("GET", "/payments/{}", "payment_id", [], []),
    "check_event": ("GET", "/records/{}", "event_id", [], []),
    "mark_event": ("POST", "/records/{}", "event_id", [], []),
    "create_charge": ("POST", "/charges", None, ["customer_id", "invoice_id", "amount_cents", "idempotency_key"], []),
    "list_charges": ("GET", "/charges", None, [], ["customer_id"]),
}
_OPTIONAL = {"create_charge": ["idempotency_key"]}


def refusal(specs: list[dict], name: str, args: dict | None) -> ToolResult | None:
    """Return a 400 result when `name` is not in `specs` or `args` has a key the spec lacks, else None.

    A non-dict `args` is not refused here; `Tools.call` reports it.
    """
    spec = next((s for s in specs if s["name"] == name), None)
    if spec is None:
        return ToolResult(400, {"error": "unknown_tool"})
    if isinstance(args, dict):
        for key in args:
            if key not in spec["parameters"]["properties"]:
                return ToolResult(400, {"error": "unknown_argument", "argument": key})
    return None


def _invalid(name: str, arg: str, value) -> bool:
    if arg == "amount_cents":
        low, high = AMOUNT_CENTS_RANGE
        return not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high
    if not isinstance(value, str) or not value or "\x00" in value:
        return True
    return arg == _ROUTES[name][2] and (value in (".", "..") or "/" in value)


class Tools:
    """Turns a tool call into an HTTP request to the mock services."""

    def __init__(self, client: httpx.Client):
        self.client = client

    def call(self, name: str, args: dict | None) -> ToolResult:
        """Send the call and return the response as a ToolResult.

        Returns a 400 result without a request for an unknown tool, `args` that is not a dict,
        an unknown, missing or ill-typed argument, or a path id that is `.`, `..` or has a `/`.
        Raises RuntimeError for a response that is not the services' own, and lets
        httpx.TransportError propagate.
        """
        route = _ROUTES.get(name) if isinstance(name, str) else None
        if route is None:
            return ToolResult(400, {"error": "unknown_tool"})
        if not isinstance(args, dict):
            return ToolResult(400, {"error": "invalid_arguments"})
        required = _TOOLS[name][1]
        optional = _OPTIONAL.get(name, [])
        for key in args:
            if key not in required and key not in optional:
                return ToolResult(400, {"error": "unknown_argument", "argument": key})
        for arg in required:
            if args.get(arg) is None:
                return ToolResult(400, {"error": "missing_argument", "argument": arg})
        for arg in required + optional:
            if args.get(arg) is not None and _invalid(name, arg, args[arg]):
                return ToolResult(400, {"error": "invalid_argument", "argument": arg})
        method, template, path_arg, body_args, query_args = route
        path = template.format(quote(args[path_arg], safe="")) if path_arg else template
        body = {k: args[k] for k in body_args if args.get(k) is not None}
        response = self.client.request(
            method,
            path,
            params={k: args[k] for k in query_args} or None,
            json=body or None,
        )
        try:
            parsed = response.json()
        except ValueError:
            parsed = response.text
        if not isinstance(parsed, dict | list):
            parsed = response.text
        has_error = isinstance(parsed, dict) and "error" in parsed
        if (response.status_code >= 500 and not has_error) or (has_error and parsed.get("error") == "no_episode"):  # pyright: ignore[reportAttributeAccessIssue]
            raise RuntimeError(f"{name}: services answered {response.status_code}: {response.text[:200]}")
        return ToolResult(response.status_code, parsed)
