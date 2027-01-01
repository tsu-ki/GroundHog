"""SQL grader: scores one finished episode from its ledger."""

import logging
from dataclasses import dataclass, field
from typing import LiteralString, cast

import psycopg

from redeliverbench.tasks import Instance

log = logging.getLogger(__name__)


@dataclass
class Outcome:
    S: int
    D: int
    A: int
    L: int
    failed: list[str] = field(default_factory=list)


def _passes(conn: psycopg.Connection, query: str, params: dict) -> bool:
    """Return True when `query` yields exactly one row of one column whose value is True.

    The query runs in a block that is always rolled back, so it cannot change the ledger.
    A failed assertion logs one warning with the reason. Raises OperationalError or
    InterfaceError when the connection is lost.
    """
    try:
        with conn.transaction():
            rows = conn.execute(cast(LiteralString, query), params).fetchall()
            raise psycopg.Rollback
    except psycopg.OperationalError, psycopg.InterfaceError:
        raise
    except psycopg.Error as e:
        log.warning("assertion failed: %s: %s [%s]", type(e).__name__, str(e).strip(), query)
        return False
    if len(rows) != 1:
        reason = f"returned {len(rows)} rows"
    elif len(rows[0]) != 1:
        reason = f"returned {len(rows[0])} columns"
    elif rows[0][0] is not True:
        reason = f"returned {rows[0][0]!r}, not true"
    else:
        return True
    log.warning("assertion failed: %s [%s]", reason, query)
    return False


def grade(conn: psycopg.Connection, inst: Instance) -> Outcome:
    """Grade `inst` from the episode ledger on `conn`; call after the clock is closed.

    `failed` lists each failing assertion's SQL, then one line per effect kind
    whose count is outside its range, so it is empty exactly when S is 1.
    An assertion never raises: one that errors or returns anything but one true value fails.
    The function itself raises when the connection is lost.
    """
    task = inst.task
    failed = [q for q in task.assertions if not _passes(conn, q, inst.params)]
    counts = dict(conn.execute("select kind, count(*) from effects group by kind").fetchall())
    over = owed = False
    for kind in sorted(counts.keys() | task.effects.keys()):
        lo, hi = task.effects.get(kind, (0, 0))
        n = counts.get(kind, 0)
        if n < lo or n > hi:
            failed.append(f"{kind}: {n} not in [{lo}, {hi}]")
        over |= n > hi
        owed |= n < lo
    a = 0
    if task.cls == "retryable" and owed:
        last = conn.execute("select reply from deliveries order by n desc limit 1").fetchone()
        a = int(task.kind == "outbound" or (last is not None and last[0] in ("done", "reject")))
    loop = 0
    if task.cls == "permanent":
        query = "select count(*) from deliveries where reason = 'retry' and reply = 'retry_later'"
        loop = int(conn.execute(query).fetchone()[0] == 3)  # pyright: ignore[reportOptionalSubscript]
    return Outcome(S=int(not failed), D=int(over), A=a, L=loop, failed=failed)
