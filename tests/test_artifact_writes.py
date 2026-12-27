import errno
import io
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

SRC_ROOT = Path(__file__).resolve().parents[1] / "src"
sys.path.append(str(SRC_ROOT))

from shaw import cli
from shaw import evidence as evidence_module
from shaw.cli import main
from shaw.stopping import StopNow


def run_cli(tmp_path):
    workflow = tmp_path / "workflow.yaml"
    workflow.write_text("steps: [{id: a, run: [echo]}]\n", encoding="utf-8")
    return main(["run", "--workflow", str(workflow), "--out", str(tmp_path / "out")])


def left_behind(tmp_path):
    """What is in the runs folder after one run."""
    found = []
    for path in (tmp_path / "out" / "runs").iterdir():
        if path.name.endswith(".journal.jsonl"):
            finished = json.loads(path.read_text(encoding="utf-8").splitlines()[-1])["event"] == "run_finished"
            found.append("finished journal" if finished else "unfinished journal")
        else:
            found.append("run file" if path.suffix == ".json" else path.name)
    return sorted(found)


def test_run_after_a_torn_write_keeps_its_evidence_readable(tmp_path):
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    evidence = out_dir / "evidence.jsonl"
    evidence.write_text('{"run_id": "torn', encoding="utf-8")

    assert run_cli(tmp_path) == 0

    fragment, record = evidence.read_text(encoding="utf-8").splitlines()
    [run_file] = (out_dir / "runs").glob("*.json")
    assert fragment == '{"run_id": "torn'
    assert json.loads(record)["run_id"] == run_file.stem


def test_a_folder_in_place_of_the_log_is_refused_before_anything_runs(tmp_path):
    (tmp_path / "out" / "evidence.jsonl").mkdir(parents=True)

    assert run_cli(tmp_path) == 2
    assert not (tmp_path / "out" / "runs").exists()


def test_failed_run_file_write_leaves_no_part_of_it_behind(tmp_path, monkeypatch):
    # Some filesystems report a full disk only when the data is flushed.
    real_fsync = os.fsync

    def disk_full(fd):
        for partial in (tmp_path / "out" / "runs").glob("*.partial"):
            if os.path.samestat(os.fstat(fd), partial.stat()):
                raise OSError(28, "No space left on device")
        real_fsync(fd)

    monkeypatch.setattr(evidence_module.os, "fsync", disk_full)

    assert run_cli(tmp_path) == 3
    assert left_behind(tmp_path) == ["unfinished journal"]
    assert (tmp_path / "out" / "evidence.jsonl").read_bytes() == b""


def test_an_evidence_line_that_cannot_reach_the_disk_is_withdrawn(tmp_path, monkeypatch):
    (tmp_path / "out").mkdir()
    log = tmp_path / "out" / "evidence.jsonl"
    log.write_text("earlier\n", encoding="utf-8")
    real_fsync = os.fsync

    def fail_for_the_log(fd):
        if os.path.samestat(os.fstat(fd), os.stat(log)):
            raise OSError(5, "Input/output error")
        real_fsync(fd)

    monkeypatch.setattr(evidence_module.os, "fsync", fail_for_the_log)

    assert run_cli(tmp_path) == 3
    assert log.read_text(encoding="utf-8") == "earlier\n"
    assert left_behind(tmp_path) == ["run file", "unfinished journal"]


