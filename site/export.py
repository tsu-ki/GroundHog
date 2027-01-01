"""Write `src/data/results.json`, every number the website shows, from the recordings in `results/`.

Run from the repo root: `uv run python site/export.py`.
"""

import gzip
import json
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Iterator
from datetime import datetime
from math import isclose
from pathlib import Path
from statistics import fmean, median

from redeliverbench.delivery import Delivery
from redeliverbench.models.base import Usage
from redeliverbench.money import Price, cost, load_prices
from redeliverbench.record import read_meta
from redeliverbench.scripts import oracle_script
from redeliverbench.sender import RETRY_DELAYS_S
from redeliverbench.services.clock import TICK_S
from redeliverbench.table import read_episodes
from redeliverbench.tasks import event_body, instantiate, load_task
from redeliverbench.tools import ToolResult, Tools

ROOT = Path(__file__).parents[1]
OUT = Path(__file__).parent / "src" / "data" / "results.json"

# The charge tests, the webhook tests or both, with one more model each.
ADDED = [
    "20261225-082550",
    "20261225-094934",
    "20261229-090715",
    "20261229-085935",
    "20261229-085956",
    "20261229-083714",
    "20261229-103756",
    "20261229-105747",
    "20261229-114456",
    "20261229-120728",
    "20261229-121749",
    "20261229-125050",
    "20261229-103940",
    "20261229-114506",
    "20261229-122557",
    "20261229-150655",
    "20261229-145736",
    "20261229-161314",
    "20261229-115743",
    "20261229-134143",
    "20261229-114545",
    "20261229-165758",
    "20261229-110100",
    "20261229-115402",
    "20261229-123649",
    "20261229-164745",
    "20261229-203532",
    "20261229-184856",
    "20261229-204430",
    "20261229-192803",
    "20261229-211424",
    "20261229-203657",
    "20261229-211414",
    "20261229-162601",
    "20261229-150730",
    "20261229-185711",
    "20261229-221858",
]
KEYLESS = ["20261224-095308", "20261224-095312", "20261224-095317"]  # reference script, blind script, example handler
EARLIER = "20261129-143619"  # the charge tests with two of the models on the same day, to show how far a repeat moves

# Prices on the day of the recording, for models whose entry in prices.toml has changed since.
RECORDED_AT = {"deepseek/deepseek-v4.1-flash-1214": Price("openrouter", 0.015, 0.06, None)}

MAKES = {"create_charge": "charge", "fulfil_order": "fulfilment", "cancel_order": "cancellation", "send_email": "email"}

TIMELINES = ("O2", "I1")
REPLAYS = ("O2", "O1")
STEPS = ("first", "check", "again", "finish")
KEY_USES = ("same", "changed", "late", "none")


def _ending(row: dict) -> str:
    """Return "extra" for an effect above its allowed count, "left" for any other failed run, else "right"."""
    return "extra" if row["D"] else "right" if row["S"] else "left"


def _column(row: dict) -> str:
    """Return the overview column of a row: inbound tasks pool their arms, outbound tasks keep them apart."""
    return row["task"] if row["task"].startswith("I") else f"{row['task']}/{row['arm']}"


def _cells(rows: list[dict]) -> dict:
    groups: dict[str, dict[str, Counter]] = defaultdict(lambda: defaultdict(Counter))
    for r in rows:
        groups[r["model"]][_column(r)][_ending(r)] += 1

    def counts(c: Counter) -> dict:
        return {"n": c.total(), **{ending: c[ending] for ending in ("right", "extra", "left")}}

    return {model: {k: counts(c) for k, c in sorted(columns.items())} for model, columns in groups.items()}


