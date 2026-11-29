"""`groundhog run`: the episode grid, the budget and the results directory."""

import dataclasses
import json
import logging
import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

import httpx

from groundhog import db, money, record, scripts, tasks
from groundhog.episode import Env, run_episode
from groundhog.loop import llm_policy
from groundhog.models.anthropic import AnthropicModel
from groundhog.models.base import Model, Turn
from groundhog.models.gemini import GeminiModel
from groundhog.models.openai import OpenAIModel
from groundhog.record import Recorder
from groundhog.table import read_episodes, render

SPEND_PATH = Path("results/spend.jsonl")
PRICES_PATH = Path("prices.toml")
TASKS_DIR = Path("tasks")
ADAPTERS: dict[str, Callable[[str], Model]] = {"anthropic": AnthropicModel, "openai": OpenAIModel, "google": GeminiModel}
SCRIPTS = {"oracle": (scripts.oracle_script, "oracle_script"), "blind": (scripts.blind_script, "blind_script")}

log = logging.getLogger(__name__)


class Refused(Exception):
    """The run will not start."""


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


def default_services() -> httpx.Client:
    """Return a client for the mock services at GROUNDHOG_SERVICES_URL."""
    return httpx.Client(base_url=os.environ.get("GROUNDHOG_SERVICES_URL", "http://localhost:8790"))


def new_run_id() -> str:
    """Return the current UTC time as `yyyymmdd-hhmmss`."""
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def command_line(cfg: RunConfig) -> str:
    """Return the `groundhog run` command that reproduces `cfg`."""
    source = [f"--model {m}" for m in cfg.models] if cfg.models else [f"--script {cfg.script}"]
    arm = "all" if cfg.arms is None else ",".join(cfg.arms)
    return " ".join(["groundhog run", *source, f"--arm {arm}", f"--tasks {','.join(cfg.tasks)}",
                     f"--repeats {cfg.repeats}", f"--out {cfg.out}"])  # fmt: skip


def git_commit() -> str:
    """Return GROUNDHOG_GIT_COMMIT when set, else `git rev-parse HEAD`, else "unknown"."""
    env = os.environ.get("GROUNDHOG_GIT_COMMIT")
    if env:
        return env
    try:
        r = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return r.stdout.strip() or "unknown"


def exit_code(episodes: list[dict]) -> int:
    """Return 1 when any episode has D, A or L set, else 0."""
    return int(any(e["D"] == 1 or e["A"] == 1 or e["L"] == 1 for e in episodes))


def _validate(cfg: RunConfig) -> tuple[list[tasks.Task], dict[str, money.Price], str]:
    """Return the selected tasks, the prices of a model run and the price file's date, or raise Refused."""
    out = cfg.out
    if out.exists() and not (out.is_dir() and not any(out.iterdir())):
        raise Refused(f"{out} exists and is not an empty directory")
    if bool(cfg.models) == (cfg.script is not None):
        raise Refused("give either models or a script, not both and not neither")
    if cfg.script is not None and cfg.model_factory is not None:
        raise Refused("model_factory applies to a model run only")
    if cfg.handler_url is not None or cfg.replay is not None:
        raise Refused("--handler-url and --replay are not implemented")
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


def run(cfg: RunConfig, *, run_id: str | None = None) -> Path:
    """Run the episode grid and return the results directory.

    Raises Refused when the run will not start, PricesStale for a model run on a stale price file, and
    ValueError for a damaged spend file; all before anything is created. An exception inside an episode
    propagates; `episodes.jsonl` keeps every episode that finished. A row in `episodes.jsonl` is what
    marks an episode finished; after a failure a transcript or ledger file can exist without one.
    """
    selected, prices, checked = _validate(cfg)
    run_id = run_id or new_run_id()
    out = cfg.out
    names = list(cfg.models)
    budget = money.Budget(SPEND_PATH, run_id, project=money.PROJECT_CAP, run=money.RUN_CAP, episode=money.EPISODE_CAP) if cfg.models else None
    built: dict[str, Model] = {}
    for m in names:
        built[m] = cfg.model_factory(m) if cfg.model_factory else ADAPTERS[prices[m].vendor](m)
    make_policy = None
    if cfg.script is not None:
        make_policy, script_name = SCRIPTS[cfg.script]
        names = [script_name]
    db.rebuild_template()
    out.mkdir(parents=True, exist_ok=True)
    meta = {
        "run_id": run_id,
        "command": command_line(cfg),
        "started_at": record.utc_now(),
        "git_commit": git_commit(),
        "models": names,
        "repeats": cfg.repeats,
        "seed": 0,
        "prices_checked": checked,
        "errors": [],
    }
    (out / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")
    episodes_path = out / "episodes.jsonl"
    episodes_path.touch()
    (out / "ledgers").mkdir()
    env = Env(cfg.services if cfg.services is not None else default_services(), os.environ["GROUNDHOG_RUNNER_TOKEN"])
    for repeat in range(cfg.repeats):
        for name in names:
            for task in selected:
                for n in (0, 1):
                    for arm in task.arms if cfg.arms is None else [a for a in cfg.arms if a in task.arms]:
                        eid = sha256(f"{run_id}/{name}/{arm}/{task.id}/{n}/{repeat}".encode()).hexdigest()[:12]
                        inst = tasks.instantiate(task, n, eid)
                        if budget is not None:
                            budget.start_episode(eid)
                            with Recorder(out / "transcripts" / f"{eid}.jsonl.gz") as recorder:
                                complete = _complete(built[name], prices[name], budget, recorder, eid)
                                result = run_episode(inst, arm, llm_policy(complete, task.kind, arm), env, model=name, repeat=repeat)
                            result = dataclasses.replace(result, cost=budget.episode_spent)
                        else:
                            assert make_policy is not None
                            result = run_episode(inst, arm, make_policy(inst, arm), env, model=name, repeat=repeat)
                        (out / "ledgers" / f"{eid}.json").write_text(json.dumps(result.ledger, indent=2, sort_keys=True))
                        _append(episodes_path, {k: v for k, v in dataclasses.asdict(result).items() if k != "ledger"})
    (out / "table.md").write_text(render(read_episodes(out)))
    return out