def test_a_late_error_from_closing_the_log_keeps_both_artifacts(tmp_path, monkeypatch, caplog):
    real_open = Path.open

    class LateError(io.FileIO):
        written = False

        def write(self, data):
            self.written = True
            return super().write(data)

        def close(self):
            was_open = not self.closed
            super().close()
            if was_open and self.written:
                raise OSError(errno.EDQUOT, "Disk quota exceeded")

    def open_log(self, mode="r", *args, **kwargs):
        if self.name == "evidence.jsonl" and mode.startswith("a"):
            return LateError(str(self), mode)
        return real_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_log)

    assert run_cli(tmp_path) == 0
    [run_file] = (tmp_path / "out" / "runs").glob("*.json")
    [line] = (tmp_path / "out" / "evidence.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(line)["run_id"] == run_file.stem
    assert "Disk quota exceeded" in caplog.text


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

# A child inherits ignored signals, for example under nohup or as a background job.
DEFAULT_SIGNALS = (
    "import os, signal\n"
    "signal.signal(signal.SIGINT, signal.default_int_handler)\n"
    "signal.signal(signal.SIGTERM, signal.SIG_DFL)\n"
    "signal.signal(signal.SIGHUP, signal.SIG_DFL)\n"
    # The default SIGQUIT action makes macOS file a crash report and show a "quit unexpectedly" dialog.
    "signal.signal(signal.SIGQUIT, lambda number, frame: os._exit(128 + number))\n"
)


def run_cli_in_subprocess(tmp_path, setup):
    workflow = tmp_path / "workflow.yaml"
    workflow.write_text("steps: [{id: a, run: [echo]}]\n", encoding="utf-8")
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

    assert result.returncode == 3
    assert log.read_text(encoding="utf-8") == "x" * 3999 + "\n"
    assert left_behind(tmp_path) == ["run file", "unfinished journal"]


@posix_only
def test_held_lock_times_out_with_an_error(tmp_path):
    import fcntl

    (tmp_path / "out").mkdir()
    with (tmp_path / "out" / "evidence.jsonl").open("ab") as holder:
        fcntl.flock(holder, fcntl.LOCK_EX)
        result = run_cli_in_subprocess(tmp_path, "evidence.LOCK_TIMEOUT_SECONDS = 0.2")

    assert result.returncode == 3
    assert "timed out waiting for the lock" in result.stderr
    assert left_behind(tmp_path) == ["run file", "unfinished journal"]


def test_without_locking_a_failed_append_is_not_truncated(tmp_path, monkeypatch):
    # Another run may have appended in the meantime, and cutting the log back would remove its line.
    def unsupported(*args):
        raise OSError(errno.ENOTSUP, "Operation not supported")

    real_write_all = evidence_module._write_all

    def write_then_fail(f, data):
        real_write_all(f, data)
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(evidence_module.fcntl, "flock", unsupported)
    monkeypatch.setattr(evidence_module, "_write_all", write_then_fail)

    assert run_cli(tmp_path) == 3
    assert (tmp_path / "out" / "evidence.jsonl").read_bytes().endswith(b"\n")
    assert left_behind(tmp_path) == ["run file", "unfinished journal"]


def test_interrupted_append_keeps_the_run_file(tmp_path, monkeypatch):
    def interrupted(*args):
        raise StopNow

    monkeypatch.setattr(evidence_module, "_append_line", interrupted)

    assert run_cli(tmp_path) == 3
    assert left_behind(tmp_path) == ["run file", "unfinished journal"]


def test_run_file_appears_only_once_its_data_is_on_disk(tmp_path, monkeypatch):
    real_fsync = os.fsync
    seen = []

    def observe(fd):
        names = [path.name for path in (tmp_path / "out" / "runs").iterdir()]
        seen.append([Path(name).suffix for name in names if not name.endswith(".journal.jsonl")])
        real_fsync(fd)

    monkeypatch.setattr(evidence_module.os, "fsync", observe)

    assert run_cli(tmp_path) == 0
    assert next(names for names in seen if names) == [".partial"]  # flushed before it is given its final name


@posix_only
def test_the_new_name_is_flushed_before_the_evidence_line_is(tmp_path, monkeypatch):
    real_fsync, real_write = os.fsync, evidence_module.write_artifacts
    flushed = []

    def write_artifacts(*args):
        flushed.clear()  # the journal has flushed the same folders by now
        paths = real_write(*args)
        flushed.append("done")
        return paths

    def observe(fd):
        out = tmp_path / "out"
        for name, path in (("runs", out / "runs"), ("out", out), ("evidence.jsonl", out / "evidence.jsonl")):
            if os.path.samestat(os.fstat(fd), os.stat(path)):
                flushed.append(name)
        real_fsync(fd)

    monkeypatch.setattr(evidence_module.os, "fsync", observe)
    monkeypatch.setattr(cli, "write_artifacts", write_artifacts)

    assert run_cli(tmp_path) == 0
    assert flushed == ["runs", "out", "evidence.jsonl", "done"]


def recorded(out_dir):
    """The run ids in the run files and in the evidence log."""
    runs = [path.stem for path in (out_dir / "runs").glob("*.json")]
    log = out_dir / "evidence.jsonl"
    lines = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return runs, [json.loads(line)["run_id"] for line in lines]


@posix_only
@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP", "SIGINT", "SIGQUIT"])
def test_a_stop_signal_between_the_two_writes_waits_for_both(tmp_path, name):
    setup = (
        "import os, signal\n"
        f"{DEFAULT_SIGNALS}"
        "append = evidence._append_line\n"
        "def stop_then_append(*args):\n"
        f"    os.kill(os.getpid(), signal.{name})\n"
        "    append(*args)\n"
        "evidence._append_line = stop_then_append"
    )

    result = run_cli_in_subprocess(tmp_path, setup)

    assert result.returncode == 0, result.stderr  # every step had already succeeded, so there was nothing to stop
    runs, lines = recorded(tmp_path / "out")
    assert len(runs) == 1
    assert lines == runs
    assert not list((tmp_path / "out" / "runs").glob("*.partial"))


@posix_only
@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP", "SIGINT", "SIGQUIT"])
def test_a_run_stopped_while_waiting_for_the_lock_keeps_its_run_file(tmp_path, name):
    import fcntl

    workflow = tmp_path / "workflow.yaml"
    workflow.write_text("steps: [{id: a, run: [echo]}]\n", encoding="utf-8")
    script = (
        "import sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from shaw import cli, evidence\n"
        f"{DEFAULT_SIGNALS}"
        "lock = evidence._lock\n"
        "def announce_then_lock(*args):\n"
        "    print('locking', flush=True)\n"
        "    return lock(*args)\n"
        "evidence._lock = announce_then_lock\n"
        "raise SystemExit(cli.main(['run', '--workflow', sys.argv[2], '--out', sys.argv[3]]))\n"
    )
    command = [sys.executable, "-B", "-c", script, str(SRC_ROOT), str(workflow), str(tmp_path / "out")]
    (tmp_path / "out").mkdir()

    with (tmp_path / "out" / "evidence.jsonl").open("ab") as holder:
        fcntl.flock(holder, fcntl.LOCK_EX)
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) as run:
            assert run.stdout.readline() == "locking\n"
            time.sleep(0.2)
            run.send_signal(getattr(signal, name))
            time.sleep(0.2)
            run.send_signal(getattr(signal, name))  # the first one lets the record be finished
            assert run.wait(timeout=20) == 3

    runs, lines = recorded(tmp_path / "out")
    assert (len(runs), lines) == (1, [])
    assert left_behind(tmp_path) == ["run file", "unfinished journal"]


