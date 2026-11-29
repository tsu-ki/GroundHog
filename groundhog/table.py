"""The results tables: per group with spread over repeats and templates, per template, failed episodes, harness errors."""

import json
import re
from collections.abc import Iterable
from pathlib import Path

from groundhog.stats import bootstrap, wilson

HEADER = "| model | arm | group | episodes | S | D | A | L | cost/success | capped | truncated | no_reply |"
TEMPLATE_HEADER = "| model | arm | task | episodes | S | D | A | L |"
MIN_TEMPLATES_FOR_BOOTSTRAP = 3
RATES = ("S", "D", "A", "L")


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


def _one_line(value: object) -> str:
    return re.sub(r"\s*[\r\n]+\s*", " ", str(value))


def _code(value: object) -> str:
    """Return `value` on one line inside a Markdown code span, so it is not read as Markdown."""
    text = _one_line(value)
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * (longest + 1)
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{fence}{pad}{text}{pad}{fence}"


def _mean(values: list[int]) -> float:
    return sum(values) / len(values)


def _group_cell(rows: list[dict], key: str) -> str:
    by_repeat: dict[int, list[int]] = {}
    for r in rows:
        by_repeat.setdefault(r["repeat"], []).append(r[key])
    per_repeat = [_mean(v) for v in by_repeat.values()]
    cell = f"{_mean([r[key] for r in rows]):.2f} [{min(per_repeat):.2f}–{max(per_repeat):.2f}]"
    by_template: dict[str, list[float]] = {}
    for r in rows:
        by_template.setdefault(r["task"], []).append(r[key])
    if len(by_template) < MIN_TEMPLATES_FOR_BOOTSTRAP:
        return cell
    lo, hi = bootstrap(by_template)
    return f"{cell} ({lo:.2f}–{hi:.2f})"


def _template_cell(rows: list[dict], key: str) -> str:
    k, n = sum(r[key] for r in rows), len(rows)
    lo, hi = wilson(k, n)
    return f"{k / n:.2f} ({lo:.2f}–{hi:.2f})"


def _failed_line(e: dict) -> str:
    line = f"- [{e['episode_id']}](transcripts/{e['episode_id']}.jsonl.gz) {e['model']} {e['arm']} {e['task']}/{e['instance']} repeat {e['repeat']}: D={e['D']} A={e['A']} L={e['L']}"
    if e["capped"]:
        line += " capped"
    if e["error"]:
        line += f" error: {_code(e['error'])}"
    if e["failed"]:
        line += f" failed: {'; '.join(_code(f) for f in e['failed'])}"
    return line


def render(episodes: list[dict], errors: Iterable[dict] = ()) -> str:
    """Return the markdown tables for `episodes` and the harness `errors` (entries with episode_id, attempt, error).

    A row with `error` set has no result and is left out of both tables. Raises ValueError for a task id that
    starts with neither O nor I, KeyError for a row missing a field.
    """
    groups: dict[tuple[str, str, str], list[dict]] = {}
    templates: dict[tuple[str, str, str], list[dict]] = {}
    for e in episodes:
        group = _group(e["task"])
        if not e["error"]:
            groups.setdefault((e["model"], e["arm"], group), []).append(e)
            templates.setdefault((e["model"], e["arm"], e["task"]), []).append(e)
    by_group = [HEADER, "|---" * 12 + "|"]
    for (model, arm, group), rows in sorted(groups.items()):
        successes = sum(r["S"] for r in rows)
        cps = f"${sum(r['cost'] for r in rows) / successes:.4f}" if successes else "no successes"
        rates = [_group_cell(rows, k) for k in RATES]
        counts = [sum(bool(r["capped"]) for r in rows), sum(r["truncated"] for r in rows), sum(r["no_reply"] for r in rows)]
        cells = [model, arm, group, str(len(rows)), *rates, cps, *map(str, counts)]
        by_group.append("| " + " | ".join(cells) + " |")
    by_template = [TEMPLATE_HEADER, "|---" * 8 + "|"]
    for (model, arm, task), rows in sorted(templates.items()):
        cells = [model, arm, task, str(len(rows)), *(_template_cell(rows, k) for k in RATES)]
        by_template.append("| " + " | ".join(cells) + " |")
    failed = [_failed_line(e) for e in episodes if e["S"] == 0] or ["None."]
    harness = [f"- {x['episode_id']} attempt {x['attempt']}: {_code(x['error'])}" for x in errors] or ["None."]
    sections = [("By group", by_group), ("By template", by_template), ("Failed episodes", failed), ("Harness errors", harness)]
    return "\n\n".join(f"## {name}\n\n" + "\n".join(lines) for name, lines in sections) + "\n"
