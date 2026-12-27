"""Stopping `shaw`: signals, the time limit for a run, and errors nobody expected."""
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

SRC_ROOT = Path(__file__).resolve().parents[1] / "src"
sys.path.append(str(SRC_ROOT))

from shaw import cli, evidence, runner

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="commands run on POSIX only")

STOP_SIGNALS = ["SIGINT", "SIGTERM", "SIGHUP", "SIGQUIT"]
# The parent of the tests may ignore some of these, so set them. SIGQUIT must never act by default: macOS opens a dialog.
SCRIPT = """
import signal, sys
sys.path.insert(0, sys.argv.pop(1))
for name in ("SIGTERM", "SIGHUP"):
    signal.signal(getattr(signal, name), signal.SIG_DFL)
signal.signal(signal.SIGINT, signal.default_int_handler)
signal.signal(signal.SIGQUIT, lambda *args: sys.exit("SIGQUIT was not handled"))
from shaw import cli, evidence
{setup}
sys.exit(cli.main())
"""
SLEEP = 'echo $$ > "$0.tmp"; mv "$0.tmp" "$0"; exec sleep 60'


class Shaw:
    """`shaw run` in a process of its own, in the current folder."""

    def __init__(self, *steps, setup="", options=()):
        Path("w.json").write_text(json.dumps({"steps": list(steps)}), encoding="utf-8")
        self.process = subprocess.Popen(
            [sys.executable, "-B", "-c", SCRIPT.format(setup=setup), str(SRC_ROOT), "run", "--workflow", "w.json", *options],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def send(self, name):
        self.process.send_signal(getattr(signal, name))

    def finish(self, seconds=20):
        """Returns the exit code and what was printed to stderr."""
        try:
            _, err = self.process.communicate(timeout=seconds)
        finally:
            self.process.kill()
        return self.process.returncode, err


def sleeper(name="a", **keys):
    return {"id": name, "run": ["sh", "-c", SLEEP, f"{name}.pid"], **keys}


def touch(name):
    return {"id": name, "run": ["touch", name]}


def wait_for(found, what="it"):
    until = time.monotonic() + 20
    while not found():
        assert time.monotonic() < until, f"{what} never happened"
        time.sleep(0.02)


def pid_of(name="a"):
    wait_for(Path(f"{name}.pid").exists, f"the start of {name}")
    return int(Path(f"{name}.pid").read_text())


def is_running(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def record():
    [path] = Path("out/runs").glob("*.json")
    return json.loads(path.read_text(encoding="utf-8"))


def events():
    return [(event["step_id"], event["attempt"], event["status"], event["reason"]) for event in record()["events"]]


def lines():
    return [json.loads(line) for line in Path("out/evidence.jsonl").read_text(encoding="utf-8").splitlines()]


def journal():
    [path] = Path("out/runs").glob("*.journal.jsonl")
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


def run_here(*steps, options=()):
    Path("w.json").write_text(json.dumps({"steps": list(steps)}), encoding="utf-8")
    return cli.main(["run", "--workflow", "w.json", *options])


@pytest.mark.parametrize("name", STOP_SIGNALS)
def test_each_stop_signal_kills_the_command_and_records_the_run(name):
    shaw = Shaw(sleeper(max_attempts=3), touch("b"))
    pid = pid_of()
    shaw.send(name)
    code, err = shaw.finish()

    assert code == 128 + getattr(signal, name), err
    assert not is_running(pid) and not Path("b").exists()
    assert events() == [("a", 1, "failure", "interrupted"), ("b", None, "skipped", None)]
    assert (record()["outcome"], record()["success"]) == ("interrupted", False)
    assert [line["outcome"] for line in lines()] == ["interrupted"]
    assert (journal()[-2]["reason"], journal()[-1]["event"]) == ("interrupted", "run_finished")
    assert "stopped during step 'a'" in err and "Traceback" not in err


def test_a_stop_between_steps_starts_nothing_else():
    # The command stops shaw and succeeds, so whether the stop is seen during it or after it is a matter of luck.
    code, err = Shaw({"id": "a", "run": ["sh", "-c", "kill -TERM $PPID"]}, touch("b")).finish()

    assert code == 128 + signal.SIGTERM, err
    assert not Path("b").exists()
    assert record()["outcome"] == "interrupted" and events()[-1] == ("b", None, "skipped", None)


def test_a_stop_before_the_first_step_runs_nothing(monkeypatch):
    create = cli.Journal.create

    def create_and_stop(*args):
        signal.raise_signal(signal.SIGTERM)
        return create(*args)

    monkeypatch.setattr(cli.Journal, "create", create_and_stop)

    assert run_here(touch("a")) == 128 + signal.SIGTERM
    assert not Path("a").exists()
    assert events() == [("a", None, "skipped", None)]
    assert record()["notes"] == "stopped before step 'a'"


def test_a_stop_after_the_last_step_does_not_change_the_result(monkeypatch):
    write = cli.write_artifacts
    monkeypatch.setattr(cli, "write_artifacts", lambda *args: signal.raise_signal(signal.SIGTERM) or write(*args))

    assert run_here(touch("a")) == 0
    assert (record()["outcome"], journal()[-1]["event"]) == ("succeeded", "run_finished")


def test_stop_during_retry_wait():
    shaw = Shaw({"id": "a", "run": ["false"], "max_attempts": 2, "retry_delay_s": 60}, touch("b"))
    wait_for(lambda: list(Path("out/runs").glob("*.journal.jsonl")) and journal()[-1]["event"] == "attempt_finished")
    shaw.send("SIGINT")
    code, err = shaw.finish()

    assert code == 128 + signal.SIGINT, err
    assert events() == [("a", 1, "failure", "exit"), ("b", None, "skipped", None)]
    assert (record()["outcome"], record()["notes"]) == ("interrupted", "stopped before attempt 2 of step 'a'")


def test_second_signal_kills_a_command_that_ignores_the_first():
    shaw = Shaw({"id": "a", "run": ["sh", "-c", 'trap "" TERM; echo $$ > a.tmp; mv a.tmp a.pid; while :; do sleep 0.1; done']})
    pid = pid_of()
    shaw.send("SIGINT")
    time.sleep(0.5)
    assert shaw.process.poll() is None
    started = time.monotonic()
    shaw.send("SIGINT")
    code, err = shaw.finish()

    assert time.monotonic() - started < 3  # not the 5 seconds the command would have had
    assert code == 3 and "the record is incomplete" in err and "Traceback" not in err
    assert not is_running(pid)
    assert journal()[-1]["event"] == "attempt_started"


def test_second_signal_stops_a_wait_for_the_lock():
    import fcntl

    Path("out").mkdir()
    with open("out/evidence.jsonl", "ab") as log:
        fcntl.flock(log, fcntl.LOCK_EX)
        shaw = Shaw(touch("a"))
        wait_for(lambda: list(Path("out/runs").glob("*[0-9a-f].json")), "the run file")
        shaw.send("SIGINT")
        time.sleep(0.5)
        assert shaw.process.poll() is None
        shaw.send("SIGINT")
        code, err = shaw.finish(5)

    assert code == 3 and "Traceback" not in err
    assert record()["success"] is True and lines() == []
    assert journal()[-1]["event"] == "attempt_finished"


def test_second_signal_stops_a_blocked_pipe_log():
    Path("out").mkdir()
    os.mkfifo("out/evidence.jsonl")  # nobody reads it, so opening it waits for ever
    shaw = Shaw(touch("a"))
    wait_for(lambda: list(Path("out/runs").glob("*[0-9a-f].json")), "the run file")
    shaw.send("SIGTERM")
    time.sleep(0.5)
    assert shaw.process.poll() is None
    shaw.send("SIGTERM")
    code, err = shaw.finish(5)

    assert code == 3 and "Traceback" not in err


def test_second_signal_waits_for_the_line_to_be_written(monkeypatch, capsys):
    sync, seen = evidence._sync, []

    def stopped_twice(fd):
        if os.path.samestat(os.fstat(fd), os.stat("out/evidence.jsonl")):
            seen.append(1)
            signal.raise_signal(signal.SIGTERM)
            signal.raise_signal(signal.SIGHUP)
        sync(fd)

    monkeypatch.setattr(evidence, "_sync", stopped_twice)

    assert run_here(touch("a")) == 3
    assert seen == [1] and [line["success"] for line in lines()] == [True]
    assert "stopped by a second signal" in capsys.readouterr().err


def test_a_run_under_nohup_survives_sighup():
    setup = "signal.signal(signal.SIGHUP, signal.SIG_IGN)"
    shaw = Shaw({"id": "a", "run": ["sh", "-c", "kill -HUP $PPID; sleep 0.5"]}, touch("b"), setup=setup)
    code, err = shaw.finish()

    assert code == 0, err
    assert Path("b").exists()


def test_signal_handlers_are_put_back():
    before = [signal.getsignal(getattr(signal, name)) for name in STOP_SIGNALS]

    assert run_here(touch("a")) == 0
    assert [signal.getsignal(getattr(signal, name)) for name in STOP_SIGNALS] == before


def test_a_run_outside_the_main_thread_still_works():
    import threading

    codes = []
    thread = threading.Thread(target=lambda: codes.append(run_here(touch("a"))))
    thread.start()
    thread.join(20)
    assert codes == [0]


def test_ctrl_c_while_the_file_is_checked_ends_without_a_traceback(monkeypatch, capsys):
    def interrupted(path):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "load_workflow", interrupted)

    assert run_here(touch("a")) == 130
    assert not Path("out").exists() and "Traceback" not in capsys.readouterr().err


def test_run_time_limit_stops_the_run(capsys):
    started = time.monotonic()

    assert run_here(sleeper(max_attempts=5), touch("b"), options=["--max-seconds", "1"]) == 1
    assert time.monotonic() - started < 10
    assert not is_running(pid_of()) and not Path("b").exists()
    assert events() == [("a", 1, "failure", "time_limit"), ("b", None, "skipped", None)]
    assert record()["outcome"] == "failed"
    assert record()["notes"] == "the run reached its time limit during step 'a'"
    assert record()["notes"] in capsys.readouterr().err


def test_run_time_limit_covers_retry_waits():
    started = time.monotonic()

    assert run_here({"id": "a", "run": ["false"], "max_attempts": 2, "retry_delay_s": 60}, options=["--max-seconds", "1"]) == 1
    assert time.monotonic() - started < 10
    assert events() == [("a", 1, "failure", "exit")]
    assert record()["notes"] == "the run reached its time limit before attempt 2 of step 'a'"


def test_a_step_limit_shorter_than_the_run_limit_is_still_a_timeout():
    assert run_here(sleeper(timeout_s=1), options=["--max-seconds", "30"]) == 1
    assert events() == [("a", 1, "failure", "timeout")]


def test_the_run_limit_is_an_hour_unless_given():
    parse = cli.build_parser().parse_args
    assert parse(["run", "--workflow", "w"]).max_seconds == 3600


@pytest.mark.parametrize("value", ["0", "-1", "1.5", "nan", "inf", "", "604801", "9" * 5000, "\u0663"])
def test_an_unusable_run_limit_is_rejected(value, capsys):
    with pytest.raises(SystemExit) as exit_:
        run_here(touch("a"), options=[f"--max-seconds={value}"])

    assert exit_.value.code == 2
    err = capsys.readouterr().err
    assert "a whole number of seconds from 1 to 604800" in err and len(err) < 1000
    assert not Path("a").exists() and not Path("out").exists()


def test_sigkill_of_shaw_leaves_a_started_entry():
    shaw = Shaw(sleeper())
    pid = pid_of()
    try:
        shaw.process.kill()
        shaw.process.wait(10)

        assert [entry["event"] for entry in journal()] == ["run_started", "attempt_started"]
        assert list(Path("out/runs").glob("*[0-9a-f].json")) == []
    finally:
        os.killpg(pid, signal.SIGKILL)  # nothing else is left to stop it
        shaw.finish()


@pytest.mark.parametrize("where, code", [
    ((cli, "load_workflow"), 2), ((cli, "check_log"), 2), ((cli.Journal, "create"), 2), ((cli, "execute_workflow"), 2),
    ((runner, "run_command"), 3), ((cli, "write_artifacts"), 3),
], ids=lambda value: value[1] if isinstance(value, tuple) else str(value))
@pytest.mark.parametrize("error", [RuntimeError("odd\nthing"), MemoryError(), RecursionError("deep")], ids=repr)
def test_unexpected_error_never_exits_1(monkeypatch, capsys, where, code, error):
    def broken(*args):
        raise error

    monkeypatch.setattr(*where, broken)

    assert run_here(touch("a")) == code
    err = capsys.readouterr().err
    assert f"unexpected {type(error).__name__}" in err and "test_stopping.py:" in err  # says where it came from
    assert ("nothing was run" if code == 2 else "the record is incomplete") in err
    if code == 2:
        assert not list(Path().glob("out/runs/*"))
