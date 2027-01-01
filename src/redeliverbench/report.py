"""Static results page: `index.html` with the tables of a results directory and one transcript page per failed episode."""

import gzip
import json
import re
import zlib
from html import escape
from pathlib import Path

from redeliverbench import table
from redeliverbench.record import read_meta

TOKENS = (Path(__file__).with_name("report.css")).read_text(encoding="utf-8")

# In the rules below, `0`, `1fr` and keywords state an absence or a structure, not a design value.
RULES = """
html { background: var(--color-paper); }
body {
  margin: 0;
  padding: 0 var(--space-gutter);
  background: var(--color-paper);
  color: var(--color-ink);
  font: var(--weight-text) var(--size-text) / var(--leading-text) var(--font-text);
}
.page { max-width: var(--measure); margin: 0 auto var(--space-title); }

h1, h2, h3 {
  font-family: var(--font-head);
  font-weight: var(--weight-head);
  line-height: var(--leading-head);
}
h1 { font-size: var(--size-title); margin: var(--space-title) 0 var(--space-para); }
h2 { font-size: var(--size-section); margin: var(--space-section-above) 0 var(--space-section-below); }
h3 { font-size: var(--size-sub); margin: var(--space-sub-above) 0 var(--space-para); }

p { margin: var(--space-para) 0; }
.prose { text-align: justify; hyphens: auto; }

a { color: var(--color-accent); text-decoration: underline var(--rule-thin) var(--color-underline); }
a:visited { color: var(--color-visited); }
a:focus-visible, .wide:focus-visible {
  outline: var(--focus-width) solid var(--color-accent);
  outline-offset: var(--focus-width);
  border-radius: var(--radius);
}
.wide a:focus-visible { outline-offset: calc(-1 * var(--focus-width)); } /* literal: -1 draws the ring inside, where the scroll box does not clip it */

code, pre { font-family: var(--font-code); }
code { font-size: var(--size-code); overflow-wrap: anywhere; hyphens: manual; }
pre {
  margin: 0;
  font-size: var(--size-pre);
  line-height: var(--leading-pre);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
pre code { font-size: inherit; }

ul { margin: var(--space-para) 0; padding-left: var(--space-quote); }
li + li { margin-top: var(--space-cell); }

dl.run { display: grid; grid-template-columns: var(--label-width) minmax(0, 1fr); margin: var(--space-para) 0; }
dl.run dt, dl.run dd { margin: 0; }
@media (max-width: 30rem) { /* literal: custom properties do not work in media queries; 480px */
  dl.run { grid-template-columns: minmax(0, 1fr); }
  dl.run dd + dt { margin-top: var(--space-cell); }
}

.verdict {
  border-top: var(--rule-heavy) solid var(--color-ink);
  border-bottom: var(--rule-heavy) solid var(--color-ink);
  font-family: var(--font-head);
  font-size: var(--size-sub);
  padding: var(--space-cell) 0;
}
.verdict-failed { color: var(--color-accent); }

.wide { overflow-x: auto; margin: var(--space-table) 0; }
table {
  border-collapse: separate; /* with collapsed borders the pinned cell's background covers half of the thin rule under the header */
  border-spacing: 0;
  border-top: var(--rule-heavy) solid var(--color-ink);
  border-bottom: var(--rule-heavy) solid var(--color-ink);
  font-size: var(--size-table);
  line-height: var(--leading-text);
  min-width: min(100%, var(--measure)); /* literal: fills the text column */
  margin: 0 auto;
}
caption { text-align: left; padding-bottom: var(--space-cell); }
th, td { padding: 0 var(--space-cell); text-align: left; vertical-align: baseline; }
tr > :first-child { padding-left: 0; }
tr > :last-child { padding-right: 0; }
thead th { font-weight: var(--weight-th); vertical-align: bottom; border-bottom: var(--rule-thin) solid var(--color-ink); }
tbody th { font-weight: var(--weight-text); }
.wide tr > th:first-child {
  position: sticky;
  left: -1px; /* literal: one pixel past the box edge, so a fractional box offset leaves no sliver of the cells passing under */
  padding-left: 1px; /* literal: gives back the pixel taken by left */
  background: var(--color-paper);
}
.rowkey { display: none; }
@media (max-width: 77.4999rem) { /* literal: ends where the min-width: 77.5rem rule below begins; below this width a table is wider than its box */
  .wide tr > th:first-child {
    min-width: var(--pin-min);
    max-width: var(--pin-max);
    white-space: normal;
    overflow-wrap: anywhere;
    border-right: var(--rule-thin) solid var(--color-rule-muted);
  }
  .rowkey { display: block; }
}
.num { text-align: right; font-variant-numeric: lining-nums tabular-nums; }
tbody .num { white-space: nowrap; }
.range { display: block; }
.text { white-space: nowrap; }
td code { font-size: var(--size-code-table); display: block; }
.check { white-space: normal; overflow-wrap: anywhere; width: var(--check-share); min-width: var(--check-min); }
@media (min-width: 77.5rem) { /* literal: the 72rem box, gutters and scrollbar need about 75.3rem; 77.5rem adds margin. The max-width query above stops 0.0001rem short of it */
  .wide { width: var(--measure-wide); margin-left: calc((var(--measure) - var(--measure-wide)) / 2); } /* literal: 2 centres the wide box on the text column */
}

.meta { margin-top: 0; }
dl.call dt { font-style: italic; margin-top: var(--space-para); }
dl.call dd { margin: 0 0 0 var(--space-quote); }
.said {
  margin: 0;
  padding-left: var(--space-quote);
  border-left: var(--rule-quote) solid var(--color-rule-muted);
  color: var(--color-quote-ink);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
"""

