import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1] / "src"))

from shaw import runner
from shaw.cli import main
from shaw.evidence import write_artifacts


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


def test_record_and_evidence_describe_the_run_that_was_made(tmp_path):
    before = datetime.now(timezone.utc)
    _, run, evidence = run_cli(tmp_path, "id: nightly\nname: Nightly sync\nsteps: [{id: a}]\n")
    after = datetime.now(timezone.utc)

    assert set(run) == {"run_id", "workflow_id", "workflow_name", "started_at", "completed_at", "simulated",
                        "events", "success", "notes"}
    assert str(uuid.UUID(run["run_id"])) == run["run_id"]
    assert (tmp_path / "out" / "runs" / f"{run['run_id']}.json").is_file()
    assert (run["workflow_id"], run["workflow_name"]) == ("nightly", "Nightly sync")
    started, completed = (datetime.fromisoformat(run[key]) for key in ("started_at", "completed_at"))
    assert before <= started <= completed <= after
    assert run["notes"] == "First attempt fails, retry succeeds"
    assert evidence == {
        "run_id": run["run_id"],
        "workflow_id": "nightly",
        "success": True,
        "simulated": True,
        "notes": run["notes"],
    }


def test_a_workflow_without_id_or_name_gets_defaults(tmp_path):
    _, run, evidence = run_cli(tmp_path, "steps: [{id: a}]\n")

    assert (run["workflow_id"], run["workflow_name"], evidence["workflow_id"]) == ("workflow", "Workflow", "workflow")


def test_every_run_gets_its_own_id_and_file(tmp_path):
    workflow = tmp_path / "workflow.yaml"
    workflow.write_text("steps: [{id: a}]\n", encoding="utf-8")
    for _ in range(2):
        assert main(["run", "--workflow", str(workflow), "--out", str(tmp_path / "out")]) == 0

    lines = (tmp_path / "out" / "evidence.jsonl").read_text(encoding="utf-8").splitlines()
    ids = {json.loads(line)["run_id"] for line in lines}
    assert len(ids) == 2
    assert {path.stem for path in (tmp_path / "out" / "runs").glob("*.json")} == ids


def test_evidence_repeats_an_unsuccessful_result(tmp_path):
    # The simulator always recovers, so the writer is called directly.
    _, evidence_path = write_artifacts({"run_id": "r1", "success": False, "simulated": False}, tmp_path)

    line = json.loads(evidence_path.read_text(encoding="utf-8"))
    assert (line["success"], line["simulated"]) == (False, False)


def test_start_and_completion_times_are_taken_in_that_order(monkeypatch):
    ticks = iter(datetime(2026, 1, 1, 0, 0, second, tzinfo=timezone.utc) for second in (1, 2))

    class Clock:
        @staticmethod
        def now(zone):
            return next(ticks)

    monkeypatch.setattr(runner, "datetime", Clock)

    record = runner.execute_workflow({"steps": [{"id": "a"}]})

    assert (record["started_at"], record["completed_at"]) == ("2026-01-01T00:00:01+00:00", "2026-01-01T00:00:02+00:00")