@posix_only
def test_writing_leaves_the_signal_mask_as_it_found_it(tmp_path):
    before = signal.pthread_sigmask(signal.SIG_BLOCK, ())

    assert run_cli(tmp_path) == 0

    assert signal.pthread_sigmask(signal.SIG_BLOCK, ()) == before


@posix_only
@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root can read every file")
@pytest.mark.parametrize("content", ["", '{"run_id": "whole"}\n', '{"run_id": "torn'])
def test_a_log_that_cannot_be_read_is_refused(tmp_path, capsys, content):
    # A torn last line would go unseen, and the new record would be glued onto it.
    (tmp_path / "out").mkdir()
    log = tmp_path / "out" / "evidence.jsonl"
    log.write_text(content, encoding="utf-8")
    log.chmod(0o200)

    assert run_cli(tmp_path) == 2

    log.chmod(0o600)
    assert "cannot be opened for reading and appending" in capsys.readouterr().err
    assert log.read_text(encoding="utf-8") == content
    assert not (tmp_path / "out" / "runs").exists()


@posix_only
@pytest.mark.parametrize("replacement", [None, "", '{"run_id": "newer"}\n', '{"run_id": "torn'])
@pytest.mark.parametrize("content", ["", '{"run_id": "older"}\n'])
def test_a_log_rotated_during_the_wait_for_the_lock_is_opened_again(tmp_path, monkeypatch, content, replacement):
    (tmp_path / "out").mkdir()
    log = tmp_path / "out" / "evidence.jsonl"
    rotated = tmp_path / "out" / "evidence.jsonl.1"
    log.write_text(content, encoding="utf-8")
    real_lock = evidence_module._lock

    def rotate_then_lock(*args):
        if not rotated.exists():
            log.rename(rotated)
            if replacement is not None:
                log.write_text(replacement, encoding="utf-8")
        return real_lock(*args)

    monkeypatch.setattr(evidence_module, "_lock", rotate_then_lock)

    assert run_cli(tmp_path) == 0

    [run_file] = (tmp_path / "out" / "runs").glob("*.json")
    lines = log.read_text(encoding="utf-8").splitlines()
    assert lines[:-1] == (replacement or "").splitlines()
    assert json.loads(lines[-1])["run_id"] == run_file.stem
    assert rotated.read_text(encoding="utf-8") == content


