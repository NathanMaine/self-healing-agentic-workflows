"""`shaw run` from the workflow file to the exit code, with real commands."""
import json
import os
import stat
import sys
from pathlib import Path

import pytest

SRC_ROOT = Path(__file__).resolve().parents[1] / "src"
sys.path.append(str(SRC_ROOT))

from shaw import cli, evidence, journal, runner

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="commands run on POSIX only")

FLAKY = 'test -e "$1" && exit 0; touch "$1"; echo not yet >&2; exit 3'


class Run:
    def __init__(self, code, out):
        self.code, self.out = code, out
        self.records = [json.loads(path.read_text(encoding="utf-8")) for path in (out / "runs").glob("*.json")]
        self.lines = self._lines(out / "evidence.jsonl")
        self.journals = [self._lines(path) for path in (out / "runs").glob("*.journal.jsonl")]

    @staticmethod
    def _lines(path):
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []

    @property
    def events(self):
        [record] = self.records
        return [(event["step_id"], event["attempt"], event["status"], event["reason"]) for event in record["events"]]

    @property
    def journal(self):
        [entries] = self.journals
        return [entry["event"] for entry in entries]


def write(*steps, **workflow):
    Path("workflow.json").write_text(json.dumps({**workflow, "steps": list(steps)}), encoding="utf-8")
    return "workflow.json"


