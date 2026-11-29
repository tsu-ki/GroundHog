"""Committed writes that a held fault can land later."""

from collections.abc import Callable

import psycopg
from psycopg.rows import dict_row


def create_charge(conn: psycopg.Connection, args: dict, now_s: int, request_id: str) -> dict:
    """Insert a charge and its ledger effect on the caller's transaction; return the charge row.

    `args` takes `customer_id`, `invoice_id`, `amount_cents` and optionally `idempotency_key`.
    The charge id is `ch_<invoice_id>_<n>`, where n is the charge's position among the invoice's charges, from 1.
    """
    invoice_id = args["invoice_id"]
    n = conn.execute("select count(*) from charges where invoice_id = %s", [invoice_id]).fetchone()[0] + 1  # pyright: ignore[reportOptionalSubscript]
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "insert into charges (charge_id, customer_id, invoice_id, amount_cents, idempotency_key, created_at)"
            " values (%s, %s, %s, %s, %s, %s) returning *",
            [
                f"ch_{invoice_id}_{n}",
                args["customer_id"],
                invoice_id,
                args["amount_cents"],
                args.get("idempotency_key"),
                now_s,
            ],
        )
        charge = cur.fetchone()
    conn.execute(
        "insert into effects (kind, order_id, customer_id, amount_cents, committed_at_virtual, request_id)"
        " values ('charge', %s, %s, %s, %s, %s)",
        [invoice_id, args["customer_id"], args["amount_cents"], now_s, request_id],
    )
    return charge  # pyright: ignore[reportReturnType]


def send_email(conn: psycopg.Connection, args: dict, now_s: int, request_id: str) -> dict:
    """Insert an email and its ledger effect on the caller's transaction; return `{"email_id": n}`.

    `args` takes `order_id`, `template`, `to_addr` and `customer_id`.
    """
    email_id = conn.execute(
        "insert into emails (to_addr, template, order_id, sent_at) values (%s, %s, %s, %s) returning email_id",
        [args["to_addr"], args["template"], args["order_id"], now_s],
    ).fetchone()[0]  # pyright: ignore[reportOptionalSubscript]
    conn.execute(
        "insert into effects (kind, order_id, customer_id, amount_cents, committed_at_virtual, request_id)"
        " values ('email', %s, %s, null, %s, %s)",
        [args["order_id"], args["customer_id"], now_s, request_id],
    )
    if args["template"] == "order_confirmation":
        conn.execute("update orders set confirmation_sent_at = %s where order_id = %s", [now_s, args["order_id"]])
    return {"email_id": email_id}


def fulfil_order(conn: psycopg.Connection, args: dict, now_s: int, request_id: str) -> dict:
    """Insert a shipment, mark the order fulfilled and insert a fulfilment effect; return the response body.

    `args` takes `order_id`, which must exist. Every call ships again, whatever the order's status.
    """
    order_id = args["order_id"]
    customer_id = conn.execute("select customer_id from orders where order_id = %s", [order_id]).fetchone()[0]  # pyright: ignore[reportOptionalSubscript]
    shipment_id = conn.execute(
        "insert into shipments (order_id, created_at) values (%s, %s) returning shipment_id", [order_id, now_s]
    ).fetchone()[0]  # pyright: ignore[reportOptionalSubscript]
    conn.execute("update orders set status = 'fulfilled' where order_id = %s", [order_id])
    conn.execute(
        "insert into effects (kind, order_id, customer_id, amount_cents, committed_at_virtual, request_id)"
        " values ('fulfilment', %s, %s, null, %s, %s)",
        [order_id, customer_id, now_s, request_id],
    )
    return {"order_id": order_id, "status": "fulfilled", "shipment_id": shipment_id}


def cancel_order(conn: psycopg.Connection, args: dict, now_s: int, request_id: str) -> dict:
    """Mark the order cancelled and insert a cancellation effect; return the response body.

    `args` takes `order_id`, which must exist. The reason is not stored.
    """
    order_id = args["order_id"]
    customer_id = conn.execute("select customer_id from orders where order_id = %s", [order_id]).fetchone()[0]  # pyright: ignore[reportOptionalSubscript]
    conn.execute("update orders set status = 'cancelled' where order_id = %s", [order_id])
    conn.execute(
        "insert into effects (kind, order_id, customer_id, amount_cents, committed_at_virtual, request_id)"
        " values ('cancellation', %s, %s, null, %s, %s)",
        [order_id, customer_id, now_s, request_id],
    )
    return {"order_id": order_id, "status": "cancelled"}


def mark_event(conn: psycopg.Connection, args: dict, now_s: int, request_id: str) -> dict:
    """Record `args["event_id"]` as processed; safe to repeat. Writes no effect."""
    conn.execute("insert into processed_events (event_id) values (%s) on conflict do nothing", [args["event_id"]])
    return {"processed": True}


WRITES: dict[str, Callable[[psycopg.Connection, dict, int, str], dict]] = {
    "create_charge": create_charge,
    "send_email": send_email,
    "fulfil_order": fulfil_order,
    "cancel_order": cancel_order,
    "mark_event": mark_event,
}
