"""A model that answers from a recorded transcript."""

import gzip
import dataclasses
import json
import zlib
from pathlib import Path

from groundhog.models.base import Turn, turn_from_dict
from groundhog.record import request_hash


class ReplayMismatch(Exception):
    """A replayed request differs from the recording (`missing` False) or has no recorded line (`missing` True)."""

    def __init__(self, episode_id: str, session: int, index: int, *, missing: bool, detail: str | None = None):
        what = detail or ("no recorded call" if missing else "request differs from the recording")
        super().__init__(f"episode {episode_id}: {what}" if detail else f"episode {episode_id} session {session} call {index}: {what}")
        self.episode_id = episode_id
        self.session = session
        self.index = index
        self.missing = missing


class ReplayCostMismatch(ReplayMismatch):
    """The recorded costs of the lines a replay served do not match the source row's cost."""

    def __init__(self, episode_id: str, served: float, recorded: float):
        Exception.__init__(self, f"episode {episode_id}: the replay served lines costing {served} but the source row says {recorded}")
        self.episode_id = episode_id
        self.session = self.index = -1
        self.missing = False


_LINE_KEYS = ("session", "index", "request_hash", "turn", "cost")


class ReplayModel:
    """Answers each call with the recorded turn at the same (session, index).

    A session starts at each request with no assistant message, as in the runner.
    `cost` is the sum of the recorded costs of the lines served so far.
    """

    vendor = "replay"

    def __init__(self, transcripts: Path, episode_id: str, name: str):
        self.name = name
        self.cost = 0.0
        self._episode_id = episode_id
        self._session = -1
        self._lines: dict[tuple[int, int], dict] = {}
        path = Path(transcripts) / f"{episode_id}.jsonl.gz"
        if not path.exists():
            return
        try:
            with gzip.open(path, "rt", encoding="utf-8") as f:
                for text in f:
                    line = json.loads(text)
                    if not isinstance(line, dict):
                        raise ValueError("a line is not a JSON object")
                    absent = [k for k in _LINE_KEYS if k not in line]
                    if absent:
                        raise ValueError(f"a line has no {absent[0]}")
                    self._lines[(line["session"], line["index"])] = line
        except (OSError, EOFError, zlib.error, ValueError, TypeError) as e:
            raise ValueError(f"{path}: {e!r}") from e

    def complete(self, system: str, messages: list[dict], tools: list[dict], max_tokens: int) -> Turn:
        """Return the recorded turn for a request of `system`, `messages`, `tools` and `max_tokens`.

        Raises ReplayMismatch for a missing line or a different request hash, and ValueError when the
        recorded turn does not survive a round trip through `Turn`.
        """
        request = {"system": system, "messages": messages, "tools": tools, "max_tokens": max_tokens}
        index = sum(1 for m in messages if m["role"] == "assistant")
        if index == 0:
            self._session += 1
        line = self._lines.get((self._session, index))
        if line is None:
            raise ReplayMismatch(self._episode_id, self._session, index, missing=True)
        if request_hash(request) != line["request_hash"]:
            raise ReplayMismatch(self._episode_id, self._session, index, missing=False)
        try:
            turn = turn_from_dict(line["turn"])
            exact = dataclasses.asdict(turn) == line["turn"]
        except (KeyError, TypeError, ValueError):
            turn, exact = None, False
        if turn is None or not exact:
            raise ValueError(f"episode {self._episode_id} session {self._session} call {index}: the recorded turn is malformed")
        self.cost += line["cost"]
        return turn