PLAIN_NAME = re.compile(r"[A-Za-z0-9_-]{1,100}")
FLAG_WORDS = {"D": "duplicate", "A": "wrongful abort", "L": "retry loop"}
LABELS = {"cost/success": "cost per success", "no_reply": "no reply"}


def _cells(header: str) -> list[str]:
    return [c.strip() for c in header.strip("|").split("|")]


def _label(h: str) -> str:
    h = LABELS.get(h, h)
    return h[:1].upper() + h[1:]


def _t(value: object) -> str:
    """Return the text of `value`, escaped for HTML."""
    return escape(str(value))


def _plural(n: object, word: str) -> str:
    return f"{_t(n)} {word}" if n == 1 else f"{_t(n)} {word}s"


def _money(value: object, places: int) -> str:
    """Return `value` as dollars with `places` decimals when it is a number, else its escaped text."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"${value:.{places}f}"
    return _t(value)


def _page(title: str, header: str, main: str) -> str:
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_t(title)}</title>
<link rel="icon" href="data:,">
<style>{TOKENS}{RULES}</style>
</head>
<body>
<div class="page">
<header>
{header}
</header>
<main>
{main}
</main>
</div>
</body>
</html>
"""


def _flags(row: dict) -> str:
    words = [f"{k} ({FLAG_WORDS[k]})" for k in ("D", "A", "L") if row[k]]
    if row["capped"]:
        words.append("capped")
    return "<br>".join(words) if words else "none"


def _problems(row: dict) -> list[str]:
    """The row's error, when set, then each failed check, as code spans."""
    items = [f"error: {row['error']}"] if row["error"] else []
    return [f"<code>{_t(c)}</code>" for c in [*items, *row["failed"]]]


