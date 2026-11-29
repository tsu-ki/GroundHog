"""Postgres access: one database per episode, cloned from a schema template."""

import os
from typing import LiteralString, cast
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

TEMPLATE = "groundhog_template"
SCHEMA = Path(__file__).with_name("schema.sql")
LEDGER_TABLES = (
    "state", "customers", "orders", "shipments", "emails", "payments", "invoices",
    "charges", "idempotency_keys", "pending_writes", "faults", "tool_calls",
    "processed_events", "deliveries", "effects",
)  # fmt: skip


def admin_url(dbname: str = "postgres") -> str:
    """Return the connection URL for `dbname` on the server named by GROUNDHOG_DB_URL."""
    base = os.environ.get("GROUNDHOG_DB_URL", "postgresql://groundhog:groundhog@localhost:55432")
    return f"{base.rstrip('/')}/{dbname}"


def connect(name: str) -> psycopg.Connection:
    """Open an autocommit connection to database `name`."""
    return psycopg.connect(admin_url(name), autocommit=True)


def _drop(admin: psycopg.Connection, name: str) -> None:
    admin.execute(sql.SQL("drop database if exists {} with (force)").format(sql.Identifier(name)))


def rebuild_template() -> None:
    """Drop and recreate the template database from schema.sql."""
    with connect("postgres") as admin:
        _drop(admin, TEMPLATE)
        admin.execute(sql.SQL("create database {}").format(sql.Identifier(TEMPLATE)))
    with connect(TEMPLATE) as c:
        c.execute(cast(LiteralString, SCHEMA.read_text()))


def create_episode_db(episode_id: str) -> str:
    """Create `ep_<episode_id>` as a copy of the template and return its name."""
    name = f"ep_{episode_id}"
    with connect("postgres") as admin:
        _drop(admin, name)
        admin.execute(
            sql.SQL("create database {} template {}").format(
                sql.Identifier(name), sql.Identifier(TEMPLATE)
            )
        )
    return name


def drop_episode_db(name: str) -> None:
    """Drop episode database `name`, closing any sessions still attached to it.

    Raises ValueError for a name without the `ep_` prefix.
    """
    if not name.startswith("ep_"):
        raise ValueError(f"not an episode database (no ep_ prefix): {name!r}")
    with connect("postgres") as admin:
        _drop(admin, name)


def dump_ledger(conn: psycopg.Connection) -> dict[str, list[dict]]:
    """Return every ledger table as a list of row dicts, ordered by primary key."""
    out: dict[str, list[dict]] = {}
    with conn.cursor(row_factory=dict_row) as cur:
        for table in LEDGER_TABLES:
            cur.execute(sql.SQL("select * from {} order by 1").format(sql.Identifier(table)))
            out[table] = cur.fetchall()
    return out