@pytest.fixture
def shaw(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def run(*steps, **workflow):
        return Run(cli.main(["run", "--workflow", write(*steps, **workflow), "--out", "out"]), tmp_path / "out")

    return run


def touch(name):
    return {"id": name, "run": ["touch", name]}


def fail_writes_to(monkeypatch, name, after=0):
    """Make flushing one file fail, as a full disk does, once it has worked this many times."""
    real_fsync, seen = os.fsync, []

    def fsync(fd):
        for path in Path("out").rglob("*"):
            if path.name.endswith(name) and path.is_file() and os.path.samestat(os.fstat(fd), path.stat()):
                seen.append(1)
                if len(seen) > after:
                    raise OSError(28, "No space left on device")
        real_fsync(fd)

    monkeypatch.setattr(evidence.os, "fsync", fsync)


def test_successful_workflow_exits_0_with_real_events(shaw):
    result = shaw({"id": "a", "name": "First", "run": ["touch", "made"]}, {"run": ["echo", "secret"]}, id="w", name="W")

    assert result.code == 0
    assert Path("made").exists()
    assert result.events == [("a", 1, "success", "exit"), ("step-2", 1, "success", "exit")]
    [record], [line] = result.records, result.lines
    assert (record["schema_version"], record["outcome"], record["success"], record["simulated"]) == (2, "succeeded", True, False)
    assert (record["workflow_id"], record["workflow_name"]) == ("w", "W")
    first, second = record["events"]
    assert (first["step_name"], first["argv"], first["exit_code"], first["signal"]) == ("First", ["touch", "made"], 0, None)
    assert first["duration_ms"] >= 0 and second["step_name"] is None
    assert "stdout_tail" not in second  # output is kept for failures only
    assert (line["run_id"], line["outcome"], line["success"], line["simulated"]) == (record["run_id"], "succeeded", True, False)
    assert result.journal == ["run_started", "attempt_started", "attempt_finished", "attempt_started", "attempt_finished",
                              "run_finished"]


def test_failing_step_exits_1_and_later_steps_are_skipped(shaw, capsys):
    result = shaw({"id": "a", "run": ["sh", "-c", "echo out; echo err >&2; exit 7"]}, touch("b"), touch("c"))

    assert result.code == 1
    assert not Path("b").exists() and not Path("c").exists()
    assert result.events == [("a", 1, "failure", "exit"), ("b", None, "skipped", None), ("c", None, "skipped", None)]
    [record] = result.records
    failed = record["events"][0]
    assert (failed["exit_code"], failed["stdout_tail"], failed["stderr_tail"]) == (7, "out\n", "err\n")
    assert (record["outcome"], record["success"]) == ("failed", False)
    assert record["notes"] == "step 'a' failed after 1 attempt"
    assert (result.lines[0]["outcome"], result.lines[0]["notes"]) == ("failed", record["notes"])
    assert record["notes"] in capsys.readouterr().err
    assert result.journal[-1] == "run_finished"


def test_flaky_step_records_two_real_attempts(shaw):
    result = shaw({"id": "a", "run": ["sh", "-c", FLAKY, "sh", "state"], "max_attempts": 3}, touch("b"))

    assert result.code == 0
    assert result.events == [("a", 1, "failure", "exit"), ("a", 2, "success", "exit"), ("b", 1, "success", "exit")]
    assert result.records[0]["events"][0]["stderr_tail"] == "not yet\n"


def test_no_retry_without_max_attempts(shaw):
    assert shaw({"id": "a", "run": ["sh", "-c", FLAKY, "sh", "state"]}).events == [("a", 1, "failure", "exit")]


def test_attempts_stop_at_the_limit(shaw):
    result = shaw({"id": "a", "run": ["sh", "-c", "echo x >> count; exit 1"], "max_attempts": 3})

    assert result.code == 1
    assert Path("count").read_text() == "x\nx\nx\n"
    assert result.records[0]["notes"] == "step 'a' failed after 3 attempts"


def test_the_retry_delay_is_waited(shaw):
    result = shaw({"id": "a", "run": ["false"], "max_attempts": 2, "retry_delay_s": 1})

    first, second = [entry["at"] for entry in result.journals[0] if entry["event"] == "attempt_started"]
    parse = runner.datetime.fromisoformat
    assert 1 <= (parse(second) - parse(first)).total_seconds() < 3


def test_a_step_that_takes_too_long_is_stopped(shaw):
    result = shaw({"id": "a", "run": ["sleep", "20"], "timeout_s": 1})

    assert (result.code, result.events) == (1, [("a", 1, "failure", "timeout")])


def test_a_command_that_cannot_start_is_not_retried(shaw, capsys):
    result = shaw({"id": "a", "run": ["./missing"], "max_attempts": 5}, touch("b"))

    assert result.code == 1
    assert result.events == [("a", 1, "failure", "not_started"), ("b", None, "skipped", None)]
    assert "No such file" in result.records[0]["events"][0]["error"]
    assert "No such file" in capsys.readouterr().err


def test_output_that_is_not_text_is_still_recorded(shaw):
    result = shaw({"run": ["sh", "-c", r"printf 'a\377\000\033b'; exit 1"]})

    assert result.records[0]["events"][0]["stdout_tail"] == "a\ufffd\0\x1bb"


@pytest.mark.parametrize("bad, message", [
    ({"run": "echo c"}, "step 3 'run' must be a list"),
    ({"id": "c"}, "step 3 needs 'run'"),
    ({"run": ["true"], "timeout": 5}, "step 3 has an unsupported key 'timeout'"),
])
def test_invalid_last_step_means_nothing_runs(shaw, capsys, bad, message):
    result = shaw(touch("a"), touch("b"), bad)

    assert result.code == 2
    assert message in capsys.readouterr().err
    assert not Path("a").exists() and not result.out.exists()


def test_an_unsupported_workflow_key_is_rejected(shaw, capsys):
    assert shaw(touch("a"), **{"x" * 5000: 1}).code == 2

    err = capsys.readouterr().err
    assert f"the workflow has an unsupported key '{'x' * 50}...'" in err and len(err) < 300
    assert not Path("a").exists()


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root can write everywhere")
@pytest.mark.parametrize("prepare", [
    lambda out: out.write_text("a file"),
    lambda out: (out / "evidence.jsonl").mkdir(parents=True),
    lambda out: (out.mkdir(), out.chmod(0o500)),
    lambda out: ((out / "runs").mkdir(parents=True), (out / "runs").chmod(0o500)),
    lambda out: (out.mkdir(), (out / "evidence.jsonl").touch(0o400)),
    lambda out: (out.mkdir(), (out / "evidence.jsonl").touch(0o200)),
    lambda out: (out.mkdir(), os.mkfifo(out / "evidence.jsonl", 0o400)),
], ids=["out-is-a-file", "log-is-a-folder", "out-read-only", "runs-read-only", "log-read-only", "log-write-only", "pipe-read-only"])
def test_unwritable_output_means_nothing_runs(tmp_path, monkeypatch, prepare):
    monkeypatch.chdir(tmp_path)
    out = Path("out")
    prepare(out)
    try:
        code = cli.main(["run", "--workflow", write(touch("a")), "--out", "out"])
    finally:
        if out.is_dir():
            out.chmod(0o700)

    assert code == 2
    assert not Path("a").exists()


@pytest.mark.parametrize("after", [0, 1])
def test_journal_failure_before_an_attempt_stops_the_run(shaw, monkeypatch, after):
    fail_writes_to(monkeypatch, ".journal.jsonl", after)

    result = shaw(touch("a"))

    assert result.code == 2
    assert not Path("a").exists()
    assert list((result.out / "runs").iterdir()) == []  # nothing ran, so nothing says that something did


@pytest.mark.parametrize("after, ran", [(2, 1), (3, 1), (4, 2)])
def test_journal_failure_after_an_attempt_exits_3_and_starts_nothing_else(shaw, monkeypatch, capsys, after, ran):
    fail_writes_to(monkeypatch, ".journal.jsonl", after)

    result = shaw(touch("a"), touch("b"), touch("c"))

    assert result.code == 3
    assert [name for name in "abc" if Path(name).exists()] == list("abc"[:ran])
    assert "run_finished" not in result.journal
    assert [event[:3] for event in result.events if event[2] == "success"] == [(name, 1, "success") for name in "abc"[:ran]]
    assert result.records[0]["success"] is False
    assert "journal" in result.records[0]["notes"]
    assert "the record is incomplete" in capsys.readouterr().err


def test_log_failure_after_execution_exits_3_and_keeps_run_file_and_journal(shaw, monkeypatch, capsys):
    fail_writes_to(monkeypatch, "evidence.jsonl")

    result = shaw({"id": "a", "run": ["sh", "-c", "echo why >&2; exit 1"]})

    assert result.code == 3  # wins over 1
    assert result.lines == []
    assert result.records[0]["events"][0]["stderr_tail"] == "why\n"
    assert result.journal == ["run_started", "attempt_started", "attempt_finished"]
    err = capsys.readouterr().err
    assert "the record is incomplete" in err and ".journal.jsonl" in err


def test_run_file_failure_after_execution_exits_3_and_keeps_the_journal(shaw, monkeypatch):
    fail_writes_to(monkeypatch, ".partial")

    result = shaw(touch("a"))

    assert (result.code, result.records, result.lines) == (3, [], [])
    assert result.journal == ["run_started", "attempt_started", "attempt_finished"]
    assert len(list((result.out / "runs").iterdir())) == 1


def test_an_error_while_a_command_runs_is_never_called_nothing_ran(shaw, monkeypatch):
    def broken(*args):
        raise OSError(24, "Too many open files")

    monkeypatch.setattr(runner, "run_command", broken)

    result = shaw(touch("a"))

    assert result.code == 3
    assert result.journal == ["run_started", "attempt_started"]


def test_a_pipe_log_is_not_opened_by_the_check(shaw):
    import threading

    Path("out").mkdir()
    os.mkfifo("out/evidence.jsonl")
    received = []
    reader = threading.Thread(target=lambda: received.append(Path("out/evidence.jsonl").read_bytes()), daemon=True)
    reader.start()

    assert shaw(touch("a")).code == 0
    reader.join(timeout=10)
    assert json.loads(received[0])["success"] is True


def test_commands_run_in_the_invocation_folder(shaw, tmp_path):
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "w.json").write_text('{"steps": [{"run": ["touch", "here"]}]}')

    assert cli.main(["run", "--workflow", "elsewhere/w.json", "--out", "out"]) == 0
    assert (tmp_path / "here").exists()


