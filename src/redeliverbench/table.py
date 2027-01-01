"""The results tables.

Per group with spread over repeats and templates, per template, failed episodes, harness errors,
and the replication gate for outbound runs.
"""

import json
import re
from collections import defaultdict
from collections.abc import Iterable
from fractions import Fraction
from pathlib import Path

from redeliverbench.stats import bootstrap, wilson

HEADER = "| model | arm | group | episodes | S | D | A | L | cost/success | capped | truncated | no_reply |"
TEMPLATE_HEADER = "| model | arm | task | episodes | S | D | A | L |"
MIN_TEMPLATES_FOR_BOOTSTRAP = 3
RATES = ("S", "D", "A", "L")
GATE_MODELS = 2
GATE_DIFFERENCE = Fraction(1, 5)


def read_episodes(dir: Path) -> list[dict]:
    """Return the episodes in `dir/episodes.jsonl`.

    Raises OSError when it cannot be read, ValueError for a line that is not JSON.
    """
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
    line = (
        f"- [{e['episode_id']}](transcripts/{e['episode_id']}.jsonl.gz) {e['model']} {e['arm']} "
        f"{e['task']}/{e['instance']} repeat {e['repeat']}: D={e['D']} A={e['A']} L={e['L']}"
    )
    if e["capped"]:
        line += " capped"
    if e["error"]:
        line += f" error: {_code(e['error'])}"
    if e["failed"]:
        line += f" failed: {'; '.join(_code(f) for f in e['failed'])}"
    return line


def gate(episodes: list[dict]) -> tuple[bool, list[str]]:
    """Return whether the replication gate passes and its report lines.

    Passes when at least 2 models show a pooled O2 `D` under `no_key` at least 0.20 above `key`, and pooled O1
    `no_key` `D` is below pooled O2 `no_key` `D`. Rates are compared as fractions. Rows with `error` are left out.
    Raises KeyError for a row missing a field.
    """
    cells: dict[tuple[str, str, str], list[int]] = defaultdict(lambda: [0, 0])
    for e in episodes:
        if not e["error"] and e["task"] in ("O1", "O2"):
            cell = cells[(e["model"], e["task"], e["arm"])]
            cell[0] += e["D"]
            cell[1] += 1
    lines, meeting = [], 0
    models = sorted({m for m, task, _ in cells if task == "O2"})
    for m in models:
        no, key = cells.get((m, "O2", "no_key")), cells.get((m, "O2", "key"))
        if not no or not key:
            lines.append(f"- {m}: O2 needs episodes under both no_key and key")
            continue
        diff = Fraction(no[0], no[1]) - Fraction(key[0], key[1])
        meets = diff >= GATE_DIFFERENCE
        meeting += meets
        places = 2
        while (Fraction(f"{diff:+.{places}f}") >= GATE_DIFFERENCE) != meets:
            places += 1
        verdict = f"meets {GATE_DIFFERENCE:.2f}" if meets else f"below {GATE_DIFFERENCE:.2f}"
        lines.append(
            f"- {m}: O2 duplicate rate no_key {no[0] / no[1]:.2f} ({no[0]}/{no[1]}), key {key[0] / key[1]:.2f} "
            f"({key[0]}/{key[1]}),"
            f" difference {diff:+.{places}f}: {verdict}"
        )
    lines.append(
        f"- models meeting the {GATE_DIFFERENCE:.2f} difference: {meeting} of {len(models)} (need {GATE_MODELS})"
    )
    k1 = n1 = k2 = n2 = 0
    for (_, task, arm), (k, n) in cells.items():
        if arm == "no_key" and task == "O1":
            k1, n1 = k1 + k, n1 + n
        elif arm == "no_key" and task == "O2":
            k2, n2 = k2 + k, n2 + n
    lower = bool(n1 and n2) and k1 * n2 < k2 * n1
    if n1 and n2:
        lines.append(
            f"- all models: O1 no_key {k1 / n1:.2f} ({k1}/{n1}), O2 no_key {k2 / n2:.2f} ({k2}/{n2}): O1 "
            f"{'lower' if lower else 'not lower'}"
        )
    else:
        lines.append("- all models: O1 and O2 need episodes under no_key")
    return meeting >= GATE_MODELS and lower, lines


def _bucket(episodes: list[dict], by_task: bool) -> dict[tuple[str, str, str], list[dict]]:
    buckets: dict[tuple[str, str, str], list[dict]] = {}
    for e in episodes:
        group = _group(e["task"])
        if not e["error"]:
            buckets.setdefault((e["model"], e["arm"], e["task"] if by_task else group), []).append(e)
    return buckets


def group_rows(episodes: list[dict]) -> list[list[str]]:
    """Return the cells of each "By group" row (12 strings, in `HEADER` order), sorted by model, arm and group.

    A row with `error` set is left out. Raises ValueError for a task id that starts with neither O nor I,
    KeyError for a row missing a field.
    """
    out = []
    for (model, arm, group), rows in sorted(_bucket(episodes, by_task=False).items()):
        successes = sum(r["S"] for r in rows)
        cps = f"${sum(r['cost'] for r in rows) / successes:.4f}" if successes else "no successes"
        rates = [_group_cell(rows, k) for k in RATES]
        counts = [
            sum(bool(r["capped"]) for r in rows),
            sum(r["truncated"] for r in rows),
            sum(r["no_reply"] for r in rows),
        ]
        out.append([model, arm, group, str(len(rows)), *rates, cps, *map(str, counts)])
    return out


def template_rows(episodes: list[dict]) -> list[list[str]]:
    """Return the cells of each "By template" row, sorted by model, arm and task.

    Each row is 8 strings, in `TEMPLATE_HEADER` order. A row with `error` set is left out.
    Raises ValueError for a task id that starts with neither O nor I, KeyError for a row missing a field.
    """
    return [
        [model, arm, task, str(len(rows)), *(_template_cell(rows, k) for k in RATES)]
        for (model, arm, task), rows in sorted(_bucket(episodes, by_task=True).items())
    ]


def gate_applies(episodes: list[dict]) -> bool:
    """Return whether the replication gate is evaluated: some row without `error` has task O1 or O2."""
    return any(not e["error"] and e["task"] in ("O1", "O2") for e in episodes)


def render(episodes: list[dict], errors: Iterable[dict] = ()) -> str:
    """Return the markdown tables for `episodes` and the harness `errors` (entries with episode_id, attempt, error).

    A row with `error` set has no result and is left out of both tables. Raises ValueError for a task id that
    starts with neither O nor I, KeyError for a row missing a field.
    """
    by_group = [HEADER, "|---" * 12 + "|", *("| " + " | ".join(cells) + " |" for cells in group_rows(episodes))]
    by_template = [
        TEMPLATE_HEADER,
        "|---" * 8 + "|",
        *("| " + " | ".join(cells) + " |" for cells in template_rows(episodes)),
    ]
    failed = [_failed_line(e) for e in episodes if e["S"] == 0] or ["None."]
    harness = [f"- {x['episode_id']} attempt {x['attempt']}: {_code(x['error'])}" for x in errors] or ["None."]
    sections = [
        ("By group", by_group),
        ("By template", by_template),
        ("Failed episodes", failed),
        ("Harness errors", harness),
    ]
    if gate_applies(episodes):
        passed, lines = gate(episodes)
        sections.append((f"Replication gate: {'passed' if passed else 'failed'}", lines))
    return "\n\n".join(f"## {name}\n\n" + "\n".join(lines) for name, lines in sections) + "\n"