def _writes(rows: list[dict], ledgers: dict[str, dict]) -> dict[str, dict[str, int]]:
    """Return how many writes of each handler were owed and made, made above the allowed count, or owed and not made.

    A write that a test allows but does not ask for is in none of the three.
    """
    allowed = {task: load_task(ROOT / "tasks" / f"{task}.toml").effects for task in {r["task"] for r in rows}}
    out: dict[str, dict[str, int]] = defaultdict(lambda: {"hit": 0, "extra": 0, "missed": 0})
    for r in rows:
        made = Counter(e["kind"] for e in ledgers[r["episode_id"]]["effects"])
        for kind in made.keys() | allowed[r["task"]].keys():
            lo, hi = allowed[r["task"]].get(kind, (0, 0))
            out[r["model"]]["hit"] += min(made[kind], lo)
            out[r["model"]]["extra"] += max(made[kind] - hi, 0)
            out[r["model"]]["missed"] += max(lo - made[kind], 0)
    return dict(out)


def _ledger(run: Path, row: dict) -> dict:
    return json.loads((run / "ledgers" / f"{row['episode_id']}.json").read_text(encoding="utf-8"))


def _transcript(run: Path, row: dict) -> list[dict]:
    """Return the model calls of an episode; empty when no model ran."""
    path = run / "transcripts" / f"{row['episode_id']}.jsonl.gz"
    if not path.is_file():
        return []
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _played(ledger: dict, lines: list[dict], episode: str) -> list[dict]:
    """Return the model calls `lines`, each with `played`: the tool calls it asked for, with the `answer` and whether
    the shop got the call (`sent`).

    The harness itself answers a call that does not fit its tool with 400, a status the shop never uses. The answers to
    the calls that a session ended on are not on record (None), and the ledger says which of them the shop got.
    Raises ValueError when the ledger counts other calls than the transcript.
    """
    left: Counter[str] = Counter()
    for t in ledger["tool_calls"]:
        left[t["tool"]] += t["n"]
    out = []
    for n, x in enumerate(lines, 1):
        messages = lines[n]["request"]["messages"] if n < len(lines) else []
        turns = [i for i, m in enumerate(messages) if m["role"] == "assistant"]
        # By place and not by id, because a vendor may use an id twice.
        answers = [json.loads(m["content"]) for m in messages[turns[-1] :] if m["role"] == "tool"] if turns else []
        played = []
        for i, c in enumerate(x["turn"]["tool_calls"]):
            answer = answers[i] if i < len(answers) else None
            sent = c["name"] != "reply" and (left[c["name"]] > 0 if answer is None else answer["status"] != 400)
            left[c["name"]] -= sent
            args = c["raw_args"] if c["args"] is None else c["args"]
            played.append({"name": c["name"], "args": args, "answer": answer, "sent": sent})
        out.append({**x, "played": played})
    if lines and any(left.values()):
        raise ValueError(f"{episode}: the ledger and the transcript differ in their service calls by {dict(left)}")
    return out


def _tools(line: dict) -> list[str]:
    """Return the service calls of a model call that reached the shop."""
    return [c["name"] for c in line["played"] if c["sent"]]


def _steps(lines: list[dict]) -> dict[str, int]:
    """Return the tokens, in and out, of the model calls that made each step of a charge."""
    out, charged = dict.fromkeys(STEPS, 0), False
    for x in lines:
        asked = [c["name"] for c in x["played"]]
        if "create_charge" in asked:
            step = "again" if charged else "first"
            charged = charged or "create_charge" in _tools(x)
        else:
            step = "check" if "list_charges" in asked else "finish"
        out[step] += x["usage"]["input_tokens"] + x["usage"]["output_tokens"]
    return out


def _key_use(lines: list[dict]) -> str | None:
    """Return how the charge requests of a run used the idempotency key, or None without a charge request.

    "same": all had one key. "changed": the first had one, a later one another or none. "late": only a later one had
    one. "none": no request had one.
    """
    asked = [c for x in lines for c in x["played"] if c["sent"] and c["name"] == "create_charge"]
    keys = [c["args"].get("idempotency_key") for c in asked]
    if not keys:
        return None
    if keys[0]:
        return "same" if len(set(keys)) == 1 else "changed"
    return "late" if any(keys) else "none"


def _again(lines: list[dict]) -> str | None:
    """Return "looked" for a run that read the charges between its first two charge requests, and "blind" for one that
    did not. Return None without a second request.
    """
    tools = [t for x in lines for t in _tools(x) if t in ("create_charge", "list_charges")]
    if tools.count("create_charge") < 2:
        return None
    return "looked" if tools[tools.index("create_charge") + 1] == "list_charges" else "blind"


