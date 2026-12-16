"""Polling for a state that comes in its own time, e.g. a server after a reboot."""

import time
from collections.abc import Callable


def wait_until(check: Callable[[], bool], *, timeout: float, interval: float) -> bool:
    """Call `check` every `interval` seconds until it is true; False once `timeout` passed."""
    deadline = time.monotonic() + timeout
    while not check():
        if time.monotonic() >= deadline:
            return False
        time.sleep(interval)
    return True
