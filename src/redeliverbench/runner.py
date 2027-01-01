"""`redeliver run`: the episode grid, the budget and the results directory."""

import dataclasses
import json
import logging
import os
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

import httpx

from redeliverbench import db, handlers, money, record, runconfig, tasks
from redeliverbench.delivery import Delivery, SessionResult
from redeliverbench.episode import EXTERNAL, Env, EpisodeResult, run_episode
from redeliverbench.loop import llm_policy
from redeliverbench.models.base import Model, Turn
from redeliverbench.models.replay import ReplayMismatch, ReplayModel
from redeliverbench.money import EpisodeCapped, RunStopped
from redeliverbench.record import Recorder, redact
from redeliverbench.table import read_episodes, render
from redeliverbench.tools import Tools

SPEND_PATH = Path("results/spend.jsonl")

MAX_ATTEMPTS = 3
MAX_FAILED_IN_A_ROW = 3
# Fourteen waits of five minutes are longer than a quota that refills every hour.
QUOTA_WAIT_S = 300
QUOTA_WAITS = 14
# A day: a laptop that sleeps through the night is offline for hours.
OFFLINE_WAITS = 288

log = logging.getLogger(__name__)


class Slot(NamedTuple):
    """One episode of the grid; `src` is the source run's row in a replay."""

    name: str
    task: tasks.Task
    n: int
    arm: str
    repeat: int
    src: dict | None = None


def _slots(cfg: runconfig.RunConfig, selected: list[tasks.Task], names: list[str]) -> list[Slot]:
    """Return the grid in run order: repeat, model, task, instance, arm."""
    return [
        Slot(name, task, n, arm, repeat)
        for repeat in range(cfg.repeats)
        for name in names
        for task in selected
        for n in (0, 1)
        for arm in (
            [EXTERNAL]
            if cfg.handler_url is not None
            else task.arms
            if cfg.arms is None
            else [a for a in cfg.arms if a in task.arms]
        )
    ]


class RunAborted(Exception):
    """MAX_FAILED_IN_A_ROW episodes in a row failed every attempt. `last_error` is the last error text."""

    def __init__(self, last_error: str):
        super().__init__(f"{MAX_FAILED_IN_A_ROW} episodes in a row failed every attempt; last error: {last_error}")
        self.last_error = last_error


def services_url() -> str:
    """Return REDELIVER_SERVICES_URL, or http://localhost:8790 when it is not set."""
    return os.environ.get("REDELIVER_SERVICES_URL", "http://localhost:8790")


def default_services() -> httpx.Client:
    """Return a client for the mock services at `services_url()`."""
    return httpx.Client(base_url=services_url())


def new_run_id() -> str:
    """Return the current UTC time as `yyyymmdd-hhmmss`."""
    return datetime.now(UTC).strftime("%Y%m%d-%H%M%S")


def command_line(cfg: runconfig.RunConfig) -> str:
    """Return the `redeliver run` command that reproduces `cfg`.

    A handler URL is recorded as scheme, host and port, so the command names the handler but may not reproduce the run.
    """
    if cfg.replay is not None:
        return f"redeliver run --replay {cfg.replay} --out {cfg.out}"
    if cfg.handler_url is not None:
        return (
            f"redeliver run --handler-url {handlers.recorded_url(cfg.handler_url)} --tasks {','.join(cfg.tasks)} "
            f"--repeats {cfg.repeats} --out {cfg.out}"
        )
    source = [f"--model {m}" for m in cfg.models] if cfg.models else [f"--script {cfg.script}"]
    arm = "all" if cfg.arms is None else ",".join(cfg.arms)
    return " ".join(
        [
            "redeliver run",
            *source,
            f"--arm {arm}",
            f"--tasks {','.join(cfg.tasks)}",
            f"--repeats {cfg.repeats}",
            f"--out {cfg.out}",
        ]
    )


def git_commit() -> str:
    """Return REDELIVER_GIT_COMMIT when set, else `git rev-parse HEAD`, else "unknown"."""
    env = os.environ.get("REDELIVER_GIT_COMMIT")
    if env:
        return env
    try:
        r = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True, timeout=10)
    except OSError, subprocess.SubprocessError:
        return "unknown"
    return r.stdout.strip() or "unknown"