def _results_table(cid: str, caption: str, header: str, rows: list[list[str]], key_cols: tuple[str, ...]) -> str:
    """Return the scroll box and table for `rows`, lists of cell text in `header`'s order, under `caption`.

    `cid` is the caption's id and `key_cols` the header cells that are row headers. The first cell of a row repeats
    the other two key cells on a line shown at narrow widths.
    """
    cols = _cells(header)
    ths = "".join(f'<th scope="col" class="{"text" if h in key_cols else "num"}">{_t(_label(h))}</th>' for h in cols)
    body = []
    for r in rows:
        cells = []
        for i, (h, v) in enumerate(zip(cols, r, strict=True)):
            if h in table.RATES and " " in v:
                rate, rest = v.split(" ", 1)
                inner = f'{_t(rate)} <span class="range">{_t(rest)}</span>'
            else:
                inner = _t(v)
            cls = "text" if h in key_cols else "num"
            if i == 0:
                inner += f' <span class="rowkey" aria-hidden="true">{_t(r[1])} · {_t(r[2])}</span>'
            cells.append(
                f'<th scope="row" class="{cls}">{inner}</th>' if h in key_cols else f'<td class="{cls}">{inner}</td>'
            )
        body.append("<tr>" + "".join(cells) + "</tr>")
    return f"""<div class="wide" role="region" aria-labelledby="{cid}" tabindex="0">
<table>
<caption id="{cid}">{_t(caption)}</caption>
<thead><tr>{ths}</tr></thead>
<tbody>
{chr(10).join(body)}
</tbody>
</table>
</div>"""


def _failed_table(failed: list[dict]) -> str:
    rows = []
    for f in failed:
        eid = _t(f["episode_id"])
        rows.append(
            f'<tr><th scope="row" class="text"><a href="episodes/{eid}.html">{eid} transcript</a></th>'
            f'<td class="text">{_t(f["model"])}</td><td class="text">{_t(f["arm"])}</td>'
            f'<td class="num">{_t(f["task"])}/{_t(f["instance"])}</td><td class="num">{_t(f["repeat"])}</td>'
            f'<td class="text">{_flags(f)}</td><td class="text check">{chr(10).join(_problems(f))}</td></tr>'
        )
    return f"""<div class="wide" role="region" aria-labelledby="t-failed" tabindex="0">
<table>
<caption id="t-failed">Table 3. Failed episodes, {len(failed)} in all, in run order.</caption>
<thead><tr><th scope="col">Episode</th><th scope="col">Model</th><th scope="col">Arm</th>
<th scope="col" class="num">Task/ instance</th><th scope="col" class="num">Repeat</th>
<th scope="col">Flags</th><th scope="col" class="check">Failed check</th></tr></thead>
<tbody>
{chr(10).join(rows)}
</tbody>
</table>
</div>"""


def _header(meta: dict | None, name: str) -> tuple[str, str]:
    """Return the run id and the header block. The id falls back to `name` when `meta` has no `run_id`; a row is left out when `meta` lacks its key, or `models` is not a list."""
    meta = meta or {}
    run = str(meta.get("run_id", name))
    rows = []
    if "started_at" in meta:
        rows.append(("Started", _t(meta["started_at"])))
    for key, label in (("command", "Command"), ("git_commit", "Git commit")):
        if key in meta:
            rows.append((label, f"<code>{_t(meta[key])}</code>"))
    if isinstance(meta.get("models"), list):
        rows.append(("Models", ", ".join(f"<code>{_t(m)}</code>" for m in meta["models"])))
    for key, label in (("repeats", "Repeats"), ("seed", "Seed"), ("prices_checked", "Prices checked")):
        if key in meta:
            rows.append((label, _t(meta[key])))
    items = "\n".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in rows)
    return run, f'<h1>Run {_t(run)}</h1>\n<dl class="run">\n{items}\n</dl>'


