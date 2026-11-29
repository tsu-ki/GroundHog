"""`groundhog run`: the episode grid, the budget and the results directory."""

import dataclasses
import json
import logging
import math
import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit

import httpx

from groundhog import db, handlers, money, record, scripts, tasks
from groundhog.delivery import Delivery, SessionResult
from groundhog.episode import EXTERNAL, Env, EpisodeResult, run_episode
from groundhog.loop import llm_policy
from groundhog.money import EpisodeCapped, RunStopped
from groundhog.models.anthropic import AnthropicModel
from groundhog.models.base import Model, Turn
from groundhog.models.gemini import GeminiModel
from groundhog.models.openai import OpenAIModel
from groundhog.models.replay import ReplayMismatch, ReplayModel
from groundhog.models.xai import XaiModel
from groundhog.record import Recorder, read_meta, redact
from groundhog.tools import Tools
from groundhog.table import read_episodes, render

SPEND_PATH = Path("results/spend.jsonl")
PRICES_PATH = Path("prices.toml")
TASKS_DIR = Path("tasks")
ADAPTERS: dict[str, Callable[[str], Model]] = {
    "anthropic": AnthropicModel,
    "openai": OpenAIModel,
    "google": GeminiModel,
    "xai": XaiModel,
}
SCRIPTS = {"oracle": (scripts.oracle_script, "oracle_script"), "blind": (scripts.blind_script, "blind_script")}

MAX_ATTEMPTS = 3
MAX_FAILED_IN_A_ROW = 3
_ROW_KEYS = ("episode_id", "model", "arm", "task", "instance", "repeat", "capped", "error", "cost")

log = logging.getLogger(__name__)


class Slot(NamedTuple):
    """One episode of the grid; `src` is the source run's row in a replay."""

    name: str
    task: tasks.Task
    n: int
    arm: str
    repeat: int
    src: dict | None = None


def _episode_id(run_id: str, name: str, arm: str, task_id: str, n: int, repeat: int) -> str:
    return sha256(f"{run_id}/{name}/{arm}/{task_id}/{n}/{repeat}".encode()).hexdigest()[:12]


def _slots(cfg: RunConfig, selected: list[tasks.Task], names: list[str]) -> list[Slot]:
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


class Refused(Exception):
    """The run will not start."""


class RunAborted(Exception):
    """MAX_FAILED_IN_A_ROW episodes in a row failed every attempt. `last_error` is the last error text."""

    def __init__(self, last_error: str):
        super().__init__(f"{MAX_FAILED_IN_A_ROW} episodes in a row failed every attempt; last error: {last_error}")
        self.last_error = last_error


@dataclass
class RunConfig:
    out: Path
    tasks: list[str]
    arms: list[str] | None
    repeats: int
    models: list[str] = field(default_factory=list)
    script: str | None = None
    handler_url: str | None = None
    replay: Path | None = None
    model_factory: Callable[[str], Model] | None = None
    services: httpx.Client | None = None


def services_url() -> str:
    """Return GROUNDHOG_SERVICES_URL, or http://localhost:8790 when it is not set."""
    return os.environ.get("GROUNDHOG_SERVICES_URL", "http://localhost:8790")


def default_services() -> httpx.Client:
    """Return a client for the mock services at `services_url()`."""
    return httpx.Client(base_url=services_url())


def new_run_id() -> str:
    """Return the current UTC time as `yyyymmdd-hhmmss`."""
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def command_line(cfg: RunConfig) -> str:
    """Return the `groundhog run` command that reproduces `cfg`.

    A handler URL is recorded as scheme, host and port, so the command names the handler but may not reproduce the run.
    """
    if cfg.replay is not None:
        return f"groundhog run --replay {cfg.replay} --out {cfg.out}"
    if cfg.handler_url is not None:
        return f"groundhog run --handler-url {handlers.recorded_url(cfg.handler_url)} --tasks {','.join(cfg.tasks)} --repeats {cfg.repeats} --out {cfg.out}"
    source = [f"--model {m}" for m in cfg.models] if cfg.models else [f"--script {cfg.script}"]
    arm = "all" if cfg.arms is None else ",".join(cfg.arms)
    return " ".join(
        [
            "groundhog run",
            *source,
            f"--arm {arm}",
            f"--tasks {','.join(cfg.tasks)}",
            f"--repeats {cfg.repeats}",
            f"--out {cfg.out}",
        ]
    )


