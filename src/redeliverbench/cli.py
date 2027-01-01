"""Command line: `redeliver run`, `redeliver table` and `redeliver report`."""

import argparse
import sys
import traceback
from pathlib import Path

from redeliverbench import money, report, runconfig, runner, tasks
from redeliverbench.handlers import HandlerUnreachable
from redeliverbench.models.replay import ReplayMismatch
from redeliverbench.money import PricesStale
from redeliverbench.record import read_meta, redact
from redeliverbench.table import read_episodes, render


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="redeliver")
    sub = p.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run", help="run the episode grid")
    source = r.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--replay", type=Path, metavar="DIR", help="replay a recorded run with no model; the recording fixes the grid"
    )
    source.add_argument(
        "--model", action="append", dest="models", metavar="ID", help="model id from prices.toml; repeatable"
    )
    source.add_argument("--handler-url", metavar="URL", help="deliver the inbound tasks over HTTP to a handler at URL")
    source.add_argument("--script", choices=sorted(runconfig.SCRIPTS))
    r.add_argument("--arm", default=None, help="comma list of arms, or all")
    r.add_argument("--tasks", default=None, help="comma list of task ids, or all")
    r.add_argument("--repeats", type=int, default=None)
    r.add_argument("--out", type=Path, help="results directory; default results/<run_id>")
    t = sub.add_parser("table", help="re-render table.md from episodes.jsonl")
    t.add_argument("dir", type=Path)
    h = sub.add_parser("report", help="build a static results page from a results directory")
    h.add_argument("--html", type=Path, required=True, metavar="DIR", help="results directory")
    h.add_argument("--out", type=Path, help="output directory; default DIR/site")
    return p


def _run(args: argparse.Namespace) -> int:
    run_id = runner.new_run_id()
    out_dir = args.out or Path("results") / run_id
    try:
        if args.replay is not None:
            given = [
                f
                for f, v in (("--arm", args.arm), ("--tasks", args.tasks), ("--repeats", args.repeats))
                if v is not None
            ]
            if given:
                raise runconfig.Refused(f"{given[0]} cannot be combined with --replay; the recording fixes the grid")
            cfg = runconfig.RunConfig(out=out_dir, tasks=[], arms=None, repeats=1, replay=args.replay)
        else:
            if args.handler_url is not None and args.arm is not None:
                raise runconfig.Refused("--arm cannot be combined with --handler-url; the arm is external")
            tasks_arg = "all" if args.tasks is None else args.tasks
            every = [
                t.id for t in tasks.load_all(runconfig.TASKS_DIR) if args.handler_url is None or t.kind == "inbound"
            ]
            ids = every if tasks_arg == "all" else tasks_arg.split(",")
            cfg = runconfig.RunConfig(
                out=out_dir,
                tasks=ids,
                arms=None if args.arm in (None, "all") else args.arm.split(","),
                repeats=1 if args.repeats is None else args.repeats,
                models=args.models or [],
                script=args.script,
                handler_url=args.handler_url,
            )
        if args.handler_url is not None:
            print(f"services: {runner.services_url()}", flush=True)
        out = runner.run(cfg, run_id=run_id)
        table = (out / "table.md").read_text(encoding="utf-8")
        code = runner.exit_code(read_episodes(out))
    except (runconfig.Refused, PricesStale, HandlerUnreachable) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    except money.RunStopped as e:
        value = money.RUN_CAP if e.cap == "run" else money.PROJECT_CAP
        print(f"stopped: {e.cap} cap US${value:g} reached", file=sys.stderr)
        print(out_dir / "table.md")
        return 2
    except runner.RunAborted as e:
        print(
            f"aborted: {runner.MAX_FAILED_IN_A_ROW} episodes in a row failed every attempt; last error: {e.last_error}",
            file=sys.stderr,
        )
        return 2
    except ReplayMismatch as e:
        print(f"replay failed: {e}", file=sys.stderr)
        return 2
    except Exception:
        print(redact(traceback.format_exc()), end="", file=sys.stderr)
        return 2
    print(out / "table.md")
    print(table, end="")
    return code


def _harness_errors(meta_path: Path) -> list[dict]:
    """Return `errors` from `meta_path` ([] when the file or the key is absent).

    Raises ValueError naming the path for a damaged file.
    """
    if not meta_path.exists():
        return []
    return read_meta(meta_path).get("errors", [])


def _table(args: argparse.Namespace) -> int:
    try:
        text = render(read_episodes(args.dir), _harness_errors(args.dir / "meta.json"))
        (args.dir / "table.md").write_text(text, encoding="utf-8")
    except (OSError, ValueError, KeyError) as e:
        print(f"table: {e!r}", file=sys.stderr)
        return 2
    return 0


def _report(args: argparse.Namespace) -> int:
    try:
        print(report.build(args.html, args.out or args.html / "site"))
    except (OSError, ValueError, KeyError) as e:
        print(f"report: {e!r}", file=sys.stderr)
        return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    """Run the command in `argv` and return its exit code: 0 or 1 for a finished run, 2 for a refusal or error."""
    args = _parser().parse_args(argv)
    return {"run": _run, "table": _table, "report": _report}[args.command](args)
