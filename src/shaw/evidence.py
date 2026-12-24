from __future__ import annotations

import errno
import io
import json
import logging
import os
import signal
import stat
import sys
import time
from contextlib import contextmanager
from pathlib import Path

if sys.platform != "win32":
    import fcntl

LOCK_TIMEOUT_SECONDS = 30.0
_LOCKING_UNSUPPORTED = {errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOLCK, errno.ENOSYS}
_FOLDER_SYNC_UNSUPPORTED = {errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP}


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


def _sync(path: Path) -> None:
    """Flush a file, or a folder's list of names, to disk."""
    folder = path.is_dir()
    if folder and sys.platform == "win32":  # a folder cannot be opened there
        return
    fd = os.open(path, os.O_RDONLY if folder else os.O_RDWR)
    try:
        os.fsync(fd)
    except OSError as exc:
        if not (folder and exc.errno in _FOLDER_SYNC_UNSUPPORTED):
            raise
    finally:
        os.close(fd)


def _append_line(f: io.FileIO, path: Path, data: bytes, locked: bool) -> None:
    status = os.fstat(f.fileno())
    if not stat.S_ISREG(status.st_mode):
        _write_all(f, data)  # a pipe or device: nothing to repair, flush, or roll back
        return
    size = status.st_size
    # An earlier run may have died mid-write; do not glue this record onto its fragment.
    if size and _ends_mid_line(path):
        data = b"\n" + data
    try:
        _write_all(f, data)
        os.fsync(f.fileno())
    except BaseException:
        if locked:  # without the lock, truncating could remove another run's record
            f.truncate(size)
        raise


@contextmanager
def _stop_signals_held():
    """Make a request to stop wait until the block ends. A forced kill cannot be held."""
    if not hasattr(signal, "pthread_sigmask"):  # Windows
        yield
        return
    before = signal.pthread_sigmask(signal.SIG_BLOCK, ())
    try:
        signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT, signal.SIGTERM, signal.SIGHUP})
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, before)


def write_artifacts(run: dict, out_dir: Path) -> tuple[Path, Path]:
    """Write the run file and its evidence line, or raise and leave neither."""
    runs_dir = out_dir / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)

    run_path = runs_dir / f"{run['run_id']}.json"
    partial_path = run_path.with_suffix(".json.partial")
    evidence_path = out_dir / "evidence.jsonl"
    record = json.dumps(run, indent=2)
    data = (json.dumps({
        "run_id": run["run_id"],
        "workflow_id": run.get("workflow_id"),
        "success": run.get("success", False),
        "simulated": run.get("simulated", True),
        "notes": run.get("notes"),
    }) + "\n").encode("utf-8")

    committed = False
    try:
        with evidence_path.open("ab", buffering=0) as log:
            # Any wait for another run happens here, before anything is published.
            locked = stat.S_ISREG(os.fstat(log.fileno()).st_mode) and _lock(log.fileno(), evidence_path)
            with _stop_signals_held():
                try:
                    partial_path.write_text(record, encoding="utf-8")
                    _sync(partial_path)
                    partial_path.replace(run_path)
                    _sync(runs_dir)
                    _append_line(log, evidence_path, data, locked)
                    committed = True
                except BaseException:  # always re-raised
                    partial_path.unlink(missing_ok=True)
                    run_path.unlink(missing_ok=True)
                    raise
    except OSError as exc:
        if not committed:
            raise
        # Both are already on disk, so a late error from close() must not take back only one of them.
        logging.getLogger(__name__).warning("shaw: warning: closing %s failed: %s", evidence_path, exc)

    return run_path, evidence_path
