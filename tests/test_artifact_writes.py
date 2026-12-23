import errno
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

SRC_ROOT = Path(__file__).resolve().parents[1] / "src"
sys.path.append(str(SRC_ROOT))

from shaw import evidence as evidence_module
from shaw.cli import main


def run_cli(tmp_path):
    workflow = tmp_path / "workflow.yaml"
    workflow.write_text("steps: [{id: a}]\n", encoding="utf-8")
    return main(["run", "--workflow", str(workflow), "--out", str(tmp_path / "out")])


def test_run_after_a_torn_write_keeps_its_evidence_readable(tmp_path):
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    evidence = out_dir / "evidence.jsonl"
    evidence.write_text('{"run_id": "torn', encoding="utf-8")

    assert run_cli(tmp_path) == 0

    fragment, record = evidence.read_text(encoding="utf-8").splitlines()
    [run_file] = (out_dir / "runs").iterdir()
    assert fragment == '{"run_id": "torn'
    assert json.loads(record)["run_id"] == run_file.stem


def test_failed_evidence_append_leaves_no_run_file(tmp_path):
    (tmp_path / "out" / "evidence.jsonl").mkdir(parents=True)

    assert run_cli(tmp_path) == 2
    assert list((tmp_path / "out" / "runs").iterdir()) == []


def test_failed_run_file_write_leaves_nothing_behind(tmp_path, monkeypatch):
    real_write_text = Path.write_text

    def disk_full(self, data, *args, **kwargs):
        if self.parent.name != "runs":
            return real_write_text(self, data, *args, **kwargs)
        real_write_text(self, data[:10], *args, **kwargs)
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Path, "write_text", disk_full)

    assert run_cli(tmp_path) == 2
    assert list((tmp_path / "out" / "runs").iterdir()) == []
    assert not (tmp_path / "out" / "evidence.jsonl").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="file locking is POSIX only")
def test_writer_waits_for_another_runs_half_written_line(tmp_path):
    import fcntl

    script = (
        "import sys\n"
        "from pathlib import Path\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from shaw.evidence import write_artifacts\n"
        "write_artifacts({'run_id': 'second', 'success': True}, Path(sys.argv[2]))\n"
    )
    evidence = tmp_path / "evidence.jsonl"

    with evidence.open("ab") as other_run:
        fcntl.flock(other_run, fcntl.LOCK_EX)
        other_run.write(b'{"run_id": ')
        other_run.flush()
        writer = subprocess.Popen([sys.executable, "-B", "-c", script, str(SRC_ROOT), str(tmp_path)])
        with pytest.raises(subprocess.TimeoutExpired):
            writer.wait(timeout=2)
        other_run.write(b'"first"}\n')

    assert writer.wait(timeout=60) == 0
    lines = evidence.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["run_id"] for line in lines] == ["first", "second"]


posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX files and limits")


def run_cli_in_subprocess(tmp_path, setup):
    workflow = tmp_path / "workflow.yaml"
    workflow.write_text("steps: [{id: a}]\n", encoding="utf-8")
    script = (
        "import sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from shaw import cli, evidence\n"
        f"{setup}\n"
        "raise SystemExit(cli.main(['run', '--workflow', sys.argv[2], '--out', sys.argv[3]]))\n"
    )
    command = [sys.executable, "-B", "-c", script, str(SRC_ROOT), str(workflow), str(tmp_path / "out")]
    return subprocess.run(command, capture_output=True, text=True, timeout=15, check=False)


@posix_only
def test_short_evidence_write_is_rolled_back(tmp_path):
    (tmp_path / "out").mkdir()
    log = tmp_path / "out" / "evidence.jsonl"
    log.write_text("x" * 3999 + "\n", encoding="utf-8")

    # Room for the run file, but only 50 more bytes of evidence.
    result = run_cli_in_subprocess(
        tmp_path, "import resource; resource.setrlimit(resource.RLIMIT_FSIZE, (4050, 4050))"
    )

    assert result.returncode == 2
    assert log.read_text(encoding="utf-8") == "x" * 3999 + "\n"
    assert list((tmp_path / "out" / "runs").iterdir()) == []


@posix_only
def test_held_lock_times_out_with_an_error(tmp_path):
    import fcntl

    (tmp_path / "out").mkdir()
    with (tmp_path / "out" / "evidence.jsonl").open("ab") as holder:
        fcntl.flock(holder, fcntl.LOCK_EX)
        result = run_cli_in_subprocess(tmp_path, "evidence.LOCK_TIMEOUT_SECONDS = 0.2")

    assert result.returncode == 2
    assert "timed out waiting for the lock" in result.stderr
    assert list((tmp_path / "out" / "runs").iterdir()) == []


def test_interrupted_append_leaves_no_run_file(tmp_path, monkeypatch):
    def interrupted(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(evidence_module, "_append_line", interrupted)

    with pytest.raises(KeyboardInterrupt):
        run_cli(tmp_path)
    assert list((tmp_path / "out" / "runs").iterdir()) == []


def test_run_file_is_never_visible_half_written(tmp_path, monkeypatch):
    real_write_text = Path.write_text
    visible = []

    def observe(self, data, *args, **kwargs):
        if self.parent.name == "runs":
            real_write_text(self, data[:10], *args, **kwargs)
            visible.extend(self.parent.glob("*.json"))
        return real_write_text(self, data, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", observe)

    assert run_cli(tmp_path) == 0
    assert visible == []


@posix_only
def test_write_only_evidence_file_is_still_appended(tmp_path):
    (tmp_path / "out").mkdir()
    log = tmp_path / "out" / "evidence.jsonl"
    log.touch()
    log.chmod(0o200)

    assert run_cli(tmp_path) == 0

    log.chmod(0o600)
    assert len(log.read_text(encoding="utf-8").splitlines()) == 1


@posix_only
def test_evidence_can_be_a_named_pipe(tmp_path):
    (tmp_path / "out").mkdir()
    pipe = tmp_path / "out" / "evidence.jsonl"
    os.mkfifo(pipe)
    received = []
    reader = threading.Thread(target=lambda: received.append(pipe.read_bytes()), daemon=True)
    reader.start()

    assert run_cli(tmp_path) == 0

    reader.join(timeout=10)
    assert json.loads(received[0])["success"] is True


@posix_only
def test_filesystem_without_locking_still_records(tmp_path, monkeypatch, caplog):
    def unsupported(*args):
        raise OSError(errno.ENOTSUP, "Operation not supported")

    monkeypatch.setattr(evidence_module.fcntl, "flock", unsupported)

    assert run_cli(tmp_path) == 0
    assert "file locking is unavailable" in caplog.text
    assert len((tmp_path / "out" / "evidence.jsonl").read_text(encoding="utf-8").splitlines()) == 1
