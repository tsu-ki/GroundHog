"""Virtual clock and held (late) writes. Callers own the transaction."""

from datetime import datetime, timedelta, timezone

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from groundhog.services.writes import WRITES

TICK_S = 5
EPOCH = datetime(2026, 1, 1, tzinfo=timezone.utc)


def iso(seconds: int) -> str:
    """Return virtual `seconds` from the epoch as `YYYY-MM-DDTHH:MM:SSZ`."""
    return (EPOCH + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def now(conn: psycopg.Connection) -> int:
    """Return the current virtual time in seconds."""
    return conn.execute("select now_s from state").fetchone()[0]  # pyright: ignore[reportOptionalSubscript]


def tick(conn: psycopg.Connection) -> int:
    """Advance TICK_S seconds, land due writes, and return the new time."""
    advance_to(conn, now(conn) + TICK_S)
    return now(conn)


def advance_to(conn: psycopg.Connection, t: int) -> None:
    """Land every held write due by `t` in due order, then set the time to `t`. Never goes backwards."""
    while True:
        row = conn.execute(
            "select pending_id, due_s from pending_writes where not landed and due_s <= %s"
            " order by due_s, pending_id limit 1",
            [t],
        ).fetchone()
        if row is None:
            break
        conn.execute("update state set now_s = greatest(now_s, %s)", [row[1]])
        land(conn, row[0])
    conn.execute("update state set now_s = greatest(now_s, %s)", [t])


def hold(conn: psycopg.Connection, delay_s: int, tool: str, args: dict) -> int:
    """Queue a write to land `delay_s` after now; return its pending_id."""
    return conn.execute(
        "insert into pending_writes (due_s, tool, args) values (%s, %s, %s) returning pending_id",
        [now(conn) + delay_s, tool, Jsonb(args)],
    ).fetchone()[0]  # pyright: ignore[reportOptionalSubscript]


def land(conn: psycopg.Connection, pending_id: int) -> dict | None:
    """Commit a held write at the current time. Return its result, or None if it already landed.

    A `request_id` key in the stored args is used as the write's request id.
    """
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "update pending_writes set landed = true where pending_id = %s and not landed"
            " returning tool, args",
            [pending_id],
        )
        row = cur.fetchone()
    if row is None:
        return None
    args = dict(row["args"])
    request_id = args.pop("request_id", f"pending-{pending_id}")
    return WRITES[row["tool"]](conn, args, now(conn), request_id)


def close(conn: psycopg.Connection) -> None:
    """Advance past the last pending due time so every held write lands."""
    last = conn.execute("select max(due_s) from pending_writes where not landed").fetchone()[0]  # pyright: ignore[reportOptionalSubscript]
    if last is not None:
        advance_to(conn, last + 1)