def test_output_and_argv_stay_out_of_the_evidence_log(shaw):
    shaw({"id": "a", "run": ["sh", "-c", "echo printed-secret; exit 1", "typed-secret"]})

    assert "secret" not in Path("out/evidence.jsonl").read_text()
    [journal_file] = Path("out/runs").glob("*.journal.jsonl")
    assert "printed-secret\\n" not in journal_file.read_text()  # the arguments are there, the output is not
    assert "_tail" not in journal_file.read_text()


def test_records_are_readable_by_their_owner_only(shaw):
    before = os.umask(0)
    try:
        result = shaw(touch("a"))
    finally:
        os.umask(before)

    modes = {path.name.split(".", 1)[1]: stat.S_IMODE(path.stat().st_mode) for path in (result.out / "runs").iterdir()}
    assert modes == {"json": 0o600, "journal.jsonl": 0o600}


def test_run_is_refused_on_windows(shaw, monkeypatch, capsys):
    monkeypatch.setattr(cli.sys, "platform", "win32")

    result = shaw(touch("a"))

    assert result.code == 2
    assert "not supported on Windows" in capsys.readouterr().err
    assert not Path("a").exists() and not result.out.exists()


def test_a_leftover_that_could_not_be_stopped_is_reported(shaw, monkeypatch, capsys):
    from shaw.process import CommandResult

    monkeypatch.setattr(runner, "run_command", lambda *args: CommandResult("exited", 0, error="something is still running"))

    result = shaw(touch("a"))

    assert result.code == 0
    assert result.records[0]["events"][0]["error"] == "something is still running"
    assert "step 'a': something is still running" in capsys.readouterr().err