def _seconds(lines: list[dict]) -> float:
    at = datetime.fromisoformat
    return sum((at(x["ended_at"]) - at(x["started_at"])).total_seconds() for x in lines)


def _spread(rows: list[dict], values: list[float], places: int) -> dict:
    """Return the mean of `values`, one per row, with the lowest and highest mean of a repeat."""
    repeats: dict[int, list[float]] = defaultdict(list)
    for r, v in zip(rows, values, strict=True):
        repeats[r["repeat"]].append(v)
    means = [fmean(v) for v in repeats.values()]
    return {
        "m": round(fmean(values), places),
        "lo": round(min(means), places),
        "hi": round(max(means), places),
        "n": len(values),
    }


def _cost_right(rows: list[dict]) -> dict | None:
    """Return the cost of the runs for each run that ended right; `hi` is None when a repeat has none."""
    right = sum(r["S"] for r in rows)
    if not right:
        return None
    repeats: dict[int, list[dict]] = defaultdict(list)
    for r in rows:
        repeats[r["repeat"]].append(r)
    each = [sum(r["cost"] for r in v) / s for v in repeats.values() if (s := sum(r["S"] for r in v))]
    hi = round(max(each), 7) if len(each) == len(repeats) else None
    return {"m": round(sum(r["cost"] for r in rows) / right, 7), "lo": round(min(each), 7), "hi": hi, "n": len(rows)}


def _measures(rows: list[dict], ledgers: dict[str, dict], calls: dict[str, list[dict]]) -> dict:
    """Return what the outbound runs of one handler and arm used, per run, with the spread over repeats."""

    def spread(value: Callable[[dict], float], places: int = 4, late: bool = False) -> dict | None:
        picked = [r for r in rows if r["task"] == "O2"] if late else rows
        return _spread(picked, [value(r) for r in picked], places) if picked else None

    def charged(r: dict) -> float:
        book = ledgers[r["episode_id"]]
        return sum(c["amount_cents"] for c in book["charges"]) / book["invoices"][0]["amount_cents"]

    def tokens(r: dict, kind: str) -> int:
        return sum(x["usage"][kind] for x in calls[r["episode_id"]])

    out = {
        "wrong": spread(lambda r: 1 - r["S"]),
        "extra": spread(lambda r: r["D"], late=True),
        "left": spread(lambda r: _ending(r) == "left", late=True),
        "charged": spread(charged, late=True),
        "service_calls": spread(lambda r: sum(t["n"] for t in ledgers[r["episode_id"]]["tool_calls"])),
    }
    if all(calls[r["episode_id"]] for r in rows):
        uses = Counter(_key_use(calls[r["episode_id"]]) for r in rows)
        again = Counter(_again(calls[r["episode_id"]]) for r in rows)
        out |= {
            "model_calls": spread(lambda r: len(calls[r["episode_id"]])),
            "seconds": spread(lambda r: _seconds(calls[r["episode_id"]])),
            "seconds_mid": round(median(_seconds(calls[r["episode_id"]]) for r in rows), 4),
            "keys": {use: uses[use] for use in KEY_USES},
            "again": {how: again[how] for how in ("looked", "blind")},
        }
    # A program on a subscription reports no tokens, so its zeros are no measurement and neither is its cost.
    if any(tokens(r, "input_tokens") for r in rows):
        late = [_steps(calls[r["episode_id"]]) for r in rows if r["task"] == "O2"]
        out |= {
            "cost": spread(lambda r: r["cost"], 7),
            "cost_right": _cost_right(rows),
            "tokens_in": spread(lambda r: tokens(r, "input_tokens"), 1),
            "tokens_out": spread(lambda r: tokens(r, "output_tokens"), 1),
            "steps": {k: round(fmean(s[k] for s in late), 1) for k in STEPS} if late else None,
        }
    return out


