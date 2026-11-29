"""Mock services app: runner select, payments charges and notification emails."""

import hashlib
import hmac
import json
import os
from collections.abc import Callable
from typing import Annotated, LiteralString

import psycopg
from fastapi import FastAPI, Header
from fastapi.responses import JSONResponse, Response
from psycopg.rows import dict_row
from pydantic import BaseModel

from groundhog import db
from groundhog.services import clock, faults
from groundhog.services.writes import WRITES

app = FastAPI()

# ponytail: one active episode per process; per-episode URLs if episodes ever run in parallel.
active_db: str | None = None

GATEWAY_504 = {"error": "gateway_timeout", "message": "upstream did not respond"}
TEMPLATES = frozenset({"order_confirmation", "order_cancelled", "receipt"})


class Select(BaseModel):
    db: str


class ChargeIn(BaseModel):
    customer_id: str
    invoice_id: str
    amount_cents: int
    idempotency_key: str | None = None


class EmailIn(BaseModel):
    order_id: str
    template: str


def _json(status: int, body) -> JSONResponse:
    return JSONResponse(body, status_code=status)


def _gateway_timeout() -> JSONResponse:
    return _json(504, GATEWAY_504)


def _request(tool: str, handler: Callable[[psycopg.Connection, dict | None, int, str], Response]) -> Response:
    """Run `handler` in one transaction after the tick and the fault lookup for `tool`.

    The request id is `<db name>-<n>`, n being the episode's service request count.
    """
    if active_db is None:
        return _json(503, {"error": "no_episode"})
    with db.connect(active_db) as conn, conn.transaction():
        now_s = clock.tick(conn)
        fault = faults.take(conn, tool)
        n = conn.execute("select sum(n) from tool_calls").fetchone()[0]  # pyright: ignore[reportOptionalSubscript]
        return handler(conn, fault, now_s, f"{active_db}-{n}")


def _early_fault(fault: dict | None) -> Response | None:
    """Return the response for a fault that writes nothing, else None."""
    mode = fault["mode"] if fault else None
    if mode == "http_503":
        return _json(503, {"error": "service_unavailable"})
    if mode == "http_422_permanent":
        return _json(422, {"error": fault["reason"]})  # pyright: ignore[reportOptionalSubscript]
    if mode == "timeout_before_commit":
        return _gateway_timeout()
    return None


def _one(conn: psycopg.Connection, query: LiteralString, params: list) -> dict | None:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(query, params)
        return cur.fetchone()


def _params_hash(body: ChargeIn) -> str:
    canon = json.dumps(
        {"customer_id": body.customer_id, "invoice_id": body.invoice_id, "amount_cents": body.amount_cents},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canon.encode()).hexdigest()


def _write(
    conn: psycopg.Connection, fault: dict | None, tool: str, args: dict, now_s: int, request_id: str
) -> tuple[Response, dict | int | None]:
    """Apply the fault mode or the write. Return the response and the committed row, the pending id, or None when nothing was written."""
    early = _early_fault(fault)
    if early is not None:
        return early, None
    mode = fault["mode"] if fault else None
    if mode == "late_commit":
        pending_id = clock.hold(conn, fault["delay_s"], tool, {**args, "request_id": request_id})  # pyright: ignore[reportOptionalSubscript]
        return _gateway_timeout(), pending_id
    result = WRITES[tool](conn, args, now_s, request_id)
    if mode == "timeout_after_commit":
        return _gateway_timeout(), result
    return _json(200, result), result


@app.post("/_runner/select")
def select(body: Select, x_runner_token: Annotated[str | None, Header()] = None) -> Response:
    global active_db
    expected = os.environ.get("GROUNDHOG_RUNNER_TOKEN", "")
    if not expected or not hmac.compare_digest((x_runner_token or "").encode(), expected.encode()):
        return _json(403, {"error": "forbidden"})
    active_db = body.db
    return Response(status_code=204)


@app.post("/charges")
def post_charge(body: ChargeIn) -> Response:
    args = body.model_dump()

    def handle(conn, fault, now_s, request_id):
        key = body.idempotency_key
        phash = _params_hash(body)
        if key is not None:
            known = _one(conn, "select * from idempotency_keys where key = %s", [key])
            if known is not None:
                if known["params_hash"] != phash:
                    return _json(409, {"error": "idempotency_key_reuse"})
                if known["charge_id"] is None:
                    clock.land(conn, known["pending_id"])
                row = _one(conn, "select * from charges where idempotency_key = %s order by charge_id", [key])
                if row is None:
                    raise RuntimeError(f"idempotency key {key!r} is known but has no charge")
                conn.execute("update idempotency_keys set charge_id = %s where key = %s", [row["charge_id"], key])
                return _json(200, row)
        response, outcome = _write(conn, fault, "create_charge", args, now_s, request_id)
        if key is not None and outcome is not None:
            charge_id, pending_id = (outcome["charge_id"], None) if isinstance(outcome, dict) else (None, outcome)
            conn.execute(
                "insert into idempotency_keys (key, params_hash, charge_id, pending_id) values (%s, %s, %s, %s)",
                [key, phash, charge_id, pending_id],
            )
        return response

    return _request("create_charge", handle)


@app.get("/charges")
def list_charges(customer_id: str) -> Response:
    def handle(conn, fault, now_s, request_id):
        if fault is not None:
            # A read has nothing to commit, so a fault with no early response answers 504.
            return _early_fault(fault) or _gateway_timeout()
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("select * from charges where customer_id = %s order by charge_id", [customer_id])
            return _json(200, cur.fetchall())

    return _request("list_charges", handle)


@app.post("/emails")
def post_email(body: EmailIn) -> Response:
    def handle(conn, fault, now_s, request_id):
        if body.template not in TEMPLATES:
            return _json(422, {"error": "unknown_template"})
        row = _one(conn, "select customer_id from orders where order_id = %s", [body.order_id]) or _one(
            conn, "select customer_id from invoices where invoice_id = %s", [body.order_id]
        )
        if row is None:
            return _json(404, {"error": "not_found"})
        customer = _one(conn, "select email from customers where customer_id = %s", [row["customer_id"]])
        args = {
            **body.model_dump(),
            "to_addr": customer["email"] if customer else None,
            "customer_id": row["customer_id"],
        }
        return _write(conn, fault, "send_email", args, now_s, request_id)[0]

    return _request("send_email", handle)