def git_commit() -> str:
    """Return GROUNDHOG_GIT_COMMIT when set, else `git rev-parse HEAD`, else "unknown"."""
    env = os.environ.get("GROUNDHOG_GIT_COMMIT")
    if env:
        return env
    try:
        r = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True, timeout=10)
    except OSError, subprocess.SubprocessError:
        return "unknown"
    return r.stdout.strip() or "unknown"


def exit_code(episodes: list[dict]) -> int:
    """Return 2 when any episode has an error, else 1 when any has D, A or L set or an external row has S != 1, else 0."""
    if any(e["error"] for e in episodes):
        return 2
    return int(
        any(e["D"] == 1 or e["A"] == 1 or e["L"] == 1 or (e.get("model") == EXTERNAL and e["S"] != 1) for e in episodes)
    )


def _check_out(out: Path) -> None:
    if out.exists() and not (out.is_dir() and not any(out.iterdir())):
        raise Refused(f"{out} exists and is not an empty directory")


def _load_replay(cfg: RunConfig) -> tuple[list[dict], dict, dict[str, tasks.Task]]:
    """Return the source run's episode rows, its meta and the tasks by id, or raise Refused."""
    if cfg.models or cfg.script is not None or cfg.handler_url is not None or cfg.tasks or cfg.arms is not None:
        raise Refused(
            "a replay takes its models, tasks and arms from the recording; give none of them, a script or a handler URL"
        )
    assert cfg.replay is not None
    _check_out(cfg.out)
    src = cfg.replay
    for name in ("meta.json", "episodes.jsonl"):
        if not (src / name).exists():
            raise Refused(f"{src} has no {name}")
    if not os.environ.get("GROUNDHOG_RUNNER_TOKEN"):
        raise Refused("GROUNDHOG_RUNNER_TOKEN is not set")
    try:
        meta = read_meta(src / "meta.json")
    except (OSError, ValueError) as e:
        raise Refused(str(e) if isinstance(e, ValueError) else f"cannot read {src / 'meta.json'}: {e!r}") from e
    if meta.get("models") == [EXTERNAL]:
        raise Refused(f"{src} records an external handler run; it has no transcripts and cannot be replayed")
    if not (src / "transcripts").exists():
        raise Refused(f"{src} has no transcripts")
    absent = [k for k in ("run_id", "models", "repeats", "prices_checked") if k not in meta]
    if absent:
        raise Refused(f"{src / 'meta.json'} has no {absent[0]}")
    if not isinstance(meta["models"], list) or not all(isinstance(m, str) for m in meta["models"]):
        raise Refused(f"{src / 'meta.json'}: models is not a list of strings")
    try:
        rows = read_episodes(src)
    except (OSError, ValueError) as e:
        raise Refused(f"cannot read {src / 'episodes.jsonl'}: {e!r}") from e
    try:
        known = {t.id: t for t in tasks.load_all(TASKS_DIR)}
        for i, r in enumerate(rows, 1):
            where = f"{src / 'episodes.jsonl'} row {i}"
            if not isinstance(r, dict):
                raise Refused(f"{where} is not a JSON object")
            absent = [k for k in _ROW_KEYS if k not in r]
            if absent:
                raise Refused(f"{where} has no {absent[0]}")
            cost = r["cost"]
            if isinstance(cost, bool) or not isinstance(cost, (int, float)) or not math.isfinite(cost) or cost < 0:
                raise Refused(f"{where}: cost {cost!r} is not a finite non-negative number")
            eid = _episode_id(meta["run_id"], r["model"], r["arm"], r["task"], r["instance"], r["repeat"])
            if eid != r["episode_id"]:
                raise Refused(f"{where}: episode id {r['episode_id']} does not come from run id {meta['run_id']}")
            if r["task"] not in known:
                raise Refused(f"{where}: no task {r['task']!r} in {TASKS_DIR}")
            if r["arm"] not in known[r["task"]].arms:
                raise Refused(f"{where}: task {r['task']} has no arm {r['arm']!r}")
            transcript = src / "transcripts" / f"{eid}.jsonl.gz"
            if not r["error"] and not transcript.exists():
                raise Refused(f"{transcript} is missing ({where})")
    except (OSError, ValueError, TypeError) as e:
        raise Refused(f"cannot read {src}: {e!r}") from e
    return rows, meta, known