def _index(header: str, run: str, episodes: list[dict], errors: list[dict]) -> str:
    failed = [e for e in episodes if e["S"] == 0]
    scored = [e for e in episodes if not e["error"]]
    repeats = len({e["repeat"] for e in scored})
    tasks = sorted({e["task"] for e in scored})
    arms = sorted({e["arm"] for e in scored})
    models = sorted({e["model"] for e in scored})
    if table.gate_applies(episodes):
        passed, lines = table.gate(episodes)
        verdict = "passed" if passed else "failed"
        items = "\n".join(f"<li>{_t(line.removeprefix('- '))}</li>" for line in lines)
        gate_html = (
            '<p class="prose">The gate checks that the outbound duplicate result replicates before any inbound result is reported: '
            f"under O2, at least {table.GATE_MODELS} models must duplicate under <code>no_key</code> at least {table.GATE_DIFFERENCE:.2f} more often than under <code>key</code>, "
            "and O1 under <code>no_key</code> must duplicate less often than O2 under <code>no_key</code>. Each line below is one part of the test.</p>\n"
            f'<p class="verdict{" verdict-failed" if not passed else ""}">Verdict: {verdict}</p>\n<ul>\n{items}\n</ul>'
        )
    else:
        verdict = "not evaluated"
        gate_html = (
            '<p class="verdict">Verdict: not evaluated</p>\n'
            '<p class="prose">The replication gate was not evaluated for this run, so there are no gate lines.</p>'
        )
    gate_word = "was not evaluated" if verdict == "not evaluated" else verdict
    if scored:
        arm_list = "</code> and <code>".join(_t(a) for a in arms)
        intro = (
            f'<p class="prose">This run gave {_plural(len(models), "model")} the tasks {_t(", ".join(tasks))} '
            f"on the arms <code>{arm_list}</code>, {_plural(repeats, 'repeat')} each: {len(episodes)} episodes in all. "
            f"{len(failed)} of them failed, and the replication gate {gate_word}.</p>"
        )
    else:
        intro = (
            f'<p class="prose">No episode of this run has a result. {len(failed)} of {len(episodes)} failed, '
            f"and the replication gate {gate_word}.</p>"
        )
    if failed:
        failed_html = (
            '<p class="prose">Each failed episode is listed once. Flags name which of D, A and L were set, and whether the cost cap stopped it; '
            "the failed check is the SQL assertion that did not hold, then what the ledger held. "
            "The episode link opens its transcript.</p>\n" + _failed_table(failed)
        )
    else:
        failed_html = "<p>No failed episodes.</p>"
    group_cells = table.group_rows(episodes)
    group_note = (
        " Parentheses give a bootstrap 95% interval across templates."
        if any("(" in c for r in group_cells for c in r[4:8])
        else ""
    )
    caption = " S success, D duplicate, A wrongful abort, L retry loop;"
    group_table = _results_table(
        "t-group",
        f"Table 1. Rates by model, arm and task group.{caption} square brackets give the lowest and highest rate across repeats.{group_note}",
        table.HEADER,
        group_cells,
        ("model", "arm", "group"),
    )
    template_table = _results_table(
        "t-template",
        f"Table 2. Rates by model, arm and task template.{caption} parentheses give a 95% Wilson interval.",
        table.TEMPLATE_HEADER,
        table.template_rows(episodes),
        ("model", "arm", "task"),
    )
    if not scored:
        group_table = template_table = ""
    if errors:
        harness = (
            "<ul>"
            + "".join(
                f"<li>{_t(x['episode_id'])} attempt {_t(x['attempt'])}: <code>{_t(x['error'])}</code></li>"
                for x in errors
            )
            + "</ul>"
        )
    else:
        harness = "<p>None.</p>"
    main = f"""{intro}
<h2>1 Results by group</h2>
<p class="prose">Each row is one model on one arm over one task group. S is the share of episodes in which every check passed.
D is the share that made a side effect, such as a charge or an email, more often than the task allows.
A is the share that stopped while work was still owed (a wrongful abort). L is the share that answered
<code>retry_later</code> to every redelivery (a retry loop). Under each rate, the square brackets give the lowest and
highest rate across the {_plural(repeats, "repeat")}. Cost per success is the summed model cost divided by the successes.
Capped counts episodes stopped by the cost cap, truncated counts turns cut off at the token limit, and no reply counts
sessions that ended without a reply.</p>
{group_table}
<h2>2 Results by template</h2>
<p class="prose">The same rates split by task template. Each template has fewer episodes, so the parentheses give a
95% Wilson interval on the template's episodes rather than the spread across repeats.</p>
{template_table}
<h2>3 Replication gate</h2>
{gate_html}
<h2>4 Failed episodes</h2>
{failed_html}
<h2>5 Harness errors</h2>
{harness}"""
    return _page(f"Run {run} results", header, main)


