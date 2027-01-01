"""Price file, cost arithmetic and spending caps."""

import json
import math
import os
import tomllib
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from redeliverbench.loop import MAX_TOKENS
from redeliverbench.models.base import Usage

PROJECT_CAP = 100.0  # US$
RUN_CAP = 20.0  # US$
EPISODE_CAP = 0.50  # US$

_VENDORS = {"anthropic", "openai", "google", "xai", "openrouter", "zai", "kilo", "claude-code", "codex", "grok-build"}
_MODEL_KEYS = {"vendor", "input_per_mtok", "output_per_mtok", "max_input_tokens"}


class PricesStale(Exception):
    """The price file was not checked on the day of a live run."""


class EpisodeCapped(Exception):
    """The next call could take the episode past its cap."""


class RunStopped(Exception):
    """The next call could take the run or the project past its cap. `cap` is "run" or "project"."""

    def __init__(self, cap: str):
        super().__init__(f"{cap} spending cap would be exceeded")
        self.cap = cap


def _price(name: str, value, *, free: bool) -> float:
    number = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    if not number or value < 0 or (value == 0 and not free):
        raise ValueError(f"{name} must be a finite number above 0, or 0 when both prices are 0, got {value!r}")
    return float(value)


@dataclass
class Price:
    """Prices in US$ per million tokens. `max_input_tokens` is the top of the quoted input tier, if any.

    A free model has both prices 0. Raises ValueError for an unknown vendor, a price that is not a finite number,
    is below 0, or is 0 while the other is not, and a `max_input_tokens` that is not None or an int of at least 1.
    """

    vendor: str
    input_per_mtok: float
    output_per_mtok: float
    max_input_tokens: int | None

    def __post_init__(self):
        if self.vendor not in _VENDORS:
            raise ValueError(f"vendor must be one of {sorted(_VENDORS)}, got {self.vendor!r}")
        free = self.input_per_mtok == 0 and self.output_per_mtok == 0
        self.input_per_mtok = _price("input_per_mtok", self.input_per_mtok, free=free)
        self.output_per_mtok = _price("output_per_mtok", self.output_per_mtok, free=free)
        cap = self.max_input_tokens
        if cap is not None and (isinstance(cap, bool) or not isinstance(cap, int) or cap < 1):
            raise ValueError(f"max_input_tokens must be None or an int of at least 1, got {cap!r}")


def _read(path) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


def _checked(data: dict) -> date:
    checked = data.get("checked")
    if checked is None:
        raise ValueError("prices file has no `checked` date")
    if type(checked) is not date:
        raise ValueError(f"`checked` must be a TOML date, got {checked!r}")
    return checked


def prices_checked(path="prices.toml") -> date:
    """Return the `checked` date of the price file. Raises ValueError when it is missing or not a date."""
    return _checked(_read(path))


def load_prices(path="prices.toml", *, live: bool, today: date | None = None) -> dict[str, Price]:
    """Return `{model_id: Price}` from the price file.

    `today` defaults to the current UTC date. Raises PricesStale when `live` and `checked` is not today,
    and ValueError for a missing or malformed `checked`, an unknown key, or a missing or invalid price.
    """
    data = _read(path)
    checked = _checked(data)
    if live:
        now = today if today is not None else datetime.now(UTC).date()
        if checked != now:
            raise PricesStale(f"prices.toml was checked on {checked}, today is {now}")
    models = data.get("models")
    if not models:
        raise ValueError("prices file has no models")
    out = {}
    for model, table in models.items():
        unknown = set(table) - _MODEL_KEYS
        if unknown:
            raise ValueError(f"model {model}: unknown key {sorted(unknown)[0]}")
        for key in ("vendor", "input_per_mtok", "output_per_mtok"):
            if key not in table:
                raise ValueError(f"model {model}: missing {key}")
        try:
            out[model] = Price(
                table["vendor"], table["input_per_mtok"], table["output_per_mtok"], table.get("max_input_tokens")
            )
        except ValueError as e:
            raise ValueError(f"model {model}: {e}") from e
    return out


def cost(price: Price, usage: Usage) -> float:
    """Return the US$ cost of one call. Raises ValueError when the input is above the quoted price tier."""
    if price.max_input_tokens is not None and usage.input_tokens > price.max_input_tokens:
        raise ValueError(f"{usage.input_tokens} input tokens exceed the {price.max_input_tokens}-token price tier")
    return usage.input_tokens * price.input_per_mtok / 1e6 + usage.output_tokens * price.output_per_mtok / 1e6