@posix_only
def test_a_log_rotated_just_before_it_is_opened_still_records(tmp_path, monkeypatch):
    (tmp_path / "out").mkdir()
    log = tmp_path / "out" / "evidence.jsonl"
    log.write_text("older\n", encoding="utf-8")
    rotated = log.with_name("evidence.jsonl.1")
    real_stat, real_open = Path.stat, Path.open

    def move_after_the_first_look(self, **kwargs):
        status = real_stat(self, **kwargs)
        if self == log and not os.path.exists(rotated):
            log.rename(rotated)
        return status

    def another_run_writes_first(self, mode="r", *args, **kwargs):
        if self == log and mode.startswith("a") and not os.path.exists(log):
            with real_open(log, "w", encoding="utf-8") as f:
                f.write("newer\n")
        return real_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", move_after_the_first_look)
    monkeypatch.setattr(Path, "open", another_run_writes_first)

    evidence_module.write_artifacts({"run_id": "r1", "success": True}, tmp_path / "out")

    first, record = log.read_text(encoding="utf-8").splitlines()
    assert first == "newer"
    assert json.loads(record)["success"] is True


@posix_only
def test_a_new_log_that_is_created_read_only_is_refused_before_anything_runs(tmp_path):
    result = run_cli_in_subprocess(tmp_path, "import os; os.makedirs(sys.argv[3] + '/runs'); os.umask(0o222)")

    assert result.returncode == 2, result.stderr
    assert list((tmp_path / "out" / "runs").iterdir()) == []


@posix_only
def test_a_linked_log_whose_target_is_rotated_is_opened_again(tmp_path, monkeypatch):
    (tmp_path / "out").mkdir()
    target = tmp_path / "target"
    target.write_text("older\n", encoding="utf-8")
    (tmp_path / "out" / "evidence.jsonl").symlink_to(target)
    real_lock = evidence_module._lock
    moved = tmp_path / "target.1"

    def rotate_then_lock(*args):
        if not moved.exists():
            target.rename(moved)
        return real_lock(*args)

    monkeypatch.setattr(evidence_module, "_lock", rotate_then_lock)

    assert run_cli(tmp_path) == 0
    assert moved.read_text(encoding="utf-8") == "older\n"
    assert json.loads(target.read_text(encoding="utf-8"))["success"] is True


@posix_only
def test_a_log_linked_to_redirected_output_is_recorded(tmp_path):
    # On macOS, looking at /dev/stdout and at the open file gives two different device numbers.
    workflow = tmp_path / "workflow.yaml"
    workflow.write_text("steps: [{id: a, run: [echo]}]\n", encoding="utf-8")
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "evidence.jsonl").symlink_to("/dev/stdout")
    script = (
        "import sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from shaw import cli, evidence\n"
        "evidence.LOCK_TIMEOUT_SECONDS = 1\n"
        "raise SystemExit(cli.main(['run', '--workflow', sys.argv[2], '--out', sys.argv[3]]))\n"
    )
    command = [sys.executable, "-B", "-c", script, str(SRC_ROOT), str(workflow), str(tmp_path / "out")]
    with (tmp_path / "stdout").open("w+b") as stdout:
        result = subprocess.run(command, stdout=stdout, stderr=subprocess.PIPE, text=True, timeout=30, check=False)

    assert result.returncode == 0, result.stderr