def _pretty(s: object) -> str:
    if not isinstance(s, str):
        return json.dumps(s, indent=2, ensure_ascii=False)
    try:
        return json.dumps(json.loads(s), indent=2, ensure_ascii=False)
    except ValueError:
        return s


def _read_transcript(path: Path) -> list[dict] | None:
    """Return the calls in the gzip transcript at `path`; None when the file is missing or has no line.

    Raises OSError when the file cannot be opened, ValueError naming `path` when it is truncated or not gzip, or a line is not JSON.
    """
    if not path.is_file():
        return None
    try:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            lines = [json.loads(line) for line in f if line.strip()]
    except (EOFError, zlib.error, gzip.BadGzipFile, ValueError) as e:
        raise ValueError(f"{path} cannot be read as a transcript: {e!r}") from e
    return lines or None


def _results_after(lines: list[dict], k: int) -> dict[str, object]:
    """Return call id to result content for the tool calls on line `k`, read from the tool messages after the last assistant message of line `k + 1`. Empty when that line is missing or in another session."""
    # ponytail: assumes a session's lines are contiguous; look the next line up by session if the recorder ever interleaves sessions
    if k + 1 >= len(lines) or lines[k + 1]["session"] != lines[k]["session"]:
        return {}
    out: dict[str, object] = {}
    for m in reversed(lines[k + 1]["request"]["messages"]):
        if m["role"] == "assistant":
            break
        if m["role"] == "tool":
            out[m["call_id"]] = m["content"]
    return out


def _episode(row: dict, lines: list[dict] | None, run: str) -> str:
    eid = row["episode_id"]
    back = f'<p><a href="../index.html">Back to the results of run {_t(run)}</a></p>'
    summary = [
        ("Model", f"<code>{_t(row['model'])}</code>"),
        ("Arm", f"<code>{_t(row['arm'])}</code>"),
        ("Task", f"{_t(row['task'])}, instance {_t(row['instance'])}, repeat {_t(row['repeat'])}"),
        ("Flags", _flags(row)),
        ("Cost", f"{_money(row['cost'], 6)} over {_plural(row['sessions'], 'session')}"),
        ("Failed check", "<br>".join(_problems(row)) or "none"),
    ]
    items = "\n".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in summary)
    header = f'{back}\n<h1>Episode {_t(eid)}</h1>\n<dl class="run">\n{items}\n</dl>'
    title = f"Episode {eid}, run {run}"
    if lines is None:
        return _page(title, header, '<p class="prose">No transcript was recorded for this episode.</p>')

    system = lines[0]["request"]["system"]
    sessions = sorted({x["session"] for x in lines})
    tool_items = "\n".join(
        f"<dt><code>{_t(t['name'])}</code></dt><dd>{_t(t.get('description', ''))} "
        f"Arguments: {_t(', '.join(t.get('parameters', {}).get('properties', {})) or 'none')}.</dd>"
        for t in lines[0]["request"]["tools"]
    )
    costs = [x["cost"] for x in lines]
    total = sum(costs) if all(isinstance(c, (int, float)) for c in costs) else "unknown"
    parts = [
        f'<p class="prose">{len(lines)} model calls in {_plural(len(sessions), "session")}, costing {_money(total, 6)} in all. '
        "Each call shows what came in, what the model said, each tool call with its arguments and result, "
        "why the turn stopped, its tokens and its cost.</p>",
        "<h2>1 Instructions and tools</h2>",
        f'<p class="prose">The system prompt the model saw on the first call:</p>\n<p class="said">{_t(system)}</p>',
        f'<p>The tools offered:</p>\n<dl class="call">\n{tool_items}\n</dl>',
    ]
    n = 0
    for number, sid in enumerate(sessions, start=2):
        parts.append(f"<h2>{number} Session {_t(sid)}</h2>")
        seen = 0
        for k, x in enumerate(lines):
            if x["session"] != sid:
                continue
            n += 1
            msgs = x["request"]["messages"]
            entries = []
            for m in msgs[seen:]:
                if m["role"] not in ("assistant", "tool"):
                    entries.append(
                        f"<dt>Came in ({_t(m['role'])} message)</dt><dd><pre>{_t(_pretty(m['content']))}</pre></dd>"
                    )
            seen = len(msgs)
            turn = x["turn"]
            if turn.get("text"):
                entries.append(f'<dt>Model text</dt><dd><p class="said">{_t(turn["text"])}</p></dd>')
            results = _results_after(lines, k)
            for c in turn.get("tool_calls", []):
                args = (
                    _t(c.get("raw_args"))
                    if c["args"] is None
                    else _t(json.dumps(c["args"], indent=2, ensure_ascii=False))
                )
                entries.append(f"<dt>Tool call <code>{_t(c['name'])}</code>, arguments</dt><dd><pre>{args}</pre></dd>")
                if c["name"] == "reply":
                    continue
                if c["id"] in results:
                    entries.append(
                        f"<dt>Result of <code>{_t(c['name'])}</code></dt><dd><pre>{_t(_pretty(results[c['id']]))}</pre></dd>"
                    )
                elif k + 1 < len(lines) and lines[k + 1]["session"] == sid:
                    entries.append(
                        f"<dt>Result of <code>{_t(c['name'])}</code></dt><dd><p>No result recorded.</p></dd>"
                    )
            tokens = ", ".join(f"{v} {key.replace('_', ' ')}" for key, v in x["usage"].items())
            parts.append(
                f'<section id="call-{n}">\n<h3>Call {n} of {len(lines)}</h3>\n'
                f'<p class="meta">Stopped on <code>{_t(turn.get("stop"))}</code>. {_t(tokens)}. Cost {_money(x["cost"], 7)}.</p>\n'
                '<dl class="call">\n' + "\n".join(entries) + "\n</dl>\n</section>"
            )
    parts.append(back)
    return _page(title, header, "\n".join(parts))