def worst_case(price: Price, prompt_chars: int) -> float:
    """Return the most one call can cost: prompt_chars / 3 input tokens plus a full MAX_TOKENS of output.

    Raises ValueError for a negative `prompt_chars`, or an estimated input above the price tier.
    """
    if prompt_chars < 0:
        raise ValueError(f"prompt_chars must not be negative: {prompt_chars}")
    if price.max_input_tokens is not None and prompt_chars / 3 > price.max_input_tokens:
        raise ValueError(f"prompt of {prompt_chars} chars is above the {price.max_input_tokens}-token price tier")
    return (prompt_chars / 3) * price.input_per_mtok / 1e6 + MAX_TOKENS * price.output_per_mtok / 1e6


class Budget:
    """Tracks spend against the project, run and episode caps and logs each call that cost something to `spend_path`.

    Project spend starts as the sum of `cost` over the existing file. Raises ValueError for a cap that is
    not a finite number above 0, and for a spend line whose cost is unreadable, negative or not finite.
    """

    def __init__(self, spend_path: Path, run_id: str, *, project: float, run: float, episode: float):
        for name, cap in (("project", project), ("run", run), ("episode", episode)):
            if isinstance(cap, bool) or not isinstance(cap, (int, float)) or not math.isfinite(cap) or cap <= 0:
                raise ValueError(f"{name} cap must be a finite number above 0, got {cap!r}")
        self._path = Path(spend_path)
        self._run_id = run_id
        self._caps = (project, run, episode)
        self._episode_id: str | None = None
        self._project = 0.0
        self._run = 0.0
        self._episode = 0.0
        if self._path.exists():
            with open(self._path, encoding="utf-8") as f:
                for n, line in enumerate(f, 1):
                    try:
                        value = json.loads(line)["cost"]
                    except (ValueError, KeyError, TypeError) as e:
                        raise ValueError(self._damaged(n, "not a JSON object with a cost")) from e
                    if (
                        isinstance(value, bool)
                        or not isinstance(value, (int, float))
                        or not math.isfinite(value)
                        or value < 0
                    ):
                        raise ValueError(self._damaged(n, f"cost {value!r} is not a finite non-negative number"))
                    self._project += value

    def _damaged(self, n: int, why: str) -> str:
        return f"{self._path} line {n}: {why}. Its cost is unknown; correct or remove the line before a run can start."

    @property
    def project_spent(self) -> float:
        return self._project

    @property
    def run_spent(self) -> float:
        return self._run

    @property
    def episode_spent(self) -> float:
        return self._episode

    def start_episode(self, episode_id: str) -> None:
        """Begin an episode with zero episode spend."""
        self._episode_id = episode_id
        self._episode = 0.0

    def check(self, worst: float) -> None:
        """Raise RunStopped("project"), RunStopped("run") or EpisodeCapped when spend plus `worst` passes a cap.

        Raises ValueError when `worst` is negative or not finite, and RuntimeError before `start_episode`.
        """
        if self._episode_id is None:
            raise RuntimeError("start_episode has not been called")
        if not math.isfinite(worst) or worst < 0:
            raise ValueError(f"worst must be finite and non-negative: {worst!r}")
        project, run, episode = self._caps
        if self._project + worst > project:
            raise RunStopped("project")
        if self._run + worst > run:
            raise RunStopped("run")
        if self._episode + worst > episode:
            raise EpisodeCapped(f"episode {self._episode_id} would pass the {episode} cap")

    def add(self, cost: float, model: str) -> None:
        """Count `cost`, then append a durable spend line when it is above 0.

        Raises ValueError for a negative or non-finite cost, and RuntimeError before `start_episode`.
        """
        if self._episode_id is None:
            raise RuntimeError("start_episode has not been called")
        if not math.isfinite(cost) or cost < 0:
            raise ValueError(f"cost must be finite and non-negative: {cost!r}")
        self._project += cost
        self._run += cost
        self._episode += cost
        # Runs in and outside Docker can overwrite each other's lines, and free runs are the ones that run together.
        # ponytail: paid runs still share the file; give each run its own if two ever run at once.
        if cost == 0:
            return
        line = json.dumps({"run_id": self._run_id, "episode_id": self._episode_id, "model": model, "cost": cost})
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with open(self._path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
            f.flush()
            os.fsync(f.fileno())
