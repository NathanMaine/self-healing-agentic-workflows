import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

SRC_ROOT = Path(__file__).resolve().parents[1] / "src"
sys.path.append(str(SRC_ROOT))

from shaw import process
from shaw.process import run_command

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX only")


MARK = f"9.{os.getpid()}"  # a sleep that no other process on the machine is running


def run(*argv, timeout_s=20, stop_requested=lambda: False):
    return run_command(list(argv), timeout_s, stop_requested)


def sh(script, *args, **kwargs):
    return run("sh", "-c", script, "sh", *map(str, args), **kwargs)


def test_success_is_reported_with_both_outputs():
    result = sh("echo out; echo err >&2")

    assert (result.status, result.exit_code, result.signal, result.error) == ("exited", 0, None, None)
    assert (result.stdout_tail, result.stderr_tail) == (b"out\n", b"err\n")
    assert result.succeeded


def test_exit_code_and_signal_are_reported():
    failed = sh("exit 7")
    killed = sh("kill -TERM $$")

    assert (failed.status, failed.exit_code, failed.signal, failed.succeeded) == ("exited", 7, None, False)
    assert (killed.status, killed.exit_code, killed.signal, killed.succeeded) == ("exited", None, signal.SIGTERM, False)


def test_duration_is_measured():
    assert 300 <= sh("sleep 0.3").duration_ms < 5000


def test_missing_or_non_executable_command_is_not_started(tmp_path):
    plain = tmp_path / "plain"
    plain.write_text("echo hi\n", encoding="utf-8")

    for command in (str(tmp_path / "missing"), str(plain), "no\0pe"):
        result = run(command)
        assert (result.status, result.exit_code, result.succeeded) == ("not_started", None, False)
        assert result.error


def test_arguments_are_not_interpreted_by_a_shell():
    typed = ["$HOME; rm x", "*", "`id`", "a b", ""]

    result = run(sys.executable, "-c", "import sys; print(sys.argv[1:])", *typed)

    assert result.stdout_tail.decode() == f"{typed}\n"


def test_standard_input_is_empty():
    # In a process of its own, because pytest already replaces standard input.
    script = (
        "import sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from shaw.process import run_command\n"
        "print(run_command(['cat'], 3, lambda: False).status)\n"
    )
    command = [sys.executable, "-B", "-c", script, str(SRC_ROOT)]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as parent:
        assert parent.stdout.read() == "exited\n"  # while the parent's own input is still open


def test_output_written_just_before_the_end_is_kept(monkeypatch):
    def finish_unread(command, *args):
        command.wait(timeout=10)
        return "exited"

    monkeypatch.setattr(process, "_wait", finish_unread)

    assert sh("echo last words").stdout_tail == b"last words\n"


def test_timeout_kills_the_command_and_its_children(tmp_path):
    marker = tmp_path / "marker"

    result = sh('(sleep 1.5; touch "$1") & wait', marker, timeout_s=0.3)

    assert (result.status, result.succeeded) == ("timed_out", False)
    assert result.duration_ms < 1400
    time.sleep(1.7)
    assert not marker.exists()


def test_a_command_that_exits_0_when_told_to_stop_is_still_timed_out():
    result = sh("trap 'exit 0' TERM; sleep 5 & wait", timeout_s=0.3)

    assert (result.status, result.exit_code, result.succeeded) == ("timed_out", 0, False)


def test_a_command_that_ignores_sigterm_is_killed(monkeypatch):
    monkeypatch.setattr(process, "GRACE_SECONDS", 0.3)

    result = sh("trap '' TERM; while :; do sleep 0.1; done", timeout_s=0.3)

    assert (result.status, result.signal) == ("timed_out", signal.SIGKILL)


def test_the_time_limit_holds_while_output_is_streaming():
    result = run("yes", timeout_s=0.5)

    assert result.status == "timed_out"
    assert result.duration_ms < 3000


def test_the_time_limit_holds_once_output_is_closed():
    assert sh("exec >&- 2>&-; sleep 10", timeout_s=0.3).status == "timed_out"


def test_success_with_a_background_child_is_success(tmp_path):
    marker = tmp_path / "marker"

    result = sh('(sleep 1.5; touch "$1") & echo done', marker)

    assert result.succeeded
    assert result.stdout_tail == b"done\n"
    assert result.duration_ms < 1000
    time.sleep(1.7)
    assert not marker.exists()  # what a command leaves behind is stopped with it


def test_a_child_being_started_as_the_command_ends_is_stopped_too(tmp_path):
    # On macOS a single kill misses a process that is being created at that moment, in about one run in ten.
    for number in range(60):
        result = sh(f'(sleep {MARK}; touch "$1") & echo done', tmp_path / str(number))
        assert result.succeeded and result.error is None
        assert result.duration_ms < 900
    left = subprocess.run(["ps", "-A", "-o", "command="], capture_output=True, text=True, check=True).stdout
    assert str(tmp_path) not in left
    assert not [line for line in left.splitlines() if line.strip() == f"sleep {MARK}"]


def test_a_child_that_left_the_group_does_not_hold_up_the_result():
    script = "import os, time\nif os.fork() == 0:\n    os.setsid()\n    time.sleep(4)\nelse:\n    time.sleep(0.3)"

    result = run(sys.executable, "-c", script)

    assert result.succeeded
    assert result.duration_ms < 3000


