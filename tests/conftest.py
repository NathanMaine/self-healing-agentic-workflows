import signal

import pytest


@pytest.fixture(autouse=True)
def stop_signals_as_before():
    """A run that was stopped, or not recorded, leaves the stop signals ignored because the process is about to end."""
    names = [name for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGQUIT") if hasattr(signal, name)]
    before = {name: signal.getsignal(getattr(signal, name)) for name in names}
    yield
    for name, handler in before.items():
        signal.signal(getattr(signal, name), handler)
