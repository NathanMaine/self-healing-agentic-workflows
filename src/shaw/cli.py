from __future__ import annotations

import argparse
import contextlib
import os
import sys
from pathlib import Path
from typing import TextIO

from .evidence import write_artifacts
from .loader import load_workflow
from .runner import execute_workflow


class _Parser(argparse.ArgumentParser):
    """argparse writes help and usage errors itself, and on Python 3.10 a closed stream escapes as a traceback."""

    def _print_message(self, message: str, file: TextIO | None = None) -> None:
        if message:
            _emit(file or sys.stderr, message, end="")


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="shaw", description="Self-Healing Agentic Workflows")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="Run a workflow with a retry")
    run_parser.add_argument("--workflow", required=True, type=Path, help="Path to workflow YAML/JSON")
    run_parser.add_argument("--out", default=Path("out"), type=Path, help="Output directory (default: out)")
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
    finally:
        # argparse and logging write for themselves. Flush here, where a failure can still be absorbed.
        for stream in (sys.stdout, sys.stderr):
            _emit(stream, "", end="")


def _run(argv: list[str] | None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "run":
        try:
            workflow = load_workflow(args.workflow)
        except OSError as exc:
            return _fail(f"cannot read workflow: {exc}")
        except ValueError as exc:
            return _fail(f"{args.workflow}: {exc}")
        for warning in workflow["warnings"]:
            _report("warning", warning)
        run_record = execute_workflow(workflow)
        try:
            run_path, evidence_path = write_artifacts(run_record, args.out)
        except OSError as exc:
            return _fail(f"cannot write artifacts: {exc}")
        # Both files exist by now, so failing to announce them leaves the exit code alone.
        failed = _emit(sys.stdout, f"Run saved to {run_path}\nEvidence appended to {evidence_path}")
        if failed:
            _report("warning", f"cannot write to stdout: {failed}")
        return 0 if run_record["success"] else 1

    parser.print_help()
    return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