def test_large_output_keeps_only_the_tail():
    script = (
        "import resource, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from shaw.process import run_command\n"
        "writer = \"import sys\\nfor _ in range(200): sys.stdout.write('x' * 1000000)\\nprint('end')\"\n"
        "result = run_command([sys.executable, '-c', writer], 60, lambda: False)\n"
        "assert result.succeeded and len(result.stdout_tail) == 4096 and result.stdout_tail.endswith(b'xend\\n')\n"
        "print(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)\n"
    )
    done = subprocess.run([sys.executable, "-B", "-c", script, str(SRC_ROOT)], capture_output=True, text=True, timeout=90)

    assert done.returncode == 0, done.stderr
    peak = int(done.stdout) * (1 if sys.platform == "darwin" else 1024)
    assert peak < 100_000_000


def test_stop_request_ends_the_command(tmp_path):
    marker = tmp_path / "marker"
    start = time.monotonic()

    result = sh('(sleep 1.5; touch "$1") & wait', marker, stop_requested=lambda: time.monotonic() - start > 0.3)

    assert (result.status, result.succeeded) == ("interrupted", False)
    time.sleep(1.7)
    assert not marker.exists()


def test_an_exception_while_waiting_kills_the_group(tmp_path):
    marker = tmp_path / "marker"
    calls = []

    def interrupt():
        calls.append(1)
        if len(calls) > 5:
            raise KeyboardInterrupt
        return False

    with pytest.raises(KeyboardInterrupt):
        sh('(sleep 1.5; touch "$1") & wait', marker, stop_requested=interrupt)

    time.sleep(1.7)
    assert not marker.exists()


@pytest.fixture
def ctrl_c():
    """Ctrl-C raises KeyboardInterrupt, even if the tests were started with it ignored."""
    before = signal.signal(signal.SIGINT, signal.default_int_handler)
    yield
    signal.signal(signal.SIGINT, before)


def test_ctrl_c_while_the_command_is_starting_kills_it(tmp_path, monkeypatch, ctrl_c):
    marker = tmp_path / "marker"

    class InterruptedPopen(subprocess.Popen):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            os.kill(os.getpid(), signal.SIGINT)
            time.sleep(0.1)  # long enough for the handler to run in here

    monkeypatch.setattr(process.subprocess, "Popen", InterruptedPopen)

    with pytest.raises(KeyboardInterrupt):
        sh('sleep 1; touch "$1"', marker)

    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler
    time.sleep(1.2)
    assert not marker.exists()


def test_a_second_ctrl_c_during_cleanup_does_not_prevent_it(tmp_path, monkeypatch, ctrl_c):
    marker = tmp_path / "marker"
    real_killpg = os.killpg
    calls = []

    def interrupted_killpg(*args):
        if not calls:
            calls.append(os.kill(os.getpid(), signal.SIGINT))
            time.sleep(0.1)
        real_killpg(*args)

    def interrupt():
        raise KeyboardInterrupt

    monkeypatch.setattr(process.os, "killpg", interrupted_killpg)

    with pytest.raises(KeyboardInterrupt):
        sh('sleep 1; touch "$1"', marker, stop_requested=interrupt)

    assert calls
    time.sleep(1.2)
    assert not marker.exists()


def test_failure_is_seen_when_the_parent_ignores_sigchld():
    # A parent process can hand this setting down. The system then discards exit codes, and Python reports 0.
    script = (
        "import signal, sys\n"
        "signal.signal(signal.SIGCHLD, signal.SIG_IGN)\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from shaw.process import run_command\n"
        "result = run_command(['sh', '-c', 'exit 7'], 10, lambda: False)\n"
        "print(result.exit_code, result.succeeded, signal.getsignal(signal.SIGCHLD) == signal.SIG_IGN)\n"
    )
    done = subprocess.run([sys.executable, "-B", "-c", script, str(SRC_ROOT)], capture_output=True, text=True, timeout=30)

    assert done.stdout == "7 False True\n", done.stderr


def test_a_command_gets_time_to_finish_when_told_to_stop():
    result = sh("trap 'sleep 0.5; echo tidy; exit 0' TERM; while :; do sleep 0.05; done", timeout_s=0.3)

    assert (result.status, result.stdout_tail) == ("timed_out", b"tidy\n")


def test_a_leftover_that_cannot_be_stopped_is_reported(monkeypatch):
    def refused(*args):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(process.os, "killpg", refused)
    monkeypatch.setattr(process, "SETTLE_SECONDS", 0.2)

    result = run("true")

    assert result.succeeded
    assert "could not be stopped" in result.error


def test_killing_a_finished_group_raises_nothing():
    for _ in range(30):
        assert run("true").error is None


@pytest.mark.filterwarnings("ignore:subprocess .* is still running:ResourceWarning")
@pytest.mark.filterwarnings("ignore::pytest.PytestUnraisableExceptionWarning")
def test_a_command_that_cannot_be_stopped_is_reported(monkeypatch):
    real_killpg = os.killpg

    def refused(*args):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(process.os, "killpg", refused)
    monkeypatch.setattr(process, "GRACE_SECONDS", 0.2)
    monkeypatch.setattr(process, "SETTLE_SECONDS", 0.2)

    result = sh("echo $$; exec sleep 20", timeout_s=0.3)
    real_killpg(int(result.stdout_tail), signal.SIGKILL)

    assert (result.status, result.exit_code, result.signal) == ("timed_out", None, None)
    assert "could not be stopped" in result.error
    assert result.duration_ms < 5000


def test_no_file_descriptors_are_left_open():
    folder = "/dev/fd"
    run("true")
    before = len(os.listdir(folder))

    for _ in range(5):
        run("true")
        run("/nonexistent/command")

    assert len(os.listdir(folder)) == before
