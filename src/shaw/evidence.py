from __future__ import annotations

import errno
import io
import json
import logging
import os
import stat
import sys
import time
from pathlib import Path

if sys.platform != "win32":
    import fcntl

LOCK_TIMEOUT_SECONDS = 30.0
_LOCKING_UNSUPPORTED = {errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOLCK, errno.ENOSYS}


def _lock(fd: int, path: Path) -> bool:
    """Lock the file until it is closed. False if this system cannot lock it."""
    if sys.platform != "win32":
        deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"timed out waiting for the lock on {path}") from None
                time.sleep(0.05)
            except OSError as exc:
                if exc.errno not in _LOCKING_UNSUPPORTED:
                    raise
                logging.getLogger(__name__).warning("shaw: warning: file locking is unavailable for %s", path)
                return False
    return False


def _ends_mid_line(path: Path) -> bool:
    try:
        with path.open("rb") as f:
            f.seek(-1, os.SEEK_END)
            return f.read(1) != b"\n"
    except PermissionError:  # a write-only log can still be appended to
        return False


def _write_all(f: io.FileIO, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[f.write(view):]


def _append_line(path: Path, line: str) -> None:
    data = line.encode("utf-8")
    with path.open("ab", buffering=0) as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            _write_all(f, data)  # a pipe or device: nothing to lock, repair, or roll back
            return
        locked = _lock(f.fileno(), path)
        size = os.fstat(f.fileno()).st_size
        # An earlier run may have died mid-write; do not glue this record onto its fragment.
        if size and _ends_mid_line(path):
            data = b"\n" + data
        try:
            _write_all(f, data)
        except BaseException:
            if locked:  # without the lock, truncating could remove another run's record
                f.truncate(size)
            raise


def write_artifacts(run: dict, out_dir: Path) -> tuple[Path, Path]:
    """Write the run file and its evidence line, or raise and leave no run file."""
    runs_dir = out_dir / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)

    run_path = runs_dir / f"{run['run_id']}.json"
    partial_path = run_path.with_suffix(".json.partial")
    evidence_path = out_dir / "evidence.jsonl"
    line = json.dumps({
        "run_id": run["run_id"],
        "workflow_id": run.get("workflow_id"),
        "success": run.get("success", False),
        "simulated": run.get("simulated", True),
        "notes": run.get("notes"),
    }) + "\n"

    try:
        partial_path.write_text(json.dumps(run, indent=2))
        partial_path.replace(run_path)
        _append_line(evidence_path, line)
    except BaseException:  # includes Ctrl-C; always re-raised
        partial_path.unlink(missing_ok=True)
        run_path.unlink(missing_ok=True)
        raise

    return run_path, evidence_path
