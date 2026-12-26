"""Run one command with a time limit, and leave nothing it started behind.

subprocess.run is not enough: after a timeout it leaves the command's own children running, and it reports a command
that finished but left a child holding its output as timed out.
"""
from __future__ import annotations

import contextlib
import os
import selectors
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

TAIL_BYTES = 4096  # how much of the end of each output is kept
GRACE_SECONDS = 5.0  # between asking a command to stop and killing it
SETTLE_SECONDS = 1.0  # for what should be immediate: a killed process going away, the last output arriving
POLL_SECONDS = 0.02


@dataclass(frozen=True)
class CommandResult:
    status: str  # "exited", "timed_out", "interrupted" or "not_started"
    exit_code: int | None = None
    signal: int | None = None  # the signal that ended the command, if one did
    error: str | None = None
    duration_ms: int = 0
    stdout_tail: bytes = b""
    stderr_tail: bytes = b""

    @property
    def succeeded(self) -> bool:
        return self.status == "exited" and self.exit_code == 0


class _Output:
    """Reads both outputs as they arrive, so the command never blocks, and keeps only the end of each."""

    def __init__(self, process: subprocess.Popen) -> None:
        self._selector = selectors.DefaultSelector()
        self._tails = {process.stdout: b"", process.stderr: b""}
        for pipe in self._tails:
            self._selector.register(pipe, selectors.EVENT_READ)

    def read(self, seconds: float) -> bool:
        """Wait up to this long for output and take what is there. False once both outputs have ended."""
        if not self._selector.get_map():
            return False
        for key, _ in self._selector.select(seconds):
            data = os.read(key.fd, 65536)
            if data:
                self._tails[key.fileobj] = (self._tails[key.fileobj] + data)[-TAIL_BYTES:]
            else:
                self._selector.unregister(key.fileobj)
        return True

    def tails(self) -> tuple[bytes, ...]:
        return tuple(self._tails.values())

    def close(self) -> None:
        self._selector.close()
        for pipe in self._tails:
            pipe.close()


def _wait(process: subprocess.Popen, output: _Output, until: float, stop_requested: Callable[[], bool]) -> str:
    while process.poll() is None:
        if stop_requested():
            return "interrupted"
        if time.monotonic() >= until:
            return "timed_out"
        if not output.read(POLL_SECONDS):
            time.sleep(POLL_SECONDS)
    return "exited"


def _signal_group(process: subprocess.Popen, number: int) -> None:
    try:
        os.killpg(process.pid, number)
    except (ProcessLookupError, PermissionError):
        pass  # already gone, or macOS refusing because it has exited. _clear_group reports a real refusal.


def _clear_group(process: subprocess.Popen) -> str | None:
    """Kill what is left in the command's group. Call once the command has been reaped."""
    until = time.monotonic() + SETTLE_SECONDS
    while True:
        try:
            os.killpg(process.pid, signal.SIGKILL)
            if sys.platform != "darwin":
                return None
            # macOS can miss a process that is being created at this moment, so repeat until the group is empty.
            # Elsewhere one kill reaches all, and a container may keep the dead ones listed for good.
            problem = "still running"
        except ProcessLookupError:
            return None
        except PermissionError as exc:  # macOS also says this for a moment about processes that have just exited
            problem = str(exc)
        if time.monotonic() >= until:
            return f"something the command started could not be stopped: {problem}"
        time.sleep(POLL_SECONDS)


class _Signals:
    """Keeps signal handlers from raising at a point where the command would be lost and left running.

    Blocking the signals instead would not do: the command would inherit the block.
    """

    def __init__(self) -> None:
        self._before: dict[int, Any] = {}
        self._received: list[int] = []
        # Only the main thread runs handlers, and only it may change them.
        self._usable = threading.current_thread() is threading.main_thread()

    def _set(self, number: int, handler: Any) -> None:
        self._before[number] = signal.getsignal(number)
        signal.signal(number, handler)

    def count_children(self) -> None:
        """If SIGCHLD is ignored, exit codes are discarded and a failure would look like exit 0."""
        if self._usable and signal.getsignal(signal.SIGCHLD) == signal.SIG_IGN:
            self._set(signal.SIGCHLD, signal.SIG_DFL)

    def hold(self) -> None:
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT):
            if self._usable and number not in self._before and callable(signal.getsignal(number)):
                self._set(number, lambda received, frame: self._received.append(received))

    def release(self) -> None:
        """Put the stop handlers back and pass on what arrived. They may raise from here."""
        for number in [number for number in self._before if number != signal.SIGCHLD]:
            signal.signal(number, self._before.pop(number))
        while self._received:
            signal.raise_signal(self._received.pop(0))

    def restore(self) -> None:
        if signal.SIGCHLD in self._before:
            signal.signal(signal.SIGCHLD, self._before.pop(signal.SIGCHLD))
        self.release()


def run_command(argv: list[str], timeout_s: float, stop_requested: Callable[[], bool]) -> CommandResult:
    """Run a command to its end, its time limit, or a request to stop. POSIX only.

    No shell is involved. A child that moves itself to another session or process group is out of reach and is left running.
    """
    start = time.monotonic()
    signals = _Signals()
    process = output = None
    try:
        signals.count_children()
        signals.hold()
        try:
            process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       start_new_session=True)
        except (OSError, ValueError) as exc:  # ValueError: an argument no command can receive, such as one with a NUL
            return CommandResult("not_started", error=str(exc))
        output = _Output(process)
        signals.release()

        status = _wait(process, output, start + timeout_s, stop_requested)
        for number, seconds in ((signal.SIGTERM, GRACE_SECONDS), (signal.SIGKILL, SETTLE_SECONDS)):
            if process.returncode is None:
                _signal_group(process, number)
                _wait(process, output, time.monotonic() + seconds, lambda: False)
        duration_ms = round((time.monotonic() - start) * 1000)

        if process.returncode is None:
            error = "the command could not be stopped and may still be running"
        else:
            error = _clear_group(process)
        # A child out of reach can hold the output open, so do not wait for its end for ever.
        until = time.monotonic() + SETTLE_SECONDS
        while time.monotonic() < until and output.read(POLL_SECONDS):
            pass
    except BaseException:
        signals.hold()
        if process is not None:
            if process.returncode is None:
                _signal_group(process, signal.SIGKILL)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    process.wait(SETTLE_SECONDS)
            if process.returncode is not None:
                _clear_group(process)
        raise
    finally:
        if output is not None:
            output.close()
        signals.restore()

    code = process.returncode
    ended_by_signal = code is not None and code < 0
    return CommandResult(status, None if ended_by_signal else code, -code if ended_by_signal else None, error,
                         duration_ms, *output.tails())
