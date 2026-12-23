import json
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1] / "src"))

from shaw.cli import main


def run_cli(tmp_path, content):
    workflow = tmp_path / "workflow.yaml"
    workflow.write_text(content, encoding="utf-8")
    out_dir = tmp_path / "out"
    code = main(["run", "--workflow", str(workflow), "--out", str(out_dir)])
    [run_file] = (out_dir / "runs").glob("*.json")
    [evidence_line] = (out_dir / "evidence.jsonl").read_text(encoding="utf-8").splitlines()
    return code, json.loads(run_file.read_text(encoding="utf-8")), json.loads(evidence_line)


def test_record_and_evidence_declare_simulation(tmp_path):
    code, run, evidence = run_cli(tmp_path, "id: w\nsteps: [{id: a}, {id: b}]\n")

    assert code == 0
    assert run["simulated"] is True
    assert evidence["simulated"] is True
    assert evidence["run_id"] == run["run_id"]
    assert evidence["success"] is run["success"] is True


def test_events_record_why_each_attempt_ended(tmp_path):
    _, run, _ = run_cli(tmp_path, "steps: [{id: a}, {id: b}]\n")

    assert run["events"] == [
        {"step_id": "a", "status": "failure", "attempt": 1, "detail": "simulated failure"},
        {"step_id": "a", "status": "success", "attempt": 2, "detail": "recovered"},
        {"step_id": "b", "status": "success", "attempt": 1, "detail": "succeeded"},
    ]
