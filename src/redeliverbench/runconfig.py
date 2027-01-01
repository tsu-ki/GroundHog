"""What a run is asked to do: the configuration and its refusals."""

import math
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from redeliverbench import money, scripts, tasks
from redeliverbench.episode import EXTERNAL
from redeliverbench.models.anthropic import AnthropicModel
from redeliverbench.models.base import Model
from redeliverbench.models.chat import VENDORS as CHAT_VENDORS
from redeliverbench.models.chat import ChatModel
from redeliverbench.models.cli import COMMANDS as CLI_VENDORS
from redeliverbench.models.cli import CliModel
from redeliverbench.models.gemini import GeminiModel
from redeliverbench.models.openai import OpenAIModel
from redeliverbench.models.xai import XaiModel
from redeliverbench.record import read_meta
from redeliverbench.table import read_episodes

PRICES_PATH = Path("prices.toml")
TASKS_DIR = Path("tasks")
ADAPTERS: dict[str, Callable[[str], Model]] = {
    "anthropic": AnthropicModel,
    "openai": OpenAIModel,
    "google": GeminiModel,
    "xai": XaiModel,
    **{vendor: partial(ChatModel, vendor) for vendor in CHAT_VENDORS},
    **{vendor: partial(CliModel, vendor) for vendor in CLI_VENDORS},
}


def adapter(name: str, price: money.Price) -> Model:
    """Build the adapter for the model `name`. On OpenRouter it accepts only providers within `price`."""
    if price.vendor == "openrouter":
        # The providers of one model differ in price, and the budget counts with the listed one.
        return ChatModel(price.vendor, name, (price.input_per_mtok, price.output_per_mtok))
    return ADAPTERS[price.vendor](name)


SCRIPTS = {"oracle": (scripts.oracle_script, "oracle_script"), "blind": (scripts.blind_script, "blind_script")}
_ROW_KEYS = ("episode_id", "model", "arm", "task", "instance", "repeat", "capped", "error", "cost")


def episode_id(run_id: str, name: str, arm: str, task_id: str, n: int, repeat: int) -> str:
    return sha256(f"{run_id}/{name}/{arm}/{task_id}/{n}/{repeat}".encode()).hexdigest()[:12]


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


def check_out(out: Path) -> None:
    if out.exists() and not (out.is_dir() and not any(out.iterdir())):
        raise Refused(f"{out} exists and is not an empty directory")


def load_replay(cfg: RunConfig) -> tuple[list[dict], dict, dict[str, tasks.Task]]:  # noqa: C901  a flat list of independent refusals
    """Return the source run's episode rows, its meta and the tasks by id, or raise Refused."""
    if cfg.models or cfg.script is not None or cfg.handler_url is not None or cfg.tasks or cfg.arms is not None:
        raise Refused(
            "a replay takes its models, tasks and arms from the recording; give none of them, a script or a handler URL"
        )
    assert cfg.replay is not None
    check_out(cfg.out)
    src = cfg.replay
    for name in ("meta.json", "episodes.jsonl"):
        if not (src / name).exists():
            raise Refused(f"{src} has no {name}")
    if not os.environ.get("REDELIVER_RUNNER_TOKEN"):
        raise Refused("REDELIVER_RUNNER_TOKEN is not set")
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
            eid = episode_id(meta["run_id"], r["model"], r["arm"], r["task"], r["instance"], r["repeat"])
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
    """Raise Refused unless `url` is an http or https URL with a host and a valid port.

    The message never holds the URL.
    """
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


def validate(cfg: RunConfig) -> tuple[list[tasks.Task], dict[str, money.Price], str]:  # noqa: C901  a flat list of independent refusals
    """Return the selected tasks, the prices of a model run and the price file's date, or raise Refused.

    PricesStale propagates for a model run on a stale price file.
    """
    check_out(cfg.out)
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
    if not os.environ.get("REDELIVER_RUNNER_TOKEN"):
        raise Refused("REDELIVER_RUNNER_TOKEN is not set")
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
