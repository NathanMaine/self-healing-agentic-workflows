from __future__ import annotations

import argparse
import contextlib
import os
import signal
import sys
import traceback
import uuid
from pathlib import Path
from typing import Any, TextIO

from .evidence import check_log, write_artifacts
from .journal import Journal
from .loader import load_workflow
from .runner import execute_workflow
from .stopping import StopNow, StopSignals

MAX_RUN_SECONDS = 7 * 24 * 3600


class _Parser(argparse.ArgumentParser):
    """argparse writes help and usage errors itself, and on Python 3.10 a closed stream escapes as a traceback."""

    def _print_message(self, message: str, file: Any = None) -> None:
        if message:
            _emit(file or sys.stderr, message, end="")


def _run_limit(text: str) -> int:
    if text.isascii() and text.isdecimal() and len(text) < 10 and 1 <= int(text) <= MAX_RUN_SECONDS:
        return int(text)
    raise argparse.ArgumentTypeError(f"must be a whole number of seconds from 1 to {MAX_RUN_SECONDS}")


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="shaw", description="Self-Healing Agentic Workflows")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="Run the commands in a workflow")
    run_parser.add_argument("--workflow", required=True, type=Path, help="Path to workflow YAML/JSON")
    run_parser.add_argument("--out", default=Path("out"), type=Path, help="Output directory (default: out)")
    run_parser.add_argument("--max-seconds", default=3600, type=_run_limit,
                            help="Stop the run after this many seconds, retry waits included (default: 3600)")
    return parser


def _emit(stream: TextIO | None, text: str, end: str = "\n") -> OSError | None:
    """Print a line. A closed or full stream is returned, not raised: it does not change what happened to the run."""
    if stream is None:  # closed before Python started, and print() would fall back to stdout
        return None
    try:
        try:
            print(text, end=end, file=stream, flush=True)
        except UnicodeEncodeError:  # such as a non-ASCII path on an ASCII terminal
            print(text.encode("ascii", "backslashreplace").decode("ascii"), end=end, file=stream, flush=True)
    except OSError as exc:
        # Python flushes the stream again at exit, so point it somewhere that will take the data.
        with contextlib.suppress(OSError, ValueError):  # a stream with no file behind it
            devnull = os.open(os.devnull, os.O_WRONLY)
            os.dup2(devnull, stream.fileno())
            os.close(devnull)
        return exc
    return None


def _report(level: str, message: str) -> None:
    # Messages can quote workflow text, so escape newlines and control characters.
    safe = "".join(ch if ch.isprintable() else repr(ch)[1:-1] for ch in message)
    _emit(sys.stderr, f"shaw: {level}: {safe}")


def _fail(message: str) -> int:
    _report("error", message)
    return 2


def main(argv: list[str] | None = None) -> int:
    try:
        return _run(argv)
    except KeyboardInterrupt:  # while the file was being checked. A run handles its own signals.
        return 128 + signal.SIGINT
    finally:
        # argparse and logging write for themselves. Flush here, where a failure can still be absorbed.
        for stream in (sys.stdout, sys.stderr):
            _emit(stream, "", end="")


def _run(argv: list[str] | None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "run":
        if sys.platform == "win32":
            return _fail("running commands is not supported on Windows")
        try:
            workflow = load_workflow(args.workflow)
        except OSError as exc:
            return _fail(f"cannot read workflow: {exc}")
        except ValueError as exc:
            return _fail(f"{args.workflow}: {exc}")
        except Exception as exc:
            return _fail(f"nothing was run: {_describe(exc)}")
        return _execute(workflow, args.out, args.max_seconds)

    parser.print_help()
    return 1


def _describe(exc: BaseException) -> str:
    if isinstance(exc, (OSError, StopNow)):
        return str(exc)
    where = traceback.extract_tb(exc.__traceback__)[-1]
    return f"unexpected {type(exc).__name__}: {exc} ({Path(where.filename).name}:{where.lineno})"


def _give_up(exc: BaseException, journal: Journal | None, stop: StopSignals) -> int:
    """Report a run that could not be recorded, or not even started, and return its exit code."""
    if journal is not None and journal.has_attempt:
        stop.decide(3)
        _report("error", f"commands were run, but the record is incomplete: {_describe(exc)}. See {journal.path}")
        return 3
    stop.decide(2)
    if journal is not None:
        journal.discard()
    cause = "cannot write to the output folder, so " if isinstance(exc, OSError) else ""
    return _fail(f"{cause}nothing was run: {_describe(exc)}")


def _execute(workflow: dict[str, Any], out_dir: Path, max_seconds: int) -> int:
    """Run the workflow and record it. Exit code 2 promises that no command was started."""
    journal = None
    with StopSignals() as stop:
        try:
            try:
                log_is_file = check_log(out_dir)
                journal = Journal.create(out_dir, str(uuid.uuid4()))
                run_record = execute_workflow(workflow, journal, stop.requested, max_seconds)
                for event in run_record["events"]:
                    if event.get("error"):
                        _report("warning", f"step '{event['step_id']}': {event['error']}")
                if not run_record["success"] or journal.failed:
                    _report("error", run_record["notes"])
                run_path, evidence_path = write_artifacts(run_record, out_dir, log_is_file)
                journal.append({"event": "run_finished", "outcome": run_record["outcome"]})
                if run_record["outcome"] == "interrupted":
                    code = stop.decide(128 + stop.number)
                else:
                    code = stop.decide(0 if run_record["success"] else 1)
            except Exception as exc:
                return _give_up(exc, journal, stop)
        except StopNow as exc:  # also if it came while the error above was being handled
            return _give_up(exc, journal, stop)
        finally:
            if journal is not None:
                journal.close()
        # The record is complete by now, so failing to announce it leaves the exit code alone.
        failed = _emit(sys.stdout, f"Run saved to {run_path}\nEvidence appended to {evidence_path}")
        if failed:
            _report("warning", f"cannot write to stdout: {failed}")
        return code


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
