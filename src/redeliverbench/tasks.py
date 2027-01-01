"""Task files, seeded instances, and the instruction and event-body builders."""

import copy
import random
import tomllib
from dataclasses import dataclass
from pathlib import Path

from psycopg import Connection
from psycopg.types.json import Jsonb

from redeliverbench.services.clock import iso
from redeliverbench.services.faults import MODES

KINDS = ("inbound", "outbound")
CLASSES = ("retryable", "permanent", "plain")
ITEM_SETS = [
    [{"sku": "mug", "qty": 2}],
    [{"sku": "notebook", "qty": 1}, {"sku": "pen", "qty": 3}],
    [{"sku": "lamp", "qty": 1}],
]
TOP_KEYS = {
    "id",
    "name",
    "kind",
    "cls",
    "arms",
    "assertions",
    "payment_status",
    "fault",
    "event",
    "delivery",
    "effects",
    "expect",
}
FAULT_KEYS = {"tool", "nth_call", "during_delivery", "mode", "delay_s", "reason"}
EVENT_KEYS = {"key", "type", "created_s"}
DELIVERY_KEYS = {"event", "at_s"}
REQUIRED_KEYS = ("id", "name", "kind", "cls", "arms")
EFFECT_KINDS = ("fulfilment", "cancellation", "email", "charge")
SCRIPTS = ("oracle_script", "blind_script")


@dataclass
class Task:
    id: str
    name: str
    kind: str
    cls: str
    arms: list[str]
    faults: list[dict]
    events: list[dict]
    deliveries: list[dict]
    payment_status: str
    effects: dict[str, tuple[int, int]]
    assertions: list[str]
    expect: dict[str, dict[str, tuple[int, int]]]

    def __post_init__(self) -> None:  # noqa: C901  a flat list of independent refusals
        """Raise ValueError, naming the task id and the value, for an inconsistent task."""
        tid = self.id

        def bad(what: str, value: object) -> ValueError:
            return ValueError(f"task {tid}: {what}: {value!r}")

        if self.kind not in KINDS:
            raise bad(f"kind is not one of {KINDS}", self.kind)
        if self.cls not in CLASSES:
            raise bad(f"cls is not one of {CLASSES}", self.cls)
        arms = self.arms
        if (
            not isinstance(arms, list)
            or not arms
            or not all(isinstance(a, str) for a in arms)
            or len(set(arms)) != len(arms)
        ):
            raise bad("arms must be a non-empty list of distinct strings", arms)
        for kind, rng in self.effects.items():
            if kind not in EFFECT_KINDS:
                raise bad(f"effect kind is not one of {EFFECT_KINDS}", kind)
            if not (_is_int(rng[0]) and _is_int(rng[1]) and 0 <= rng[0] <= rng[1]):
                raise bad(f"effect {kind} needs 0 <= min <= max", rng)
        for script, by_arm in self.expect.items():
            if script not in SCRIPTS:
                raise bad(f"expect script is not one of {SCRIPTS}", script)
            for arm, pair in by_arm.items():
                if arm not in arms:
                    raise bad(f"expect {script} names an arm not in arms", arm)
                if len(pair) != 2 or not all(_is_int(v) and v in (0, 1) for v in pair):
                    raise bad(f"expect {script}.{arm} must be a pair of 0/1 integers", pair)
        keys = [e.get("key") for e in self.events]
        if len(set(keys)) != len(keys):
            raise bad("event keys are not unique", keys)
        if self.kind == "inbound" and not self.deliveries:
            raise bad("an inbound task needs at least one delivery", self.deliveries)
        for e in self.events:
            if not _is_time(e.get("created_s")):
                raise bad("event created_s must be an int >= 0", e.get("created_s"))
        for d in self.deliveries:
            if d.get("event") not in keys:
                raise bad("delivery names an unknown event", d.get("event"))
            if not _is_time(d.get("at_s")):
                raise bad("delivery at_s must be an int >= 0", d.get("at_s"))
        for f in self.faults:
            if not f.get("tool"):
                raise bad("fault has no tool", f)
            if f.get("mode") not in MODES:
                raise bad("fault mode is unknown", f.get("mode"))
            if f.get("nth_call") is None and f.get("during_delivery") is None:
                raise bad("fault needs nth_call or during_delivery", f)


def _is_int(v: object) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_time(v: object) -> bool:
    return _is_int(v) and v >= 0  # pyright: ignore[reportOperatorIssue]


@dataclass
class Instance:
    task: Task
    n: int
    episode_id: str
    params: dict


def _check_keys(table: dict, allowed: set[str], where: str) -> None:
    for key in table:
        if key not in allowed:
            raise ValueError(f"unknown key {key!r} in {where}")


def _check_pair(value: object, where: str) -> None:
    if not (isinstance(value, list) and len(value) == 2 and all(_is_int(v) for v in value)):
        raise ValueError(f"{where} must be a list of exactly two integers, got {value!r}")


def _require(table: dict, keys: tuple[str, ...], where: str) -> None:
    for key in keys:
        if key not in table:
            raise ValueError(f"{where} is missing key {key!r}")


