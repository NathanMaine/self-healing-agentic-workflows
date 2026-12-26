import hashlib
import json
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest

SRC_ROOT = Path(__file__).resolve().parents[1] / "src"
sys.path.append(str(SRC_ROOT))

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

    assert set(run) == {"run_id", "workflow_id", "workflow_name", "input_sha256", "started_at", "completed_at",
                        "simulated", "events", "success", "notes"}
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
        "completed_at": run["completed_at"],
        "input_sha256": run["input_sha256"],
        "run_file_sha256": sha256((tmp_path / "out" / "runs" / f"{run['run_id']}.json").read_bytes()),
    }


def sha256(data):
    return hashlib.sha256(data).hexdigest()


@pytest.mark.parametrize(
    ("suffix", "data"),
    [
        # Line endings and non-ASCII text are hashed as they are on disk, not as they are parsed.
        (".yaml", "name: Zo\u00eb\r\nsteps:\r\n  - id: a\r\n".encode()),
        (".yaml", b"steps: [{id: a}]\n# a comment changes the hash too\n"),
        (".json", b'{"steps": [{"id": "a"}]}\r\n'),
    ],
)
def test_the_record_names_the_exact_bytes_it_was_made_from(tmp_path, suffix, data):
    workflow = tmp_path / f"workflow{suffix}"
    workflow.write_bytes(data)

    assert main(["run", "--workflow", str(workflow), "--out", str(tmp_path / "out")]) == 0

    [run_file] = (tmp_path / "out" / "runs").glob("*.json")
    [line] = (tmp_path / "out" / "evidence.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(run_file.read_bytes())["input_sha256"] == sha256(data)
    assert json.loads(line)["input_sha256"] == sha256(data)
    assert json.loads(line)["run_file_sha256"] == sha256(run_file.read_bytes())


@pytest.mark.skipif(sys.platform == "win32", reason="needs /dev/stdin")
def test_the_workflow_is_read_once_so_the_hash_is_of_what_was_run(tmp_path):
    # A pipe gives its bytes once. A second read for the hash would hash nothing.
    data = b'{"steps": [{"id": "a"}]}'
    script = (
        "import sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from shaw.cli import main\n"
        "raise SystemExit(main(['run', '--workflow', '/dev/stdin', '--out', sys.argv[2]]))\n"
    )
    command = [sys.executable, "-B", "-c", script, str(SRC_ROOT), str(tmp_path / "out")]

    result = subprocess.run(command, input=data, capture_output=True, timeout=30, check=False)

    assert result.returncode == 0, result.stderr
    [run_file] = (tmp_path / "out" / "runs").glob("*.json")
    assert json.loads(run_file.read_bytes())["input_sha256"] == sha256(data)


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