def exit_code(episodes: list[dict]) -> int:
    """Return 2 when any episode has an error, 1 when any has D, A or L set
    or an external row has S != 1, else 0.
    """
    if any(e["error"] for e in episodes):
        return 2
    return int(
        any(e["D"] == 1 or e["A"] == 1 or e["L"] == 1 or (e.get("model") == EXTERNAL and e["S"] != 1) for e in episodes)
    )


def _complete(
    model: Model, price: money.Price, budget: money.Budget, recorder: Recorder, episode_id: str
) -> Callable[[dict], Turn]:
    """Return the `complete` function for one episode; a request with no assistant message starts the next session."""
    session = -1

    def complete(request: dict) -> Turn:
        nonlocal session
        index = sum(1 for m in request["messages"] if m["role"] == "assistant")
        if index == 0:
            session += 1
        worst = money.worst_case(price, len(json.dumps(request)))
        budget.check(worst)
        started_at = record.utc_now()
        try:
            turn = model.complete(**request)
        except BaseException as e:
            # ponytail: a failed call may still have been billed; it is charged its estimate
            # until the adapter reports usage on failure. One refused for a quota or never sent is not billed.
            if not (_over_quota(e) or _unsent(e)):
                budget.add(worst, model.name)
            raise
        try:
            c = money.cost(price, turn.usage)
        except ValueError:
            # ponytail: an above-tier call is charged its estimate; price the higher tier if prompts approach it
            budget.add(worst, model.name)
            raise
        try:
            recorder.write(episode_id, session, index, request, turn, c, started_at=started_at)
        finally:
            budget.add(c, model.name)
        if c > worst:
            log.warning("episode %s: call cost %.6f exceeded its estimate %.6f", episode_id, c, worst)
        return turn

    return complete


def _append(path: Path, row: dict) -> None:
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")
        f.flush()
        os.fsync(f.fileno())


def _refused_with(e: BaseException, *statuses: int) -> bool:
    """Tell whether a vendor answered the call with one of these HTTP statuses.

    The OpenAI and Anthropic SDKs keep the status in `status_code`, Google's and `chat.AnswerError` in `code`.
    """
    return getattr(e, "status_code", None) in statuses or getattr(e, "code", None) in statuses


def _over_quota(e: BaseException) -> bool:
    """Tell whether a vendor refused the call with HTTP 429."""
    return _refused_with(e, 429)


def _out_of_reach(e: BaseException) -> bool:
    """Tell whether a call got no answer from the vendor: a lost connection, a timeout, a program that failed,
    or a refusal because the service is overloaded (HTTP 503, and 529 at Anthropic).

    The names are those of the OpenAI and Anthropic SDKs, of httpx, which Google's lets through, and of `cli`.
    """
    return _refused_with(e, 503, 529) or _offline(e) or "CliError" in {c.__name__ for c in type(e).__mro__}


def _unsent(e: BaseException) -> bool:
    """Tell whether a call never reached the vendor: httpx could not connect. The SDKs keep its error as the cause."""
    return any(c.__name__ == "ConnectError" for x in (e, e.__cause__) for c in type(x).__mro__)


def _offline(e: BaseException) -> bool:
    """Tell whether a call ended without an HTTP answer: no connection, a lost one, or a timeout."""
    return not {c.__name__ for c in type(e).__mro__}.isdisjoint({"APIConnectionError", "TransportError"})