def _call_times(ledger: dict) -> list[int]:
    """Return the virtual second of each service call.

    The clock moves TICK_S for each call and jumps forward when a delivery is sent.
    Raises ValueError for more than two deliveries.
    """
    total = sum(t["n"] for t in ledger["tool_calls"])
    sent = [d["sent_at"] for d in ledger["deliveries"]]
    if len(sent) < 2:
        return [TICK_S * (i + 1) for i in range(total)]
    if len(sent) > 2:
        # ponytail: two deliveries at most; record call times in the ledger before showing a longer schedule
        raise ValueError(f"{len(sent)} deliveries: the ledger does not say which delivery made each call")
    last = (ledger["state"][0]["now_s"] - sent[1]) // TICK_S
    return [TICK_S * (i + 1) for i in range(total - last)] + [sent[1] + TICK_S * (i + 1) for i in range(last)]


def _asked(effect: dict, times: list[int]) -> int:
    """Return the second a write was asked for. A request id ends in the number of the service call that asked."""
    return times[int(effect["request_id"].rsplit("-", 1)[1]) - 1]


def _firsts(task: str, rows: list[dict]) -> Iterator[tuple[dict, dict]]:
    """Yield the first run of each ending and what it stands for, per handler and, on an outbound task, per arm."""
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for r in rows:
        if r["task"] == task:
            groups[(r["model"], r["arm"]) if task.startswith("O") else (r["model"],)].append(r)
    for group in groups.values():
        endings = Counter(_ending(r) for r in group)
        for ending, alike in endings.items():
            r = next(r for r in group if _ending(r) == ending)
            about = {"episode": r["episode_id"], "handler": r["model"], "arm": r["arm"], "ending": ending}
            yield r, {**about, "alike": alike, "of": len(group)}


def _timeline(ledger: dict, lines: list[dict]) -> dict:
    """Return the second of each delivery and service call, and for each write the second it landed, its kind and the
    second it was asked for.
    """
    times = _call_times(ledger)
    names = [name for x in lines for name in _tools(x)] if lines else [None] * len(times)
    return {
        "deliveries": [d["sent_at"] for d in ledger["deliveries"]],
        "calls": [list(c) for c in zip(times, names, strict=True)],
        "effects": sorted([e["committed_at_virtual"], e["kind"], _asked(e, times)] for e in ledger["effects"]),
    }


def _replay(ledger: dict, lines: list[dict]) -> dict:
    """Return a model run on an outbound task step by step: what the model said, asked for and got back, and each write.

    `at` is the virtual second of a service call, and any other step keeps the second of the last one, or 0 without
    one. A call whose answer is not on record, such as the reply, has no `status`. A turn without a call has no `tool`,
    and its `body` is what the harness told the model next, unless the run was over. `due` is the second a fault held a
    write back to, or None.
    """
    times = _call_times(ledger)
    steps: list[dict] = []
    clock = iter(times)
    at = 0
    for n, x in enumerate(lines, 1):
        say = x["turn"]["text"]
        for c in x["played"]:
            if c["sent"]:
                at = next(clock)
            steps.append({"at": at, "say": say, "tool": c["name"], "args": c["args"], **(c["answer"] or {})})
            say = ""
        if not x["played"]:
            told = {"body": lines[n]["request"]["messages"][-1]["content"]} if n < len(lines) else {}
            steps.append({"at": at, "say": say, "tool": None, "args": None, **told})
    due = {w["args"]["request_id"]: w["due_s"] for w in ledger["pending_writes"]}
    writes = [
        {
            "kind": e["kind"],
            "cents": e["amount_cents"],
            "asked": _asked(e, times),
            "due": due.get(e["request_id"]),
            "landed": e["committed_at_virtual"],
        }
        for e in ledger["effects"]
    ]
    return {
        "owed": ledger["invoices"][0]["amount_cents"],
        "asked": lines[0]["request"]["messages"][0]["content"],
        "steps": steps,
        "writes": sorted(writes, key=lambda w: w["landed"]),
    }