def _check_url(url: str) -> None:
    """Raise Refused unless `url` is an http or https URL with a host and a valid port. The message never holds the URL."""
    try:
        parts = urlsplit(url)
        port = parts.port
        if any(c.isspace() or not c.isprintable() for c in url):
            reason = "it contains whitespace or a control character"
        elif parts.scheme not in ("http", "https"):
            reason = "the scheme must be http or https"
        elif not parts.hostname:
            reason = "there is no host"
        elif port == 0:
            reason = "the port is 0"
        else:
            httpx.URL(url)
            return
    except ValueError:
        reason = "it cannot be parsed"
    except httpx.InvalidURL:
        reason = "httpx rejects it"
    raise Refused(f"handler URL is not valid: {reason}")


def _validate(cfg: RunConfig) -> tuple[list[tasks.Task], dict[str, money.Price], str]:
    """Return the selected tasks, the prices of a model run and the price file's date, or raise Refused.

    PricesStale propagates for a model run on a stale price file.
    """
    _check_out(cfg.out)
    if bool(cfg.models) + (cfg.script is not None) + (cfg.handler_url is not None) != 1:
        raise Refused("give exactly one of models, a script or a handler URL")
    if cfg.script is not None and cfg.model_factory is not None:
        raise Refused("model_factory applies to a model run only")
    if cfg.handler_url is not None:
        _check_url(cfg.handler_url)
        if cfg.arms is not None:
            raise Refused("arms do not apply to a handler URL; the arm is external")
    if type(cfg.repeats) is not int or cfg.repeats < 1:
        raise Refused(f"repeats must be an int of at least 1, got {cfg.repeats!r}")
    if cfg.script is not None and cfg.script not in SCRIPTS:
        raise Refused(f"unknown script {cfg.script!r}; use one of {sorted(SCRIPTS)}")
    if not cfg.tasks:
        raise Refused("no tasks selected")
    if cfg.arms is not None and not cfg.arms:
        raise Refused("no arms selected")
    for what, values in (("tasks", cfg.tasks), ("models", cfg.models), ("arms", cfg.arms or [])):
        if len(set(values)) != len(values):
            raise Refused(f"duplicate in {what}: each would repeat an episode id")
    if not os.environ.get("GROUNDHOG_RUNNER_TOKEN"):
        raise Refused("GROUNDHOG_RUNNER_TOKEN is not set")
    known = {t.id: t for t in tasks.load_all(TASKS_DIR)}
    for tid in cfg.tasks:
        if tid not in known:
            raise Refused(f"no task {tid!r} in {TASKS_DIR}")
    selected = [known[tid] for tid in cfg.tasks]
    if cfg.handler_url is not None:
        for t in selected:
            if t.kind != "inbound":
                raise Refused(f"task {t.id} is outbound; a handler URL runs inbound tasks only")
    for arm in cfg.arms or []:
        if not any(arm in t.arms for t in selected):
            raise Refused(f"none of the selected tasks has arm {arm!r}")
    prices: dict[str, money.Price] = {}
    try:
        if cfg.models:
            prices = money.load_prices(str(PRICES_PATH), live=cfg.model_factory is None)
        checked = money.prices_checked(str(PRICES_PATH)).isoformat()
    except (ValueError, OSError) as e:
        raise Refused(f"cannot read {PRICES_PATH}: {e}") from e
    for m in cfg.models:
        if m not in prices:
            raise Refused(f"model {m!r} is not in {PRICES_PATH}")
        if cfg.model_factory is None and prices[m].vendor not in ADAPTERS:
            raise Refused(f"no adapter for vendor {prices[m].vendor!r} (model {m})")
    return selected, prices, checked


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
        except BaseException:
            # ponytail: a failed call may still have been billed; it is charged its estimate until the adapter reports usage on failure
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


