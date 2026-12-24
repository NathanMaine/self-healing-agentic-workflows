"""A closed stdout or stderr must not change what happened to a run."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

SRC = str(Path(__file__).resolve().parents[1] / "src")


def run_with_closed(tmp_path, workflow_text, *streams, unbuffered=False):
    """Run the CLI with the named streams connected to a pipe that nobody reads."""
    workflow = tmp_path / "workflow.yaml"
    workflow.write_text(workflow_text, encoding="utf-8")
    read_end, write_end = os.pipe()
    os.close(read_end)
    pipes = {name: write_end if name in streams else subprocess.PIPE for name in ("stdout", "stderr")}
    env = {**os.environ, "PYTHONPATH": SRC, "PYTHONUNBUFFERED": "1" if unbuffered else ""}
    command = [sys.executable, "-B", "-m", "shaw", "run", "--workflow", str(workflow), "--out", str(tmp_path / "out")]
    try:
        return subprocess.run(command, env=env, text=True, timeout=30, check=False, **pipes)
    finally:
        os.close(write_end)


def recorded(tmp_path):
    out = tmp_path / "out"
    lines = (out / "evidence.jsonl").read_text(encoding="utf-8").splitlines()
    return len(list((out / "runs").glob("*.json"))), len(lines)


@pytest.mark.parametrize("unbuffered", [False, True])
def test_closed_stdout_keeps_the_exit_code_of_a_recorded_run(tmp_path, unbuffered):
    result = run_with_closed(tmp_path, "steps: [{id: a}]\n", "stdout", unbuffered=unbuffered)

    assert result.returncode == 0, result.stderr
    assert "Traceback" not in result.stderr
    assert "cannot write to stdout" in result.stderr
    assert recorded(tmp_path) == (1, 1)


@pytest.mark.parametrize("unbuffered", [False, True])
def test_a_warning_that_cannot_be_printed_does_not_stop_the_run(tmp_path, unbuffered):
    result = run_with_closed(tmp_path, "steps: [{id: a, retries: 3}]\n", "stderr", unbuffered=unbuffered)

    assert result.returncode == 0
    assert "Run saved to" in result.stdout
    assert recorded(tmp_path) == (1, 1)


def test_both_streams_closed_still_exits_with_the_run_status(tmp_path):
    result = run_with_closed(tmp_path, "steps: [{id: a, retries: 3}]\n", "stdout", "stderr")

    assert result.returncode == 0
    assert recorded(tmp_path) == (1, 1)


def test_a_rejected_workflow_still_exits_2_when_stderr_is_closed(tmp_path):
    result = run_with_closed(tmp_path, "steps: []\n", "stderr")

    assert result.returncode == 2
    assert not (tmp_path / "out").exists()