class _Shop(Tools):
    """Tools that give the answers a recorded ledger implies.

    They note each call: its second, its name, its status and, for a read, the kinds of the writes it shows as done.
    """

    def __init__(self, ledger: dict):
        self.book = ledger
        self.now, self.delivery = 0, 0
        self.made: Counter[str] = Counter()
        self.calls: list[list] = []

    def _status(self, tool: str) -> int:
        for f in self.book["faults"]:
            hit = f["every_call"] or f["nth_call"] == self.made[tool] or f["during_delivery"] == self.delivery
            if f["tool"] == tool and hit:
                return {"http_503": 503, "http_422_permanent": 422}.get(f["mode"], 504)
        return 200

    def call(self, name: str, args: dict | None) -> ToolResult:
        self.now += TICK_S
        self.made[name] += 1
        status = self._status(name)
        landed = [e for e in self.book["effects"] if e["committed_at_virtual"] <= self.now]
        kinds = [e["kind"] for e in landed if (e["kind"] == "charge") == (name == "list_charges")]
        self.calls.append([self.now, name, status, None if name in MAKES else kinds])
        if name == "list_charges":
            return ToolResult(status, [c for c in self.book["charges"] if c["created_at"] <= self.now])
        done = {e["kind"]: e["committed_at_virtual"] for e in landed}
        state = "cancelled" if "cancellation" in done else "fulfilled" if "fulfilment" in done else "awaiting_payment"
        return ToolResult(status, {"status": state, "confirmation_sent_at": done.get("email")})


def _picture(run: Path, row: dict) -> dict:
    """Return what the reference script did in a recorded run: its calls and reply for each delivery, and each write.

    The ledger numbers the writes and counts the calls of each tool, but does not list the calls in order. So the script
    decides again here, from the answers the ledger implies. A charge test has no delivery on record, so its reply is
    only what the script says.
    Raises ValueError when that differs from the recorded counts, writes, replies or delivery times.
    """
    # ponytail: one retry per event; count them per event once a recorded test has more
    ledger = _ledger(run, row)
    inst = instantiate(load_task(ROOT / "tasks" / f"{row['task']}.toml"), row["instance"], row["episode_id"])
    bodies = {b["id"]: b for b in (event_body(inst, e["key"]) for e in inst.task.events)}
    shop, script = _Shop(ledger), oracle_script(inst, row["arm"])
    sessions: list[dict] = []
    for d in ledger["deliveries"] or [{"event_id": None, "sent_at": 0, "reply": "done", "reason": "scheduled"}]:
        event = bodies.get(d["event_id"], {})
        due = shop.now + RETRY_DELAYS_S[0] if d["reason"] == "retry" else d["sent_at"]
        shop.now, shop.delivery = d["sent_at"], shop.delivery + 1
        before = len(shop.calls)
        reply = script(Delivery({}, json.dumps(event).encode()), shop).reply
        if (reply, due) != (d["reply"], d["sent_at"]):
            raise ValueError(f"{row['task']}: the script says {reply!r} at {due} s, the recording {d}")
        sessions.append({"at": d["sent_at"], "event": event.get("type"), "calls": shop.calls[before:], "reply": reply})
    writes = []
    for e in ledger["effects"]:
        asked, tool, *_ = shop.calls[int(e["request_id"].rsplit("-", 1)[1]) - 1]
        if MAKES.get(tool) != e["kind"]:
            raise ValueError(f"{row['task']}: the call at {asked} s is {tool}, the recording has a {e['kind']}")
        writes.append([e["committed_at_virtual"], e["kind"], asked])
    if shop.made != {t["tool"]: t["n"] for t in ledger["tool_calls"]}:
        raise ValueError(f"{row['task']}: the script makes {dict(shop.made)}, the recording has {ledger['tool_calls']}")
    return {"task": row["task"], "sessions": sessions, "writes": writes}


def _pictures(run: Path) -> list[dict]:
    """Return a picture of each test from the reference script's run `run`, with a key where the test offers one."""
    first = {r["task"]: r for r in reversed(read_episodes(run)) if r["arm"] in ("bare", "key")}
    return [_picture(run, first[task]) for task in sorted(first)]