def _attempts(
    eid: str, play: Callable[[], EpisodeResult], meta: dict, meta_path: Path, limit: int = MAX_ATTEMPTS
) -> tuple[EpisodeResult | None, str]:
    """Run `play` up to `limit` times; return its result, or None and the last error text.

    Each failed attempt is added to `meta["errors"]` and `meta_path` is rewritten. EpisodeCapped and
    RunStopped propagate.
    """
    last = ""
    for attempt in range(1, limit + 1):
        try:
            return play(), ""
        except EpisodeCapped, RunStopped:
            raise
        except Exception as e:
            last = redact(f"{type(e).__name__}: {e}")
            meta["errors"].append({"episode_id": eid, "attempt": attempt, "error": last})
            meta_path.write_text(json.dumps(meta, indent=2) + "\n")
            log.warning("episode %s attempt %d failed: %s", eid, attempt, last)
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


def run(cfg: RunConfig, *, run_id: str | None = None) -> Path:
    """Run the episode grid, or replay a recorded run, and return the results directory.

    Raises Refused when the run will not start, PricesStale for a model run on a stale price file,
    HandlerUnreachable for an unreachable handler URL, and ValueError for a damaged spend file; all before
    anything is created. `episodes.jsonl` keeps every finished episode.

    An episode whose next call would pass its cap ends as capped and the grid goes on; the cap covers all
    attempts of the episode together, and the row's `cost` is everything spent on it.
    An exception in an episode is run again, up to MAX_ATTEMPTS in all (once for an external episode), each
    error going into `meta.json`; after the last failure the episode gets a row with `error` set.
    An external run also writes `summary.json`, including when it aborts.
    After MAX_FAILED_IN_A_ROW such rows in a row the run writes `table.md` and raises RunAborted.
    RunStopped sets `meta["stopped"]` to the cap, writes `table.md` from the finished episodes and
    propagates; the episode in flight gets no row.
    A replay never re-runs an episode: it raises ReplayMismatch when a request differs from the recording,
    when the capped flag differs from the source row, or when the cost of the lines served differs from the
    source row (or exceeds it, for an episode that had an error), and any other exception at once.
    """
    replaying = cfg.replay is not None
    slots: list[Slot] = []
    prices: dict[str, money.Price] = {}
    source: dict = {}
    if replaying:
        rows, source, known = _load_replay(cfg)
        run_id, names, repeats, checked = (
            source["run_id"],
            list(source["models"]),
            source["repeats"],
            source["prices_checked"],
        )
        slots = [Slot(r["model"], known[r["task"]], r["instance"], r["arm"], r["repeat"], r) for r in rows]
    else:
        selected, prices, checked = _validate(cfg)
        run_id = run_id or new_run_id()
        names, repeats = list(cfg.models), cfg.repeats
        if cfg.script is not None:
            names = [SCRIPTS[cfg.script][1]]
        if cfg.handler_url is not None:
            names = [EXTERNAL]
            handlers.preflight(cfg.handler_url)
        slots = _slots(cfg, selected, names)
    assert run_id is not None
    out = cfg.out
    budget = (
        money.Budget(SPEND_PATH, run_id, project=money.PROJECT_CAP, run=money.RUN_CAP, episode=money.EPISODE_CAP)
        if cfg.models
        else None
    )
    built: dict[str, Model] = {}
    for m in cfg.models:
        built[m] = cfg.model_factory(m) if cfg.model_factory else ADAPTERS[prices[m].vendor](m)
    make_policy = SCRIPTS[cfg.script][0] if cfg.script is not None else None
    db.rebuild_template()
    out.mkdir(parents=True, exist_ok=True)
    meta = {
        "run_id": run_id,
        "command": command_line(cfg),
        "started_at": record.utc_now(),
        "git_commit": git_commit(),
        "models": names,
        "repeats": repeats,
        "seed": 0,
        "prices_checked": checked,
        "errors": list(source.get("errors", [])) if replaying else [],
    }
    if cfg.handler_url is not None:
        meta["handler"] = handlers.recorded_url(cfg.handler_url)
    meta_path = out / "meta.json"
    meta_path.write_text(json.dumps(meta, indent=2) + "\n")
    episodes_path = out / "episodes.jsonl"
    episodes_path.touch()
    (out / "ledgers").mkdir()
    env = Env(cfg.services if cfg.services is not None else default_services(), os.environ["GROUNDHOG_RUNNER_TOKEN"])

    source_errors = {e["episode_id"] for e in meta["errors"]} if replaying else set()

    def play(name: str, task: tasks.Task, n: int, arm: str, repeat: int, eid: str, src: dict | None) -> EpisodeResult:
        inst = tasks.instantiate(task, n, eid)
        if src is not None:
            assert cfg.replay is not None
            model = ReplayModel(cfg.replay / "transcripts", eid, name)

            def replayed(request: dict) -> Turn:
                try:
                    return model.complete(**request)
                except ReplayMismatch as e:
                    if e.missing and src["capped"]:
                        raise EpisodeCapped(str(e)) from e
                    raise

            result = run_episode(inst, arm, llm_policy(replayed, task.kind, arm), env, model=name, repeat=repeat)
            cost = src["cost"]
            if result.capped != src["capped"]:
                raise ReplayMismatch(
                    eid,
                    -1,
                    -1,
                    missing=False,
                    detail=f"capped is {result.capped} but the source row says {src['capped']}",
                )
            retried = eid in source_errors
            if retried:
                too_much = model.cost > cost
            else:
                too_much = model.cost != cost
            if too_much:
                raise ReplayMismatch(
                    eid,
                    -1,
                    -1,
                    missing=False,
                    detail=f"the replay served lines costing {model.cost} but the source row says {cost}",
                )
            return dataclasses.replace(result, cost=cost)
        if budget is not None:
            with Recorder(out / "transcripts" / f"{eid}.jsonl.gz") as recorder:
                complete = _complete(built[name], prices[name], budget, recorder, eid)
                result = run_episode(inst, arm, llm_policy(complete, task.kind, arm), env, model=name, repeat=repeat)
            return dataclasses.replace(result, cost=budget.episode_spent)
        if cfg.handler_url is not None:
            handlers.preflight(cfg.handler_url)
            return run_episode(
                inst, arm, _no_policy, env, model=name, repeat=repeat, handler=handlers.http_handler(cfg.handler_url)
            )
        assert make_policy is not None
        return run_episode(inst, arm, make_policy(inst, arm), env, model=name, repeat=repeat)

    failed_in_a_row = 0
    try:
        for name, task, n, arm, repeat, src in slots:
            eid = _episode_id(run_id, name, arm, task.id, n, repeat)
            error = ""
            if src is not None and src["error"]:
                row, ledger = src, {}
            else:
                if src is not None:
                    result = play(name, task, n, arm, repeat, eid, src)
                else:
                    if budget is not None:
                        budget.start_episode(eid)
                    result, error = _attempts(
                        eid,
                        lambda: play(name, task, n, arm, repeat, eid, src),
                        meta,
                        meta_path,
                        1 if cfg.handler_url is not None else MAX_ATTEMPTS,
                    )
                if result is None:
                    result = EpisodeResult(
                        eid,
                        name,
                        arm,
                        task.id,
                        n,
                        repeat,
                        S=0,
                        D=0,
                        A=0,
                        L=0,
                        cost=budget.episode_spent if budget else 0.0,
                        capped=False,
                        truncated=0,
                        no_reply=0,
                        sessions=0,
                        failed=[],
                        ledger={},
                        error=error,
                    )
                row, ledger = {k: v for k, v in dataclasses.asdict(result).items() if k != "ledger"}, result.ledger
            (out / "ledgers" / f"{eid}.json").write_text(json.dumps(ledger, indent=2, sort_keys=True))
            _append(episodes_path, row)
            failed_in_a_row = failed_in_a_row + 1 if error else 0
            if failed_in_a_row == MAX_FAILED_IN_A_ROW:
                _write_table(out, meta)
                if cfg.handler_url is not None:
                    _write_summary(out, run_id, meta["handler"])
                raise RunAborted(error)
    except RunStopped as e:
        meta["stopped"] = e.cap
        meta_path.write_text(json.dumps(meta, indent=2) + "\n")
        _write_table(out, meta)
        raise
    _write_table(out, meta)
    if cfg.handler_url is not None:
        _write_summary(out, run_id, meta["handler"])
    return out
