"""Turn signals into a request to stop, so that a run cut short is still recorded."""
from __future__ import annotations

import os
import signal
import threading
import time
from typing import Any

# One request can arrive as several signals: zsh sends SIGHUP twice when its terminal window is closed.
ECHO_SECONDS = 0.5


class StopNow(BaseException):
    """A second request to stop. Not an Exception, so that nothing handles it as an ordinary error on the way out."""

    def __str__(self) -> str:
        return "stopped by a second signal"


class StopSignals:
    """While active, the first stop signal is remembered and the second raises StopNow.

    It raises once only, because another signal must not interrupt the clean-up that follows. Once the exit code is
    decided nothing is raised: a second request, or a later one, then ends the process with that code, in case it is
    stuck printing. Signals that follow another within ECHO_SECONDS belong to the same request.
    A signal that was ignored stays ignored, as `nohup` relies on.
    """

    def __init__(self) -> None:
        self.number: int | None = None
        self._last = 0.0  # when the last request came
        self._raised = False
        self._exit_code: int | None = None
        self._before: dict[int, Any] = {}

    def requested(self) -> bool:
        return self.number is not None

    def decide(self, exit_code: int) -> int:
        self._exit_code = exit_code
        return exit_code

    def _receive(self, number: int, frame: Any) -> None:
        now = time.monotonic()
        if self.number is not None and now - self._last < ECHO_SECONDS:
            return
        self._last = now
        if self.number is None:
            self.number = number
        elif self._exit_code is not None:
            os._exit(self._exit_code)
        elif not self._raised:
            self._raised = True
            raise StopNow

    def __enter__(self) -> StopSignals:
        if threading.current_thread() is threading.main_thread():  # no other thread may change handlers
            for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT):
                if signal.getsignal(number) not in (signal.SIG_IGN, None):  # None: not set from Python, so not ours
                    self._before[number] = signal.signal(number, self._receive)
        return self

    def __exit__(self, *exc_info: Any) -> None:
        """Put the handlers back, unless a stop was asked for or the record is incomplete.

        In those cases a signal while Python shuts down must not replace the exit code.
        """
        keep_code = self.number is not None or self._exit_code == 3
        for number, handler in self._before.items():
            signal.signal(number, signal.SIG_IGN if keep_code else handler)