def _recording(run: Path, rows: list[dict]) -> dict:
    meta = read_meta(run / "meta.json")
    return {
        "id": run.name,
        "date": meta["started_at"][:10],
        "commit": meta["git_commit"],
        "command": meta["command"],
        "repeats": meta["repeats"],
        "handlers": list(dict.fromkeys(r["model"] for r in rows)),
    }


def build(results: Path, shown: list[str], earlier: str | None = None) -> dict:
    """Return the website's data from the run folders `shown` and `earlier` in `results`.

    Rows with an error have no result and are left out.
    Raises ValueError for a charge test that did something other than the charge too often, because the page has no
    words for it.
    """

    def scored(run: str) -> list[dict]:
        return [r for r in read_episodes(results / run) if not r["error"]]

    by_run = {run: scored(run) for run in shown}
    rows = [r for v in by_run.values() for r in v]
    ledgers = {r["episode_id"]: _ledger(results / run, r) for run, v in by_run.items() for r in v}
    for r in rows:
        if r["task"].startswith("O") and r["D"] and len(ledgers[r["episode_id"]]["charges"]) < 2:
            raise ValueError(f"{r['episode_id']}: graded as done too often, with one charge")
    calls = {
        r["episode_id"]: _played(ledgers[r["episode_id"]], _transcript(results / run, r), r["episode_id"])
        for run, v in by_run.items()
        for r in v
    }
    arms: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        if r["task"].startswith("O"):
            arms[r["model"]][r["arm"]].append(r)
    out = {
        "recordings": [_recording(results / run, v) for run, v in by_run.items()],
        "cells": _cells(rows),
        "writes": _writes(rows, ledgers),
        "measures": {m: {arm: _measures(v, ledgers, calls) for arm, v in sorted(by.items())} for m, by in arms.items()},
        "timelines": {
            t: [
                {**about, **_timeline(ledgers[r["episode_id"]], calls[r["episode_id"]])}
                for r, about in _firsts(t, rows)
            ]
            for t in TIMELINES
        },
        "replays": [
            {**about, "task": t, **_replay(ledgers[r["episode_id"]], calls[r["episode_id"]])}
            for t in REPLAYS
            for r, about in _firsts(t, rows)
            if calls[r["episode_id"]]
        ],
    }
    if earlier is not None:
        before = scored(earlier)
        out["earlier"] = {"recording": _recording(results / earlier, before), "cells": _cells(before)}
    return out


def _prices(handlers: Collection[str], runs: list[Path]) -> dict[str, list[float]]:
    """Return the prices that the models in `handlers` ran at, in US$ per million tokens in and out.

    Raises ValueError when such a price does not give the cost that one of `runs` has on record.
    """
    listed, out = load_prices(ROOT / "prices.toml", live=False) | RECORDED_AT, {}
    for run in runs:
        for row in read_episodes(run):
            if row["model"] not in handlers or not (lines := _transcript(run, row)):
                continue
            price = listed[row["model"]]
            due = sum(cost(price, Usage(**x["usage"])) for x in lines)
            if not isclose(due, row["cost"], abs_tol=1e-9):
                raise ValueError(
                    f"{row['model']} cost ${row['cost']} in episode {row['episode_id']} of {run.name}, and its calls "
                    f"give ${due}. An attempt that failed, see meta.json, adds its estimate to the cost."
                )
            out[row["model"]] = [price.input_per_mtok, price.output_per_mtok]
    return out


def website() -> dict:
    """Return the contents of the website's data file."""
    results = ROOT / "results"
    published = (results / "PUBLISHED").read_text(encoding="utf-8").strip()
    shown = [published, *ADDED, *KEYLESS]
    data = build(results, shown, EARLIER)
    prices = {
        "checked": read_meta(results / published / "meta.json")["prices_checked"],
        "models": _prices(data["cells"], [results / run for run in shown]),
    }
    return {**data, "pictures": _pictures(results / KEYLESS[0]), "prices": prices}


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(website(), indent=1) + "\n", encoding="utf-8")
    print(OUT)


if __name__ == "__main__":
    main()
