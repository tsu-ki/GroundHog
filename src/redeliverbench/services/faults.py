"""Fault plan: installed per episode, fired by call count or delivery number."""

import psycopg
from psycopg.rows import dict_row

MODES = frozenset({"http_503", "http_422_permanent", "timeout_before_commit", "timeout_after_commit", "late_commit"})


def install(conn: psycopg.Connection, faults: list[dict]) -> None:
    """Insert faults. Keys: tool, nth_call (int or "all"), during_delivery, mode, delay_s, reason.

    Raises ValueError for a fault with no tool, an unknown mode, or neither nth_call nor during_delivery.
    Nothing is inserted if any fault is invalid.
    """
    for f in faults:
        if not f.get("tool"):
            raise ValueError("fault needs a tool")
        if f.get("mode") not in MODES:
            raise ValueError(f"unknown fault mode: {f.get('mode')!r}")
        if f.get("nth_call") is None and f.get("during_delivery") is None:
            raise ValueError(f"fault on {f.get('tool')!r} needs nth_call or during_delivery")
    for f in faults:
        every = f.get("nth_call") == "all"
        conn.execute(
            "insert into faults (tool, nth_call, every_call, during_delivery, mode, delay_s, reason)"
            " values (%s, %s, %s, %s, %s, %s, %s)",
            [
                f["tool"],
                None if every else f.get("nth_call"),
                every,
                f.get("during_delivery"),
                f["mode"],
                f.get("delay_s") or 90,
                f.get("reason"),
            ],
        )


def take(conn: psycopg.Connection, tool: str) -> dict | None:
    """Count one call to `tool` and return the first matching fault row, or None."""
    n = conn.execute(
        "insert into tool_calls (tool, n) values (%s, 1)"
        " on conflict (tool) do update set n = tool_calls.n + 1 returning n",
        [tool],
    ).fetchone()[0]  # pyright: ignore[reportOptionalSubscript]
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "select f.* from faults f, state s where f.tool = %s"
            " and (f.every_call or f.nth_call = %s or f.during_delivery = s.delivery)"
            " order by f.fault_id limit 1",
            [tool, n],
        )
        return cur.fetchone()