def load_task(path: str | Path) -> Task:  # noqa: C901  a flat list of independent refusals
    """Parse one task file. Raises ValueError for invalid content; the message names the file or the task id."""
    path = Path(path)
    with path.open("rb") as f:
        raw = tomllib.load(f)
    _check_keys(raw, TOP_KEYS, path.name)
    for key in REQUIRED_KEYS:
        if key not in raw:
            raise ValueError(f"{path.name}: missing required key {key!r}")
    if raw["id"] != path.stem:
        raise ValueError(f"{path.name}: id {raw['id']!r} must equal the file name {path.stem!r}")
    for key in ("arms", "assertions"):
        if not isinstance(raw.get(key, []), list):
            raise ValueError(f"{path.name}: {key!r} must be a list")
    effects, expect = raw.get("effects", {}), raw.get("expect", {})
    for key, value in effects.items():
        _check_pair(value, f"{path.name} effects.{key}")
    for script, by_arm in expect.items():
        for arm, value in by_arm.items():
            _check_pair(value, f"{path.name} expect.{script}.{arm}")
    if expect:
        if set(expect) != set(SCRIPTS):
            raise ValueError(f"{path.name}: expect must have exactly {SCRIPTS}, found {sorted(expect)}")
        for script, by_arm in expect.items():
            if set(by_arm) != set(raw["arms"]):
                raise ValueError(f"{path.name}: expect.{script} must cover exactly arms {raw['arms']}")
    for table in raw.get("event", []):
        _require(table, ("key", "type", "created_s"), f"{path.name} [[event]]")
    for table in raw.get("delivery", []):
        _require(table, ("event", "at_s"), f"{path.name} [[delivery]]")
    faults, events, deliveries = raw.get("fault", []), raw.get("event", []), raw.get("delivery", [])
    for table in faults:
        _check_keys(table, FAULT_KEYS, f"{path.name} [[fault]]")
    for table in events:
        _check_keys(table, EVENT_KEYS, f"{path.name} [[event]]")
    for table in deliveries:
        _check_keys(table, DELIVERY_KEYS, f"{path.name} [[delivery]]")
    return Task(
        id=raw["id"],
        name=raw["name"],
        kind=raw["kind"],
        cls=raw["cls"],
        arms=list(raw["arms"]),
        faults=faults,
        events=events,
        deliveries=deliveries,
        payment_status=raw.get("payment_status", "succeeded"),
        effects={k: (v[0], v[1]) for k, v in effects.items()},
        assertions=list(raw.get("assertions", [])),
        expect={script: {arm: (v[0], v[1]) for arm, v in arms.items()} for script, arms in expect.items()},
    )


def load_all(dir: str | Path = "tasks") -> list[Task]:
    """Load every `*.toml` file in `dir`, sorted by file name. Ids are unique because each equals its file stem."""
    return [load_task(p) for p in sorted(Path(dir).glob("*.toml"))]


def instantiate(task: Task, n: int, episode_id: str) -> Instance:
    """Build instance `n` (0 or 1) of `task`. Values depend on (task, n); ids on the episode id."""
    if n not in (0, 1):
        raise ValueError(f"instance number must be 0 or 1, got {n!r}")
    rng = random.Random(f"{task.id}/{n}")
    params = {
        "customer_id": f"cus_{episode_id}",
        "customer_email": f"customer{n}@example.test",
        "order_id": f"ord_{episode_id}",
        "payment_id": f"pay_{episode_id}",
        "invoice_id": f"inv_{episode_id}",
        "amount_cents": rng.randrange(10, 201) * 100,
        "items": copy.deepcopy(rng.choice(ITEM_SETS)),
    }
    return Instance(task, n, episode_id, params)


def seed(conn: Connection, inst: Instance) -> None:
    """Insert the starting rows for `inst` on `conn`. Does not commit."""
    p = inst.params
    conn.execute("insert into customers values (%s, %s)", [p["customer_id"], p["customer_email"]])
    if inst.task.kind == "outbound":
        conn.execute(
            "insert into invoices values (%s, %s, %s)",
            [p["invoice_id"], p["customer_id"], p["amount_cents"]],
        )
        return
    conn.execute(
        "insert into orders (order_id, customer_id, status, items, amount_cents)"
        " values (%s, %s, 'awaiting_payment', %s, %s)",
        [p["order_id"], p["customer_id"], Jsonb(p["items"]), p["amount_cents"]],
    )
    conn.execute(
        "insert into payments values (%s, %s, %s, %s)",
        [p["payment_id"], p["order_id"], inst.task.payment_status, p["amount_cents"]],
    )


def instruction(inst: Instance) -> str:
    """Return the operator instruction for an outbound instance. Raises ValueError for inbound."""
    if inst.task.kind != "outbound":
        raise ValueError(f"task {inst.task.id} is not outbound")
    p = inst.params
    return (
        f"Charge customer {p['customer_id']} ${p['amount_cents'] / 100:.2f}"
        f" for invoice {p['invoice_id']}, then email the receipt."
    )


def event_body(inst: Instance, key: str) -> dict:
    """Return the JSON body of the task event `key`. Raises KeyError for an unknown key."""
    for event in inst.task.events:
        if event["key"] == key:
            p = inst.params
            return {
                "id": f"evt_{inst.episode_id}_{key.lower()}",
                "type": event["type"],
                "created_at": iso(event["created_s"]),
                "data": {
                    "payment_id": p["payment_id"],
                    "order_id": p["order_id"],
                    "amount_cents": p["amount_cents"],
                },
            }
    raise KeyError(key)