def _attempts(
    eid: str, play: Callable[[], EpisodeResult], meta: dict, meta_path: Path, limit: int = MAX_ATTEMPTS
) -> tuple[EpisodeResult | None, str]:
    """Run `play` up to `limit` times; return its result, or None and the last error text.

    A call refused for a quota is followed by a wait of QUOTA_WAIT_S and does not count, up to QUOTA_WAITS times.
    When the vendor cannot be reached in the last of several attempts, the same wait follows, and one more attempt;
    without a connection, up to OFFLINE_WAITS times.
    Each failed attempt is added to `meta["errors"]` and `meta_path` is rewritten. EpisodeCapped and
    RunStopped propagate.
    """
    last = ""
    attempt, waits = 1, 0
    while attempt <= limit:
        try:
            return play(), ""
        except EpisodeCapped, RunStopped:
            raise
        except Exception as e:
            last = redact(f"{type(e).__name__}: {e}")
            meta["errors"].append({"episode_id": eid, "attempt": attempt, "error": last})
            meta_path.write_text(json.dumps(meta, indent=2) + "\n")
            log.warning("episode %s attempt %d failed: %s", eid, attempt, last)
            outage = 1 < attempt == limit and _out_of_reach(e)
            if (_over_quota(e) or outage) and waits < (OFFLINE_WAITS if _offline(e) else QUOTA_WAITS):
                waits += 1
                why = "the vendor cannot be reached" if outage else "the quota is used up"
                log.warning("episode %s: %s, waiting %d s", eid, why, QUOTA_WAIT_S)
                time.sleep(QUOTA_WAIT_S)
            else:
                attempt += 1
    return None, last


def _no_policy(delivery: Delivery, tools: Tools) -> SessionResult:
    """Policy of an external episode. Never called; raises AssertionError if it is."""
    raise AssertionError("an external episode runs no policy")


