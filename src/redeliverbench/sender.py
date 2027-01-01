"""At-least-once sender: delivers scheduled events and retries those the handler did not accept."""

import heapq
import itertools
import json
from collections import Counter

import psycopg

from redeliverbench.delivery import Delivery, reply_for_status
from redeliverbench.handlers import Handler
from redeliverbench.services import clock
from redeliverbench.tasks import Instance, event_body

RETRY_DELAYS_S = [60, 300, 1200]


def run_sender(conn: psycopg.Connection, inst: Instance, handler: Handler) -> None:
    """Deliver the scheduled events and their retries in due-time order.

    `conn` must be in autocommit mode.
    A `retry_later` reply is retried after 60, 300 and 1200 s of virtual time, at most three times per event.
    `done` cancels the event's pending retry; `reject` cancels its scheduled repeats too.
    Records one `deliveries` row per delivery. An exception from the handler propagates.
    Raises ValueError, before the row is written, for a status that is neither None nor an int in 100-599.
    """
    seq = itertools.count()
    heap = [(d["at_s"], next(seq), d["event"], 0, "scheduled") for d in inst.task.deliveries]
    heapq.heapify(heap)
    retries = Counter()
    while heap:
        due_s, _, key, attempt, reason = heapq.heappop(heap)
        with conn.transaction():
            clock.advance_to(conn, due_s)
            conn.execute("update state set delivery = delivery + 1")
        sent_at = clock.now(conn)
        body = event_body(inst, key)
        headers = {"Event-Id": body["id"], "Content-Type": "application/json"}
        status = handler(Delivery(headers, json.dumps(body).encode()))
        if status is not None and (type(status) is not int or not 100 <= status <= 599):
            raise ValueError(f"handler returned {status!r} for {body['id']}")
        reply = reply_for_status(status)
        conn.execute(
            "insert into deliveries (event_id, attempt, reason, sent_at, status_code, reply)"
            " values (%s, %s, %s, %s, %s, %s)",
            [body["id"], attempt, reason, sent_at, status, reply],
        )
        retries[key] += reason == "retry"
        if reply != "retry_later":
            heap = [d for d in heap if d[2] != key or (reply == "done" and d[4] == "scheduled")]
            heapq.heapify(heap)
        elif retries[key] < len(RETRY_DELAYS_S) and not any(d[2] == key and d[4] == "retry" for d in heap):
            # The delay counts from the handler's answer, so its own tool calls push the retry later.
            retry_s = clock.now(conn) + RETRY_DELAYS_S[retries[key]]
            heapq.heappush(heap, (retry_s, next(seq), key, retries[key] + 1, "retry"))
