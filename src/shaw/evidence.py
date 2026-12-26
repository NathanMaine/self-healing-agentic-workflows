from __future__ import annotations

import errno
import hashlib
import io
import json
import logging
import os
import signal
import stat
import sys
import time
from contextlib import contextmanager, nullcontext
from pathlib import Path

if sys.platform != "win32":
    import fcntl

LOCK_TIMEOUT_SECONDS = 30.0
_LOCKING_UNSUPPORTED = {errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOLCK, errno.ENOSYS}
_SYNC_UNSUPPORTED = {errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS}


def _lock(fd: int, path: Path, deadline: float) -> bool:
    """Lock the file until it is closed. False if this system cannot lock it."""
    if sys.platform != "win32":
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


def _look(path: Path) -> os.stat_result | None:
    try:
        return path.stat()
    except FileNotFoundError:
        return None


def _open_for_append(path: Path, mode: str) -> io.FileIO:
    try:
        return path.open(mode, buffering=0)
    except PermissionError as exc:
        if mode == "ab":
            raise
        raise PermissionError(exc.errno, "cannot be opened for reading and appending", str(path)) from None


def _open_log(path: Path, must_be_file: bool) -> tuple[io.FileIO, bool, bool]:
    """Open and lock the log. Returns the file, whether it is a regular file, and whether it is locked."""
    deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS
    while True:
        # A regular file is also read, to see how it ends. A pipe opened for both would never wait for its reader.
        before = _look(path)
        if must_be_file and before and not stat.S_ISREG(before.st_mode):
            raise OSError(f"{path} is no longer a regular file")
        mode = "ab" if before and not stat.S_ISREG(before.st_mode) else "a+b"
        log = _open_for_append(path, mode)
        try:
            opened = os.fstat(log.fileno())
            regular = stat.S_ISREG(opened.st_mode)
            locked = regular and _lock(log.fileno(), path, deadline)
            # Log rotation may have moved the file since. The line belongs in the one now at this path.
            # On macOS /dev/stdout never matches the open file, so an unchanged path counts too.
            now = _look(path)
            if not regular or (now and any(os.path.samestat(now, seen) for seen in (opened, before) if seen)):
                return log, regular, locked
            if time.monotonic() >= deadline:
                raise TimeoutError(f"{path} kept being replaced")
        except BaseException:
            log.close()
            raise
        log.close()
        time.sleep(0.01)


def check_log(out_dir: Path) -> bool:
    """Raise if the log could not be written, before anything is run. Creates the folder and the log if missing.

    Returns whether the log is a regular file, rather than a pipe or device.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "evidence.jsonl"
    if _look(path) is None:
        path.touch()  # and opened below, because the umask can make new files read-only
    found = _look(path)
    if found is None or stat.S_ISREG(found.st_mode):
        _open_for_append(path, "a+b").close()
        return True
    elif stat.S_ISDIR(found.st_mode):
        raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), str(path))
    elif not os.access(path, os.W_OK):  # opening and closing a pipe would tell its reader that the log has ended
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(path))
    return False


def _write_all(f: io.FileIO, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[f.write(view):]


def _sync(fd: int) -> None:
    """Force what was written to disk. A filesystem that cannot is left to do it in its own time."""
    try:
        os.fsync(fd)
    except OSError as exc:
        if exc.errno not in _SYNC_UNSUPPORTED:
            raise


def _sync_folder(path: Path) -> None:
    """Force the names in a folder to disk, where the folder can be opened to do it."""
    if sys.platform == "win32":
        return
    try:
        fd = os.open(path, os.O_RDONLY)
    except PermissionError:  # it can be written to but not listed
        return
    try:
        _sync(fd)
    finally:
        os.close(fd)


def _append_line(f: io.FileIO, data: bytes, locked: bool) -> None:
    status = os.fstat(f.fileno())
    if not stat.S_ISREG(status.st_mode):
        _write_all(f, data)  # a pipe or device: nothing to repair, flush, or roll back
        return
    size = status.st_size
    # An earlier run may have died mid-write; do not glue this record onto its fragment.
    if size:
        f.seek(size - 1)
        if f.read(1) != b"\n":
            data = b"\n" + data
    try:
        _write_all(f, data)
        _sync(f.fileno())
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
        signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT})
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, before)


def write_artifacts(run: dict, out_dir: Path, log_was_file: bool = False) -> tuple[Path, Path]:
    """Write the run file and its evidence line, or raise.

    The run file comes first and is kept if the line fails, even if the log never becomes free: commands have run, and
    it is the only place their output is stored.
    A log that was a regular file when it was checked must still be one, because a command may have replaced it.
    A line that failed is cut back, except where the log cannot be locked: that could remove another run's line.
    """
    runs_dir = out_dir / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)

    run_path = runs_dir / f"{run['run_id']}.json"
    partial_path = run_path.with_suffix(".json.partial")
    evidence_path = out_dir / "evidence.jsonl"
    record = json.dumps(run, indent=2).encode("utf-8")
    data = (json.dumps({
        "run_id": run["run_id"],
        "workflow_id": run.get("workflow_id"),
        "success": run.get("success", False),
        "simulated": run.get("simulated", True),
        "outcome": run.get("outcome"),
        "notes": run.get("notes"),
        "completed_at": run.get("completed_at"),
        "input_sha256": run.get("input_sha256"),
        "run_file_sha256": hashlib.sha256(record).hexdigest(),  # an edited run file no longer matches its line
    }) + "\n").encode("utf-8")

    with _stop_signals_held():
        try:
            # Commands and their output can hold secrets, so only the owner may read them.
            partial_path.unlink(missing_ok=True)  # a command could have put a link here
            with open(partial_path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as f:
                f.write(record)
                f.flush()
                _sync(f.fileno())
            partial_path.replace(run_path)
        except BaseException:  # always re-raised
            partial_path.unlink(missing_ok=True)
            raise
        _sync_folder(runs_dir)

    committed = False
    try:
        log, regular, locked = _open_log(evidence_path, log_was_file)
        with log:
            # A pipe can block for as long as its reader likes, so there a request to stop must get through.
            with _stop_signals_held() if regular else nullcontext():
                _sync_folder(out_dir)  # holds the names of the log and of runs/
                _append_line(log, data, locked)
                committed = True
    except OSError as exc:
        if not committed:
            raise
        # Both are already on disk, so a late error from close() must not make the record look incomplete.
        logging.getLogger(__name__).warning("shaw: warning: closing %s failed: %s", evidence_path, exc)

    return run_path, evidence_path
