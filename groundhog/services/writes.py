"""Committed writes that a held fault can land later."""

from collections.abc import Callable

import psycopg
from psycopg.rows import dict_row


def create_charge(conn: psycopg.Connection, args: dict, now_s: int, request_id: str) -> dict:
    """Insert a charge and its ledger effect on the caller's transaction; return the charge row.

    `args` takes `customer_id`, `invoice_id`, `amount_cents` and optionally `idempotency_key`.
    The charge id is `ch_<invoice_id>_<n>`, where n counts the invoice's charges.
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


WRITES: dict[str, Callable[[psycopg.Connection, dict, int, str], dict]] = {
    "create_charge": create_charge,
}
