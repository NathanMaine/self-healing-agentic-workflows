"""Print the newest run in an output folder, one line per attempt. Usage: python3 show_run.py [OUT]"""
import json
import sys
from pathlib import Path

runs = Path(sys.argv[1] if len(sys.argv) > 1 else "out") / "runs"
record = max((json.loads(path.read_text(encoding="utf-8")) for path in runs.glob("*.json")),
             key=lambda run: run["started_at"])
print(f"run {record['run_id']}: {record['outcome']}, simulated: {str(record['simulated']).lower()}")
print(f"{'step':14}{'attempt':9}{'status':9}{'reason':9}{'exit':6}{'ms':>6}  stderr")
for event in record["events"]:
    code = event.get("exit_code")
    print(f"{event['step_id']:14}{event['attempt'] or '-':<9}{event['status']:9}{event['reason'] or '-':9}"
          f"{'-' if code is None else code:<6}{event.get('duration_ms', '-'):>6}  {event.get('stderr_tail', '').strip()}")
print(record["notes"])
