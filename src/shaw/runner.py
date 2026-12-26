from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Dict, List


def all_steps_succeeded(events: list[dict]) -> bool:
    """True only if the last recorded attempt of every step succeeded."""
    final_status = {json.dumps(event["step_id"]): event["status"] for event in events}
    return all(status == "success" for status in final_status.values())


def execute_workflow(workflow: Dict[str, any]) -> Dict[str, any]:
    run_id = str(uuid.uuid4())
    started_at = datetime.now(timezone.utc).isoformat()

    events: List[dict] = []
    failure_injected = False

    for idx, step in enumerate(workflow["steps"], start=1):
        step_id = step.get("id", f"step-{idx}")

        failed = False
        for attempt in (1, 2):
            if not failure_injected:
                failure_injected = failed = True
                events.append({"step_id": step_id, "status": "failure", "attempt": attempt, "detail": "simulated failure"})
                continue

            detail = "recovered" if failed else "succeeded"
            events.append({"step_id": step_id, "status": "success", "attempt": attempt, "detail": detail})
            break

    completed_at = datetime.now(timezone.utc).isoformat()
    return {
        "run_id": run_id,
        "workflow_id": workflow.get("id"),
        "workflow_name": workflow.get("name"),
        "input_sha256": workflow.get("input_sha256"),
        "started_at": started_at,
        "completed_at": completed_at,
        "simulated": True,  # no step action is executed; see AUDIT_AND_PLAN.md OD1
        "events": events,
        "success": all_steps_succeeded(events),
        "notes": "First attempt fails, retry succeeds",
    }