def test_an_attempt_that_could_not_be_stopped_is_not_repeated(shaw, monkeypatch, capsys):
    from shaw.process import CommandResult

    monkeypatch.setattr(runner, "run_command", lambda *args: CommandResult("timed_out", error="it may still be running"))

    result = shaw({"id": "a", "run": ["x"], "max_attempts": 3})

    assert (result.code, result.events) == (1, [("a", 1, "failure", "timeout")])
    assert "step 'a' was not tried again: it may still be running" in capsys.readouterr().err


@pytest.mark.parametrize("swap", ["ln -sf /dev/null out/evidence.jsonl",
                                  "rm out/evidence.jsonl; mkfifo out/evidence.jsonl"])
def test_a_log_swapped_for_something_else_during_the_run_is_noticed(shaw, capsys, swap):
    # The line would be lost in one, and wait for ever in the other.
    result = shaw({"id": "a", "run": ["sh", "-c", swap]})

    assert result.code == 3
    assert "no longer a regular file" in capsys.readouterr().err
    assert len(result.records) == 1 and "run_finished" not in result.journal


@pytest.mark.parametrize("plant", ["ln -s ../../target", "touch"])
def test_a_planted_partial_file_is_not_written_through(shaw, plant):
    Path("target").write_text("untouched")

    result = shaw({"id": "a", "run": ["sh", "-c", f'for j in out/runs/*.journal.jsonl; do {plant} "${{j%.journal.jsonl}}.json.partial"; done']})

    assert result.code == 0
    assert Path("target").read_text() == "untouched"
    [run_file] = [path for path in Path("out/runs").glob("*.json")]
    assert not run_file.is_symlink() and stat.S_IMODE(run_file.stat().st_mode) == 0o600


def test_the_reason_the_journal_failed_is_shown_even_if_the_step_succeeded(shaw, monkeypatch, capsys):
    fail_writes_to(monkeypatch, ".journal.jsonl", after=2)

    result = shaw(touch("a"))

    assert result.code == 3
    assert (result.records[0]["outcome"], result.records[0]["success"]) == ("succeeded", True)
    assert "No space left on device" in capsys.readouterr().err


def test_a_late_error_from_closing_the_journal_changes_nothing(shaw, monkeypatch):
    class LateError:
        def __init__(self, file):
            self.file = file

        def __getattr__(self, name):
            return getattr(self.file, name)

        def close(self):
            self.file.close()
            raise OSError(69, "Disk quota exceeded")

    create = journal.Journal.create

    def create_with_late_error(*args):
        made = create(*args)
        made._file = LateError(made._file)
        return made

    monkeypatch.setattr(cli.Journal, "create", create_with_late_error)

    assert shaw(touch("a")).code == 0


def test_a_journal_that_cannot_be_removed_still_means_nothing_ran(shaw, monkeypatch):
    fail_writes_to(monkeypatch, ".journal.jsonl")
    real_unlink = Path.unlink

    def unlink(self, **kwargs):
        if self.name.endswith(".journal.jsonl"):
            raise PermissionError(13, "Permission denied")
        real_unlink(self, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink)

    assert shaw(touch("a")).code == 2
    assert not Path("a").exists()


def test_the_journal_is_closed_after_the_run(shaw, monkeypatch):
    made = []
    create = journal.Journal.create
    monkeypatch.setattr(cli.Journal, "create", lambda *args: made.append(create(*args)) or made[0])

    shaw(touch("a"))

    assert made[0]._file.closed
