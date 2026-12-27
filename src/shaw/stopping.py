"""Turn signals into a request to stop, so that a run cut short is still recorded."""
from __future__ import annotations

import signal
import threading
from typing import Any


class StopNow(BaseException):
    """A second stop signal. Not an Exception, so that nothing handles it as an ordinary error on the way out."""

    def __str__(self) -> str:
        return "stopped by a second signal"


class StopSignals:
    """While active, the first stop signal is remembered and the second raises StopNow.

    It raises once only: another signal must not interrupt the clean-up that follows. A signal that was ignored stays
    ignored, as `nohup` relies on.
    """

    def __init__(self) -> None:
        self.number: int | None = None
        self._raised = False
        self._before: dict[int, Any] = {}

    def requested(self) -> bool:
        return self.number is not None

    def _receive(self, number: int, frame: Any) -> None:
        if self.number is None:
            self.number = number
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
        for number, handler in self._before.items():
            signal.signal(number, handler)
