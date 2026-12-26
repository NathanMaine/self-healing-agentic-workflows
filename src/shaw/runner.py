from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Callable

from .journal import Journal
from .process import CommandResult, run_command

SCHEMA_VERSION = 2
_REASONS = {"exited": "exit", "timed_out": "timeout"}  # the other statuses are their own reason


class NothingRan(OSError):
    """The journal could not be written before the first command, so no command was started."""


def all_steps_succeeded(events: list[dict]) -> bool:
    """True only if the last recorded attempt of every step succeeded."""
    final_status = {event["step_id"]: event["status"] for event in events}
    return all(status == "success" for status in final_status.values())


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _pause(seconds: float, stop_requested: Callable[[], bool]) -> None:
    until = time.monotonic() + seconds
    while time.monotonic() < until and not stop_requested():
        time.sleep(0.02)


def _event(step: dict, attempt: int, result: CommandResult) -> dict:
    event = {
        "step_id": step["id"],
        "step_name": step.get("name"),
        "attempt": attempt,
        "status": "success" if result.succeeded else "failure",
        "reason": _REASONS.get(result.status, result.status),
        "exit_code": result.exit_code,
        "signal": result.signal,
        "error": result.error,
        "duration_ms": result.duration_ms,
        "argv": step["run"],
    }
    if not result.succeeded:
        event["stdout_tail"] = result.stdout_tail.decode("utf-8", "replace")
        event["stderr_tail"] = result.stderr_tail.decode("utf-8", "replace")
    return event


def _run_step(step: dict, journal: Journal, stop_requested: Callable[[], bool], events: list[dict]) -> str | None:
    """Run a step until it succeeds or may not be tried again. Returns why the run has to stop, if it does."""
    for attempt in range(1, step["max_attempts"] + 1):
        if attempt > 1:
            _pause(step["retry_delay_s"], stop_requested)
        try:
            journal.append({"event": "attempt_started", "step_id": step["id"], "attempt": attempt, "argv": step["run"]})
        except OSError as exc:
            if not events:
                raise NothingRan(str(exc)) from exc
            return f"stopped before step '{step['id']}' because the journal could not be written: {exc}"
        event = _event(step, attempt, run_command(step["run"], step["timeout_s"], stop_requested))
        events.append(event)
        try:
            journal.append({"event": "attempt_finished", **{key: event[key] for key in (
                "step_id", "attempt", "status", "reason", "exit_code", "signal", "error", "duration_ms")}})
        except OSError as exc:
            return f"stopped after step '{step['id']}' because the journal could not be written: {exc}"
        if event["status"] == "success":
            return None
        if event["reason"] == "not_started":
            return f"step '{step['id']}' could not be started"
        if event["reason"] == "interrupted":
            return f"stopped during step '{step['id']}'"
        if event["error"]:  # two copies of a command could get in each other's way
            return f"step '{step['id']}' was not tried again: {event['error']}"
    return f"step '{step['id']}' failed after {attempt} attempt{'s' if attempt > 1 else ''}"


def execute_workflow(workflow: dict[str, Any], journal: Journal, stop_requested: Callable[[], bool]) -> dict[str, Any]:
    """Run the steps in order and stop at the first that fails for good. Returns the record of the run.

    Raises NothingRan if no command was started. If the journal fails later, the record says so in its notes, and the
    journal itself refuses the entry that would mark the run as finished.
    """
    started_at = _now()
    try:
        journal.append({"event": "run_started", "run_id": journal.run_id, "workflow_id": workflow["id"],
                        "input_sha256": workflow["input_sha256"]})
    except OSError as exc:
        raise NothingRan(str(exc)) from exc

    events: list[dict] = []
    stopped = None
    for step in workflow["steps"]:
        if stopped is None:
            stopped = _run_step(step, journal, stop_requested, events)
        if stopped is not None and not any(event["step_id"] == step["id"] for event in events):
            events.append({"step_id": step["id"], "step_name": step.get("name"), "attempt": None, "status": "skipped",
                           "reason": None, "argv": step["run"]})

    success = all_steps_succeeded(events)
    interrupted = any(event["reason"] == "interrupted" for event in events)
    return {
        "schema_version": SCHEMA_VERSION,
        "run_id": journal.run_id,
        "workflow_id": workflow["id"],
        "workflow_name": workflow["name"],
        "input_sha256": workflow["input_sha256"],
        "started_at": started_at,
        "completed_at": _now(),
        "simulated": False,  # records made before commands were run say true
        "outcome": "succeeded" if success else "interrupted" if interrupted else "failed",
        "success": success,
        "notes": stopped or "every step succeeded",
        "events": events,
    }
