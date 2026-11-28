"""The results table: one row per (model, arm, group)."""

import json
from pathlib import Path

HEADER = "| model | arm | group | episodes | S | D | A | L | cost/success | capped | truncated | no_reply |"


def read_episodes(dir: Path) -> list[dict]:
    """Return the episodes in `dir/episodes.jsonl`. Raises OSError when it cannot be read, ValueError for a line that is not JSON."""
    with open(Path(dir) / "episodes.jsonl", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _group(task: str) -> str:
    if task.startswith("O"):
        return "outbound"
    if task.startswith("I"):
        return "inbound"
    raise ValueError(f"task id {task!r} starts with neither O nor I")


def render(episodes: list[dict]) -> str:
    """Return the markdown table for `episodes`. Raises ValueError for a task id that starts with neither O nor I, KeyError for a row missing a field."""
    groups: dict[tuple[str, str, str], list[dict]] = {}
    for e in episodes:
        groups.setdefault((e["model"], e["arm"], _group(e["task"])), []).append(e)
    out = [HEADER, "|---" * 12 + "|"]
    for (model, arm, group), rows in sorted(groups.items()):
        n = len(rows)
        successes = sum(r["S"] for r in rows)
        cps = f"${sum(r['cost'] for r in rows) / successes:.4f}" if successes else "no successes"
        means = [f"{sum(r[k] for r in rows) / n:.2f}" for k in ("S", "D", "A", "L")]
        counts = [sum(bool(r["capped"]) for r in rows), sum(r["truncated"] for r in rows), sum(r["no_reply"] for r in rows)]
        cells = [model, arm, group, str(n), *means, cps, *map(str, counts)]
        out.append("| " + " | ".join(cells) + " |")
    return "\n".join(out) + "\n"
