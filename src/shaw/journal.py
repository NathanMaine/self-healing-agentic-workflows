"""One file per run that says what was about to happen before it happens.

The run file and evidence line are written at the end, so a run cut short would leave no trace of what it did. A
journal that does not end in a "run_finished" entry belongs to a run whose record is incomplete.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from .evidence import _sync, _sync_folder, _write_all


class Journal:
    def __init__(self, run_id: str, path: Path, file: io.FileIO) -> None:
        self.run_id = run_id
        self.path = path
        self._file = file
        self._size = 0
        self.failed = False
        self.has_attempt = False  # once true, a command may have run

    @classmethod
    def create(cls, out_dir: Path, run_id: str) -> Journal:
        """Make a new journal, readable by its owner only because it holds command arguments."""
        runs_dir = out_dir / "runs"
        runs_dir.mkdir(parents=True, exist_ok=True)
        path = runs_dir / f"{run_id}.journal.jsonl"
        file = open(path, "ab", buffering=0, opener=lambda name, flags: os.open(name, flags | os.O_EXCL, 0o600))
        try:
            _sync_folder(runs_dir)
            _sync_folder(out_dir)
        except BaseException:
            file.close()
            path.unlink(missing_ok=True)
            raise
        return cls(run_id, path, file)

    def _check_unchanged(self) -> None:
        """Raise unless the file is still in its place and as long as we left it. A command may have cleaned it up."""
        status = os.fstat(self._file.fileno())
        if status.st_size != self._size or not os.path.samestat(status, os.stat(self.path)):
            raise OSError(f"{self.path} was changed by something else")

    def append(self, entry: dict) -> None:
        """Add an entry with the current time, and return once it is flushed. If that fails, no entry can follow."""
        if self._file.closed:
            raise OSError("the journal is closed")
        if self.failed:
            raise OSError("the journal is incomplete because an earlier entry could not be written")
        self.failed = True  # until it is known to have worked, so that no interruption can slip past
        line = json.dumps({"at": datetime.now(timezone.utc).isoformat(), **entry}).encode("utf-8") + b"\n"
        self._check_unchanged()
        try:
            _write_all(self._file, line)
            _sync(self._file.fileno())
        except BaseException:
            with contextlib.suppress(OSError):
                self._file.truncate(self._size)
            raise
        self._size += len(line)
        self._check_unchanged()
        self.failed = False
        if entry["event"] == "attempt_started":
            self.has_attempt = True

    def discard(self) -> None:
        """Remove the journal of a run that never started a command, if that is still possible."""
        self.close()
        with contextlib.suppress(OSError):
            self.path.unlink(missing_ok=True)

    def close(self) -> None:
        with contextlib.suppress(OSError):  # every entry was flushed when it was written
            self._file.close()