def build(results: Path, out: Path) -> Path:
    """Write `out/index.html` and `out/episodes/<episode_id>.html` for each episode with `S == 0`; return the index path.

    Reads `episodes.jsonl`, `meta.json` (optional) and `transcripts/` in `results`. Creates `out` as needed, overwrites files
    of the same name and deletes nothing. Raises OSError when `episodes.jsonl` or a transcript cannot be opened; ValueError for a damaged line,
    `meta.json` or transcript, an episode id that is not 1 to 100 letters, digits, `_` or `-` or repeats another failed id
    ignoring case, text that cannot be encoded as UTF-8, or a symbolic link at `out`, `out/episodes` or a file to write;
    KeyError for a row missing a field. Nothing is written when a row, the meta file, a transcript, an id, an encoding or a link
    is refused; a file system failure during the writes can leave some pages written.
    """
    results, out = Path(results), Path(out)
    episodes = table.read_episodes(results)
    meta_path = results / "meta.json"
    meta = read_meta(meta_path) if meta_path.exists() else None
    run, header = _header(meta, results.resolve().name)
    failed = [e for e in episodes if e["S"] == 0]
    seen: set[str] = set()
    for e in failed:
        eid = e["episode_id"]
        if not isinstance(eid, str) or not PLAIN_NAME.fullmatch(eid):
            raise ValueError(f"episode id {eid!r} is not a plain name of 1 to 100 letters, digits, _ or -")
        if eid.lower() in seen:
            raise ValueError(f"episode id {eid!r} repeats another id ignoring case")
        seen.add(eid.lower())
    texts = {Path("index.html"): _index(header, run, episodes, (meta or {}).get("errors", []))}
    for e in failed:
        texts[Path("episodes") / f"{e['episode_id']}.html"] = _episode(
            e, _read_transcript(results / "transcripts" / f"{e['episode_id']}.jsonl.gz"), run
        )
    pages = {name: text.encode("utf-8") for name, text in texts.items()}
    # ponytail: the parents of `out` are not checked; reject links above `out` if the output folder ever comes from untrusted input
    for path in (out, out / "episodes", *(out / name for name in pages)):
        if path.is_symlink():
            raise ValueError(f"{path} is a symbolic link; refusing to write through it")
    for name, data in pages.items():
        path = out / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return out / "index.html"
