import json
import os
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

SRC_ROOT = Path(__file__).resolve().parents[1] / "src"
sys.path.append(str(SRC_ROOT))

from shaw import evidence
from shaw.journal import Journal

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX files and permissions")


def journal_path(out_dir):
    return out_dir / "runs" / "run-1.journal.jsonl"


def entries(out_dir):
    return [json.loads(line) for line in journal_path(out_dir).read_text(encoding="utf-8").splitlines()]


@pytest.fixture
def journal(tmp_path):
    journal = Journal.create(tmp_path / "out", "run-1")
    yield journal
    journal.close()


def test_entries_are_kept_in_order_with_the_time(tmp_path, journal):
    before = datetime.now(timezone.utc)
    journal.append({"event": "attempt_started", "argv": ["echo", "a\nb", "caf\u00e9", "\u2028"]})
    journal.append({"event": "attempt_finished", "exit_code": 0})

    first, second = entries(tmp_path / "out")
    assert journal.run_id == "run-1"
    assert (first["event"], first["argv"]) == ("attempt_started", ["echo", "a\nb", "caf\u00e9", "\u2028"])
    assert (second["event"], second["exit_code"]) == ("attempt_finished", 0)
    assert before <= datetime.fromisoformat(first["at"]) <= datetime.fromisoformat(second["at"])


def test_each_entry_is_flushed_before_append_returns(tmp_path, journal, monkeypatch):
    path = journal_path(tmp_path / "out")
    real_fsync = os.fsync
    flushed = []

    def observe(fd):
        real_fsync(fd)
        if os.path.samestat(os.fstat(fd), os.stat(path)):
            flushed.append(path.read_text(encoding="utf-8").count("\n"))

    monkeypatch.setattr(evidence.os, "fsync", observe)

    journal.append({"event": "one"})
    assert flushed == [1]
    journal.append({"event": "two"})
    assert flushed == [1, 2]


@posix_only
def test_the_new_file_name_is_flushed_on_create(tmp_path, monkeypatch):
    out = tmp_path / "out"
    real_fsync = os.fsync
    flushed = []

    def observe(fd):
        for name, path in (("runs", out / "runs"), ("out", out)):
            if os.path.samestat(os.fstat(fd), os.stat(path)):
                flushed.append((name, journal_path(out).exists()))
        real_fsync(fd)

    monkeypatch.setattr(evidence.os, "fsync", observe)

    Journal.create(out, "run-1").close()

    assert flushed == [("runs", True), ("out", True)]


@posix_only
def test_journal_is_owner_only(tmp_path):
    before = os.umask(0)
    try:
        Journal.create(tmp_path / "out", "run-1").close()
    finally:
        os.umask(before)

    assert stat.S_IMODE(journal_path(tmp_path / "out").stat().st_mode) == 0o600


def test_an_existing_journal_is_never_reused(tmp_path, journal):
    journal.append({"event": "one"})

    with pytest.raises(FileExistsError):
        Journal.create(tmp_path / "out", "run-1")

    assert [entry["event"] for entry in entries(tmp_path / "out")] == ["one"]


def test_create_fails_where_the_folder_cannot_be_made(tmp_path):
    (tmp_path / "out").write_text("a file", encoding="utf-8")

    with pytest.raises(OSError):
        Journal.create(tmp_path / "out", "run-1")


@posix_only
def test_a_journal_that_could_not_be_set_up_is_removed(tmp_path, monkeypatch):
    # Left behind, it would look like a run that was cut short.
    def disk_error(fd):
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(evidence.os, "fsync", disk_error)

    with pytest.raises(OSError):
        Journal.create(tmp_path / "out", "run-1")

    assert list((tmp_path / "out" / "runs").iterdir()) == []


@pytest.mark.parametrize("failure", ["short write", "flush", "interrupt"])
def test_a_failed_entry_is_withdrawn_and_nothing_follows_it(tmp_path, journal, monkeypatch, failure):
    # Otherwise a journal could end in "run finished" with an entry missing before it.
    journal.append({"event": "one"})
    error = KeyboardInterrupt if failure == "interrupt" else OSError

    def fail(*args):
        if failure == "short write":
            os.write(args[0].fileno(), args[1][:10])
        raise error

    with monkeypatch.context() as broken:
        if failure == "short write":
            broken.setattr("shaw.journal._write_all", fail)
        else:
            broken.setattr(evidence.os, "fsync", fail)
        with pytest.raises(error):
            journal.append({"event": "two"})

    with pytest.raises(OSError, match="earlier entry"):
        journal.append({"event": "run_finished"})
    assert [entry["event"] for entry in entries(tmp_path / "out")] == ["one"]


def test_an_entry_that_is_not_json_is_refused_whole(tmp_path, journal):
    with pytest.raises(TypeError):
        journal.append({"event": b"bytes"})

    with pytest.raises(OSError, match="earlier entry"):  # or the journal could end as if nothing were missing
        journal.append({"event": "run_finished"})
    assert entries(tmp_path / "out") == []


@pytest.mark.parametrize("change", ["deleted", "replaced", "emptied", "added to"])
def test_a_journal_changed_by_something_else_takes_no_more_entries(tmp_path, journal, change):
    journal.append({"event": "attempt_started"})
    if change in ("deleted", "replaced"):
        journal.path.unlink()
    if change != "deleted":
        with journal.path.open("w" if change != "added to" else "a", encoding="utf-8") as f:
            f.write("" if change == "emptied" else "other\n")
    left = journal.path.read_bytes() if journal.path.exists() else None

    for event in ("attempt_finished", "run_finished"):
        with pytest.raises(OSError):
            journal.append({"event": event})

    assert (journal.path.read_bytes() if journal.path.exists() else None) == left


def test_a_journal_deleted_while_an_entry_is_flushed_is_noticed(journal, monkeypatch):
    monkeypatch.setattr(evidence.os, "fsync", lambda fd: journal.path.unlink())

    with pytest.raises(OSError):
        journal.append({"event": "attempt_started"})


def test_a_stop_request_is_not_replaced_by_a_failed_clean_up(journal, monkeypatch):
    class Stuck:
        closed = False

        def __init__(self, file):
            self.file = file

        def fileno(self):
            return self.file.fileno()

        def write(self, data):
            raise KeyboardInterrupt

        def truncate(self, size):
            raise OSError(5, "Input/output error")

        def close(self):
            self.file.close()

    journal._file = Stuck(journal._file)

    with pytest.raises(KeyboardInterrupt):
        journal.append({"event": "one"})


def test_append_after_close_fails(journal):
    journal.close()
    journal.close()  # closing twice is harmless

    with pytest.raises(OSError):
        journal.append({"event": "late"})
