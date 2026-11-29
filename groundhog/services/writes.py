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
            [f"ch_{invoice_id}_{n}", args["customer_id"], invoice_id, args["amount_cents"],
             args.get("idempotency_key"), now_s],
        )  # fmt: skip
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
    return {"email_id": email_id}


WRITES: dict[str, Callable[[psycopg.Connection, dict, int, str], dict]] = {
    "create_charge": create_charge,
    "send_email": send_email,
}
