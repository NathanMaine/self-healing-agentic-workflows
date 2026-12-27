from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Callable

from .journal import Journal
from .process import CommandResult, run_command

SCHEMA_VERSION = 2
_REASONS = {"exited": "exit", "timed_out": "timeout"}  # the other statuses are their own reason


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


def _event(step: dict, attempt: int, result: CommandResult, reason: str) -> dict:
    event = {
        "step_id": step["id"],
        "step_name": step.get("name"),
        "attempt": attempt,
        "status": "success" if result.succeeded else "failure",
        "reason": reason,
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


def _run_step(step: dict, journal: Journal, stop_requested: Callable[[], bool], until: float,
              events: list[dict]) -> tuple[str, str] | None:
    """Run a step until it succeeds or may not be tried again. Returns the outcome and why, if the run has to stop."""
    for attempt in range(1, step["max_attempts"] + 1):
        if attempt > 1:
            _pause(min(step["retry_delay_s"], until - time.monotonic()), stop_requested)
        here = f"step '{step['id']}'" if attempt == 1 else f"attempt {attempt} of step '{step['id']}'"
        if stop_requested():
            return "interrupted", f"stopped before {here}"
        seconds_left = until - time.monotonic()
        if seconds_left <= 0:
            return "failed", f"the run reached its time limit before {here}"
        try:
            journal.append({"event": "attempt_started", "step_id": step["id"], "attempt": attempt, "argv": step["run"]})
        except OSError as exc:
            if not journal.has_attempt:
                raise
            return "failed", f"stopped before step '{step['id']}' because the journal could not be written: {exc}"
        result = run_command(step["run"], min(step["timeout_s"], seconds_left), stop_requested)
        reason = _REASONS.get(result.status, result.status)
        if reason == "timeout" and seconds_left < step["timeout_s"]:
            reason = "time_limit"
        event = _event(step, attempt, result, reason)
        events.append(event)
        try:
            journal.append({"event": "attempt_finished", **{key: event[key] for key in (
                "step_id", "attempt", "status", "reason", "exit_code", "signal", "error", "duration_ms")}})
        except OSError as exc:
            return "failed", f"stopped after step '{step['id']}' because the journal could not be written: {exc}"
        if result.succeeded:
            return None
        if reason == "not_started":
            return "failed", f"step '{step['id']}' could not be started"
        if reason == "interrupted":
            return "interrupted", f"stopped during step '{step['id']}'"
        if reason == "time_limit":
            return "failed", f"the run reached its time limit during step '{step['id']}'"
        if result.error:  # two copies of a command could get in each other's way
            return "failed", f"step '{step['id']}' was not tried again: {result.error}"
    return "failed", f"step '{step['id']}' failed after {attempt} attempt{'s' if attempt > 1 else ''}"


def execute_workflow(workflow: dict[str, Any], journal: Journal, stop_requested: Callable[[], bool],
                     max_seconds: float) -> dict[str, Any]:
    """Run the steps in order and stop at the first that fails for good. Returns the record of the run.

    A request to stop, or running for max_seconds, ends the run and is recorded too.
    Raises if the journal fails before the first command. If it fails later, the record says so in its notes, and the
    journal itself refuses the entry that would mark the run as finished.
    """
    started_at = _now()
    until = time.monotonic() + max_seconds
    journal.append({"event": "run_started", "run_id": journal.run_id, "workflow_id": workflow["id"],
                    "input_sha256": workflow["input_sha256"]})

    events: list[dict] = []
    stopped = None
    for step in workflow["steps"]:
        if stopped is None:
            stopped = _run_step(step, journal, stop_requested, until, events)
        if stopped is not None and not any(event["step_id"] == step["id"] for event in events):
            events.append({"step_id": step["id"], "step_name": step.get("name"), "attempt": None, "status": "skipped",
                           "reason": None, "argv": step["run"]})

    success = all_steps_succeeded(events)
    outcome, notes = stopped or ("failed", "every step succeeded")
    if success:  # even if the journal failed after the last step
        outcome = "succeeded"
    return {
        "schema_version": SCHEMA_VERSION,
        "run_id": journal.run_id,
        "workflow_id": workflow["id"],
        "workflow_name": workflow["name"],
        "input_sha256": workflow["input_sha256"],
        "started_at": started_at,
        "completed_at": _now(),
        "simulated": False,  # records made before commands were run say true
        "outcome": outcome,
        "success": success,
        "notes": notes,
        "events": events,
    }
