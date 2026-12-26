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
    result = run_with_closed(tmp_path, "steps: [{id: a, run: [echo]}]\n", "stdout", unbuffered=unbuffered)

    assert result.returncode == 0, result.stderr
    assert "Traceback" not in result.stderr
    assert "cannot write to stdout" in result.stderr
    assert recorded(tmp_path) == (1, 1)


@pytest.mark.parametrize("unbuffered", [False, True])
def test_an_error_that_cannot_be_printed_does_not_stop_the_run(tmp_path, unbuffered):
    result = run_with_closed(tmp_path, "steps: [{id: a, run: ['false']}]\n", "stderr", unbuffered=unbuffered)

    assert result.returncode == 1
    assert "Run saved to" in result.stdout
    assert recorded(tmp_path) == (1, 1)


def test_both_streams_closed_still_exits_with_the_run_status(tmp_path):
    result = run_with_closed(tmp_path, "steps: [{id: a, run: ['false']}]\n", "stdout", "stderr")

    assert result.returncode == 1
    assert recorded(tmp_path) == (1, 1)


def test_a_rejected_workflow_still_exits_2_when_stderr_is_closed(tmp_path):
    result = run_with_closed(tmp_path, "steps: []\n", "stderr")

    assert result.returncode == 2
    assert not (tmp_path / "out").exists()


def cli(tmp_path, *args, closed_at_start=None, dead=(), env=None):
    """Run the CLI, optionally with a descriptor closed before Python starts (as `2>&-` does)."""
    read_end, write_end = os.pipe()
    os.close(read_end)
    pipes = {name: write_end if name in dead else subprocess.PIPE for name in ("stdout", "stderr")}
    close = (lambda: os.close(closed_at_start)) if closed_at_start else None
    try:
        return subprocess.run([sys.executable, "-B", "-m", "shaw", *args], cwd=tmp_path, text=True, timeout=30,
                              env={**os.environ, "PYTHONPATH": SRC, **(env or {})}, preexec_fn=close, check=False,
                              **pipes)
    finally:
        os.close(write_end)


def write_workflow(tmp_path, text):
    (tmp_path / "workflow.yaml").write_text(text, encoding="utf-8")
    return ["run", "--workflow", "workflow.yaml", "--out", "out"]


@pytest.mark.skipif(sys.platform == "win32", reason="closes a descriptor before start")
@pytest.mark.parametrize("unbuffered", ["", "1"])
@pytest.mark.parametrize("text, expected", [("steps: [{id: a, run: ['false']}]\n", 1), ("steps: []\n", 2)])
def test_stderr_closed_from_the_start_and_a_dead_stdout(tmp_path, text, expected, unbuffered):
    # Python sets sys.stderr to None here, and print(file=None) would write the error to stdout instead.
    result = cli(tmp_path, *write_workflow(tmp_path, text), closed_at_start=2, dead=("stdout",),
                 env={"PYTHONUNBUFFERED": unbuffered})

    assert result.returncode == expected
    assert (tmp_path / "out").exists() is (expected == 1)


@pytest.mark.parametrize("unbuffered", ["", "1"])
@pytest.mark.parametrize("args, stream, expected", [(["--help"], "stdout", 0), (["run", "--help"], "stdout", 0),
                                                    (["run"], "stderr", 2)])
def test_help_and_usage_errors_keep_their_exit_code(tmp_path, args, stream, expected, unbuffered):
    result = cli(tmp_path, *args, dead=(stream,), env={"PYTHONUNBUFFERED": unbuffered})

    assert result.returncode == expected


def test_a_logged_warning_that_cannot_be_written_keeps_the_exit_code(tmp_path):
    # A filesystem without locking makes evidence.py log a warning, which logging writes for itself.
    (tmp_path / "sitecustomize.py").write_text(
        "import errno, fcntl\n"
        "def flock(*args):\n    raise OSError(errno.ENOTSUP, 'no locks')\n"
        "fcntl.flock = flock\n", encoding="utf-8")
    result = cli(tmp_path, *write_workflow(tmp_path, "steps: [{id: a, run: [echo]}]\n"), dead=("stderr",),
                 env={"PYTHONPATH": os.pathsep.join([str(tmp_path), SRC])})

    assert result.returncode == 0
    assert recorded(tmp_path) == (1, 1)


def test_a_path_that_stdout_cannot_encode_is_still_announced(tmp_path):
    write_workflow(tmp_path, "steps: [{id: a, run: [echo]}]\n")

    result = cli(tmp_path, "run", "--workflow", "workflow.yaml", "--out", "caf\u00e9",
                 env={"PYTHONIOENCODING": "ascii"})

    assert result.returncode == 0, result.stderr
    assert "Run saved to caf\\xe9" in result.stdout
