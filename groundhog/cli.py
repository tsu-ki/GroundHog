"""Command line: `groundhog run` and `groundhog table`."""

import argparse
import os
import sys
import traceback
from pathlib import Path

from groundhog import runner, tasks
from groundhog.money import PricesStale
from groundhog.table import read_episodes, render


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="groundhog")
    sub = p.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run", help="run the episode grid")
    source = r.add_mutually_exclusive_group(required=True)
    source.add_argument("--model", action="append", dest="models", metavar="ID", help="model id from prices.toml; repeatable")
    source.add_argument("--script", choices=sorted(runner.SCRIPTS))
    r.add_argument("--arm", default="all", help="comma list of arms, or all")
    r.add_argument("--tasks", default="all", help="comma list of task ids, or all")
    r.add_argument("--repeats", type=int, default=1)
    r.add_argument("--out", type=Path, help="results directory; default results/<run_id>")
    t = sub.add_parser("table", help="re-render table.md from episodes.jsonl")
    t.add_argument("dir", type=Path)
    return p


def _run(args: argparse.Namespace) -> int:
    run_id = runner.new_run_id()
    try:
        ids = [t.id for t in tasks.load_all(runner.TASKS_DIR)] if args.tasks == "all" else args.tasks.split(",")
        cfg = runner.RunConfig(
            out=args.out or Path("results") / run_id,
            tasks=ids,
            arms=None if args.arm == "all" else args.arm.split(","),
            repeats=args.repeats,
            models=args.models or [],
            script=args.script,
        )
        out = runner.run(cfg, run_id=run_id)
        table = (out / "table.md").read_text()
        code = runner.exit_code(read_episodes(out))
    except (runner.Refused, PricesStale) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    except Exception:
        print(_redact(traceback.format_exc()), end="", file=sys.stderr)
        return 2
    print(out / "table.md")
    print(table, end="")
    return code


def _redact(text: str) -> str:
    """Replace each API_KEY environment variable's value of 8 or more characters in `text` with `<NAME>`."""
    for name, value in os.environ.items():
        if name.endswith("API_KEY") and len(value) >= 8:
            text = text.replace(value, f"<{name}>")
    return text


def _table(args: argparse.Namespace) -> int:
    try:
        text = render(read_episodes(args.dir))
        (args.dir / "table.md").write_text(text)
    except (OSError, ValueError, KeyError) as e:
        print(f"table: {e!r}", file=sys.stderr)
        return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    """Run the command in `argv` and return its exit code: 0 or 1 for a finished run, 2 for a refusal or error."""
    args = _parser().parse_args(argv)
    return _run(args) if args.command == "run" else _table(args)