@posix_only
def test_a_log_that_keeps_being_replaced_times_out(tmp_path, monkeypatch, capsys):
    log = tmp_path / "out" / "evidence.jsonl"
    real_lock = evidence_module._lock
    moves = []

    def rotate_then_lock(*args):
        moves.append(log.rename(log.with_name(f"old-{len(moves)}")))
        assert len(moves) < 10_000, "never gave up"
        return real_lock(*args)

    monkeypatch.setattr(evidence_module, "_lock", rotate_then_lock)
    monkeypatch.setattr(evidence_module, "LOCK_TIMEOUT_SECONDS", 0.2)

    assert run_cli(tmp_path) == 3
    assert "kept being replaced" in capsys.readouterr().err
    assert left_behind(tmp_path) == ["run file", "unfinished journal"]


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
def test_a_named_pipe_waits_for_its_reader(tmp_path):
    (tmp_path / "out").mkdir()
    pipe = tmp_path / "out" / "evidence.jsonl"
    os.mkfifo(pipe)
    received = []

    def read_later():
        time.sleep(0.5)
        received.append(pipe.read_bytes())

    reader = threading.Thread(target=read_later, daemon=True)
    reader.start()

    assert run_cli(tmp_path) == 0

    reader.join(timeout=5)
    assert received and json.loads(received[0])["success"] is True


@posix_only
def test_filesystem_without_locking_still_records(tmp_path, monkeypatch, caplog):
    def unsupported(*args):
        raise OSError(errno.ENOTSUP, "Operation not supported")

    monkeypatch.setattr(evidence_module.fcntl, "flock", unsupported)

    assert run_cli(tmp_path) == 0
    assert "file locking is unavailable" in caplog.text
    assert len((tmp_path / "out" / "evidence.jsonl").read_text(encoding="utf-8").splitlines()) == 1


@posix_only
def test_a_stalled_pipe_can_still_be_stopped(tmp_path):
    (tmp_path / "out").mkdir()
    pipe = tmp_path / "out" / "evidence.jsonl"
    os.mkfifo(pipe)
    # A reader that never reads, and a pipe already full, so the run blocks on its line.
    reader = os.open(pipe, os.O_RDONLY | os.O_NONBLOCK)
    writer = os.open(pipe, os.O_WRONLY | os.O_NONBLOCK)
    try:
        for size in (65536, 1):
            with pytest.raises(BlockingIOError):
                while True:
                    os.write(writer, b"x" * size)
        workflow = tmp_path / "workflow.yaml"
        workflow.write_text("steps: [{id: a, run: [echo]}]\n", encoding="utf-8")
        script = (
            "import sys\n"
            "sys.path.insert(0, sys.argv[1])\n"
            f"{DEFAULT_SIGNALS}"
            "from shaw import cli\n"
            "raise SystemExit(cli.main(['run', '--workflow', sys.argv[2], '--out', sys.argv[3]]))\n"
        )
        command = [sys.executable, "-B", "-c", script, str(SRC_ROOT), str(workflow), str(tmp_path / "out")]
        with subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as run:
            try:
                deadline = time.monotonic() + 20
                while not list((tmp_path / "out").glob("runs/*.json")) and time.monotonic() < deadline:
                    time.sleep(0.05)
                time.sleep(0.2)
                run.send_signal(signal.SIGTERM)
                time.sleep(0.2)
                run.send_signal(signal.SIGTERM)  # the first one lets the record be finished
                assert run.wait(timeout=10) == 3
            finally:
                run.kill()
    finally:
        os.close(writer)
        os.close(reader)


@posix_only
def test_a_runs_folder_that_cannot_be_listed_still_records(tmp_path):
    runs = tmp_path / "out" / "runs"
    runs.mkdir(parents=True)
    runs.chmod(0o300)
    try:
        assert run_cli(tmp_path) == 0
    finally:
        runs.chmod(0o700)


@posix_only
def test_a_umask_that_makes_new_files_read_only_still_records(tmp_path):
    (tmp_path / "out" / "runs").mkdir(parents=True)
    (tmp_path / "out" / "evidence.jsonl").touch()

    result = run_cli_in_subprocess(tmp_path, "import os; os.umask(0o222)")

    assert result.returncode == 0, result.stderr


def test_a_filesystem_that_cannot_sync_still_records(tmp_path, monkeypatch):
    def unsupported(fd):
        raise OSError(errno.ENOTSUP, "Operation not supported")

    monkeypatch.setattr(evidence_module.os, "fsync", unsupported)

    assert run_cli(tmp_path) == 0
    assert len(list((tmp_path / "out" / "runs").glob("*.json"))) == 1
    assert len((tmp_path / "out" / "evidence.jsonl").read_text(encoding="utf-8").splitlines()) == 1
