from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .evidence import write_artifacts
from .loader import load_workflow
from .runner import execute_workflow


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="shaw", description="Self-Healing Agentic Workflows")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="Run a workflow with a retry")
    run_parser.add_argument("--workflow", required=True, type=Path, help="Path to workflow YAML/JSON")
    run_parser.add_argument("--out", default=Path("out"), type=Path, help="Output directory (default: out)")
    return parser


def _report(level: str, message: str) -> None:
    # Messages can quote workflow text, so escape newlines and control characters.
    safe = "".join(ch if ch.isprintable() else repr(ch)[1:-1] for ch in message)
    print(f"shaw: {level}: {safe}", file=sys.stderr)


def _fail(message: str) -> int:
    _report("error", message)
    return 2


def main(argv: list[str] | None = None) -> int:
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
        print(f"Run saved to {run_path}")
        print(f"Evidence appended to {evidence_path}")
        return 0 if run_record["success"] else 1

    parser.print_help()
    return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