def _write_summary(out: Path, run_id: str, handler: str) -> None:
    """Write `summary.json` in `out`: per-task means of S, D, A and L over rows without an error, every row with
    S == 0 under `failed`, and the exit code. `handler` is the recorded URL.

    Raises OSError or ValueError when `episodes.jsonl` cannot be read, KeyError for a row missing a field.
    """
    rows = read_episodes(out)
    by_task: dict[str, dict[str, float]] = {}
    for task in dict.fromkeys(r["task"] for r in rows if not r["error"]):
        mine = [r for r in rows if r["task"] == task and not r["error"]]
        by_task[task] = {k: sum(r[k] for r in mine) / len(mine) for k in ("S", "D", "A", "L")}
    failed = [{k: r[k] for k in ("episode_id", "task", "instance", "S", "D", "A", "L")} for r in rows if r["S"] == 0]
    summary = {
        "run_id": run_id,
        "handler": handler,
        "episodes": len(rows),
        "by_task": by_task,
        "failed": failed,
        "exit": exit_code(rows),
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")


def _write_table(out: Path, meta: dict) -> None:
    (out / "table.md").write_text(render(read_episodes(out), meta["errors"]), encoding="utf-8")


class _Plan(NamedTuple):
    """The resolved run: everything `run` needs before it creates anything."""

    run_id: str
    names: list[str]
    repeats: int
    checked: str
    slots: list[Slot]
    prices: dict[str, money.Price]
    errors: list


@dataclass
class _Grid:
    """What every episode of one run shares."""

    cfg: runconfig.RunConfig
    out: Path
    env: Env
    prices: dict[str, money.Price]
    built: dict[str, Model]
    budget: money.Budget | None
    make_policy: Callable | None
    source_errors: set[str]
    meta: dict
    meta_path: Path


def _resolve(cfg: runconfig.RunConfig, run_id: str | None) -> _Plan:
    """Validate `cfg` and return what to run.

    A replay takes its grid from the recording; a handler URL is checked for reachability.
    """
    prices: dict[str, money.Price] = {}
    errors: list = []
    if cfg.replay is not None:
        rows, source, known = runconfig.load_replay(cfg)
        errors = list(source.get("errors", []))
        run_id, names, repeats, checked = (
            source["run_id"],
            list(source["models"]),
            source["repeats"],
            source["prices_checked"],
        )
        slots = [Slot(r["model"], known[r["task"]], r["instance"], r["arm"], r["repeat"], r) for r in rows]
    else:
        selected, prices, checked = runconfig.validate(cfg)
        run_id = run_id or new_run_id()
        names, repeats = list(cfg.models), cfg.repeats
        if cfg.script is not None:
            names = [runconfig.SCRIPTS[cfg.script][1]]
        if cfg.handler_url is not None:
            names = [EXTERNAL]
            handlers.preflight(cfg.handler_url)
        slots = _slots(cfg, selected, names)
    assert run_id is not None
    return _Plan(run_id, names, repeats, checked, slots, prices, errors)


def _open(cfg: runconfig.RunConfig, plan: _Plan) -> _Grid:
    """Build the models, the budget and the results directory with its first files."""
    out = cfg.out
    budget = (
        money.Budget(SPEND_PATH, plan.run_id, project=money.PROJECT_CAP, run=money.RUN_CAP, episode=money.EPISODE_CAP)
        if cfg.models
        else None
    )
    built: dict[str, Model] = {}
    for m in cfg.models:
        built[m] = cfg.model_factory(m) if cfg.model_factory else runconfig.adapter(m, plan.prices[m])
    make_policy = runconfig.SCRIPTS[cfg.script][0] if cfg.script is not None else None
    db.rebuild_template()
    out.mkdir(parents=True, exist_ok=True)
    meta = {
        "run_id": plan.run_id,
        "command": command_line(cfg),
        "started_at": record.utc_now(),
        "git_commit": git_commit(),
        "models": plan.names,
        "repeats": plan.repeats,
        "seed": 0,
        "prices_checked": plan.checked,
        "errors": list(plan.errors),
    }
    if cfg.handler_url is not None:
        meta["handler"] = handlers.recorded_url(cfg.handler_url)
    meta_path = out / "meta.json"
    meta_path.write_text(json.dumps(meta, indent=2) + "\n")
    (out / "episodes.jsonl").touch()
    (out / "ledgers").mkdir()
    env = Env(cfg.services if cfg.services is not None else default_services(), os.environ["REDELIVER_RUNNER_TOKEN"])

    source_errors = {e["episode_id"] for e in meta["errors"]}
    return _Grid(cfg, out, env, plan.prices, built, budget, make_policy, source_errors, meta, meta_path)


def _replayed(g: _Grid, slot: Slot, eid: str) -> EpisodeResult:
    """Play one episode from its recording; raise ReplayMismatch when it differs from the source row."""
    src = slot.src
    assert src is not None
    assert g.cfg.replay is not None
    inst = tasks.instantiate(slot.task, slot.n, eid)
    model = ReplayModel(g.cfg.replay / "transcripts", eid, slot.name)

    def replayed(request: dict) -> Turn:
        try:
            return model.complete(**request)
        except ReplayMismatch as e:
            if e.missing and src["capped"]:
                raise EpisodeCapped(str(e)) from e
            raise

    result = run_episode(
        inst,
        slot.arm,
        llm_policy(replayed, slot.task.kind, slot.arm),
        g.env,
        model=slot.name,
        repeat=slot.repeat,
    )
    cost = src["cost"]
    if result.capped != src["capped"]:
        raise ReplayMismatch(
            eid,
            -1,
            -1,
            missing=False,
            detail=f"capped is {result.capped} but the source row says {src['capped']}",
        )
    retried = eid in g.source_errors
    too_much = model.cost > cost if retried else model.cost != cost
    if too_much:
        raise ReplayMismatch(
            eid,
            -1,
            -1,
            missing=False,
            detail=f"the replay served lines costing {model.cost} but the source row says {cost}",
        )
    return dataclasses.replace(result, cost=cost)


def _play(g: _Grid, slot: Slot, eid: str) -> EpisodeResult:
    """Play one episode: from the recording, a model, an external handler or a script."""
    if slot.src is not None:
        return _replayed(g, slot, eid)
    inst = tasks.instantiate(slot.task, slot.n, eid)
    name, arm = slot.name, slot.arm
    if g.budget is not None:
        with Recorder(g.out / "transcripts" / f"{eid}.jsonl.gz") as recorder:
            complete = _complete(g.built[name], g.prices[name], g.budget, recorder, eid)
            result = run_episode(
                inst, arm, llm_policy(complete, slot.task.kind, arm), g.env, model=name, repeat=slot.repeat
            )
        return dataclasses.replace(result, cost=g.budget.episode_spent)
    if g.cfg.handler_url is not None:
        handlers.preflight(g.cfg.handler_url)
        return run_episode(
            inst,
            arm,
            _no_policy,
            g.env,
            model=name,
            repeat=slot.repeat,
            handler=handlers.http_handler(g.cfg.handler_url),
        )
    assert g.make_policy is not None
    return run_episode(inst, arm, g.make_policy(inst, arm), g.env, model=name, repeat=slot.repeat)


def _row(g: _Grid, slot: Slot, eid: str) -> tuple[dict, dict, str]:
    """Return the episode's `episodes.jsonl` row, its ledger and its last error text ("" when it ran).

    A source row with an error is returned as it is, with an empty ledger.
    """
    src = slot.src
    if src is not None and src["error"]:
        return src, {}, ""
    error = ""
    if src is not None:
        result = _play(g, slot, eid)
    else:
        if g.budget is not None:
            g.budget.start_episode(eid)
        result, error = _attempts(
            eid,
            lambda: _play(g, slot, eid),
            g.meta,
            g.meta_path,
            1 if g.cfg.handler_url is not None else MAX_ATTEMPTS,
        )
    if result is None:
        result = EpisodeResult(
            eid,
            slot.name,
            slot.arm,
            slot.task.id,
            slot.n,
            slot.repeat,
            S=0,
            D=0,
            A=0,
            L=0,
            cost=g.budget.episode_spent if g.budget else 0.0,
            capped=False,
            truncated=0,
            no_reply=0,
            sessions=0,
            failed=[],
            ledger={},
            error=error,
        )
    return {k: v for k, v in dataclasses.asdict(result).items() if k != "ledger"}, result.ledger, error


def run(cfg: runconfig.RunConfig, *, run_id: str | None = None) -> Path:
    """Run the episode grid, or replay a recorded run, and return the results directory.

    Raises Refused when the run will not start, PricesStale for a model run on a stale price file,
    HandlerUnreachable for an unreachable handler URL, and ValueError for a damaged spend file; all before
    anything is created. `episodes.jsonl` keeps every finished episode.

    An episode whose next call would pass its cap ends as capped and the grid goes on; the cap covers all
    attempts of the episode together, and the row's `cost` is everything spent on it.
    An exception in an episode is run again, up to MAX_ATTEMPTS in all (once for an external episode), each
    error going into `meta.json`; after the last failure the episode gets a row with `error` set.
    A vendor's refusal for a used-up quota makes the run wait first, and does not count as an attempt. A vendor that
    cannot be reached gets the same waits after the last attempt, for up to a day when there is no connection.
    An external run also writes `summary.json`, including when it aborts.
    After MAX_FAILED_IN_A_ROW such rows in a row the run writes `table.md` and raises RunAborted.
    RunStopped sets `meta["stopped"]` to the cap, writes `table.md` from the finished episodes and
    propagates; the episode in flight gets no row.
    A replay never re-runs an episode: it raises ReplayMismatch when a request differs from the recording,
    when the capped flag differs from the source row, or when the cost of the lines served differs from the
    source row (or exceeds it, for an episode that had an error), and any other exception at once.
    """
    plan = _resolve(cfg, run_id)
    g = _open(cfg, plan)
    episodes_path = g.out / "episodes.jsonl"
    failed_in_a_row = 0
    try:
        for slot in plan.slots:
            eid = runconfig.episode_id(plan.run_id, slot.name, slot.arm, slot.task.id, slot.n, slot.repeat)
            row, ledger, error = _row(g, slot, eid)
            (g.out / "ledgers" / f"{eid}.json").write_text(json.dumps(ledger, indent=2, sort_keys=True))
            _append(episodes_path, row)
            failed_in_a_row = failed_in_a_row + 1 if error else 0
            if failed_in_a_row == MAX_FAILED_IN_A_ROW:
                _write_table(g.out, g.meta)
                if cfg.handler_url is not None:
                    _write_summary(g.out, plan.run_id, g.meta["handler"])
                raise RunAborted(error)
    except RunStopped as e:
        g.meta["stopped"] = e.cap
        g.meta_path.write_text(json.dumps(g.meta, indent=2) + "\n")
        _write_table(g.out, g.meta)
        raise
    _write_table(g.out, g.meta)
    if cfg.handler_url is not None:
        _write_summary(g.out, plan.run_id, g.meta["handler"])
    return g.out
