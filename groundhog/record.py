"""Request hashing and the gzip JSONL transcript recorder."""

import dataclasses
import gzip
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from groundhog.models.base import Turn


def utc_now() -> str:
    """Return the current UTC time as ISO-8601 with microseconds and a trailing Z."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def request_hash(request: dict) -> str:
    """Return the sha256 hex digest of the request as sorted-key compact JSON."""
    return hashlib.sha256(json.dumps(request, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def redact(text: str) -> str:
    """Replace each API_KEY environment variable's value of 8 or more characters in `text` with `<NAME>`."""
    for name, value in os.environ.items():
        if name.endswith("API_KEY") and len(value) >= 8:
            text = text.replace(value, f"<{name}>")
    return text


class Recorder:
    """Writes one JSON line per model call to a gzip file."""

    def __init__(self, path: Path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._f = gzip.open(path, "wt", encoding="utf-8")

    def __enter__(self) -> "Recorder":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def write(
        self, episode_id: str, session: int, index: int, request: dict, turn: Turn, cost: float, *, started_at: str | None = None
    ) -> None:
        """Append one line and flush it.

        Raises ValueError when the recorder is closed, or when the line contains the value of an environment
        variable whose name ends in API_KEY. Raises TypeError or
        ValueError when the record cannot be serialised. Nothing is written in any of these cases.
        """
        if self._f.closed:
            raise ValueError("recorder is closed")
        ended_at = utc_now()
        line = json.dumps(
            {
                "episode_id": episode_id,
                "session": session,
                "index": index,
                "request": request,
                "request_hash": request_hash(request),
                "turn": dataclasses.asdict(turn),
                "usage": {"input_tokens": turn.usage.input_tokens, "output_tokens": turn.usage.output_tokens},
                "cost": cost,
                "model_id": turn.model_id,
                "started_at": ended_at if started_at is None else started_at,
                "ended_at": ended_at,
            }
        )
        for name, value in os.environ.items():
            if name.endswith("API_KEY") and len(value) >= 8 and (value in line or json.dumps(value)[1:-1] in line):
                raise ValueError(f"record contains the value of {name}")
        self._f.write(line + "\n")
        self._f.flush()

    def close(self) -> None:
        """Close the file. Safe to call twice."""
        self._f.close()
