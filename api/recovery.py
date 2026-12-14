"""Process-local retry gate for optional services."""
import time
from threading import Lock


class RecoveryGate:
    def __init__(self, delay=2, maximum=60):
        self._lock = Lock()
        self._generation = 0
        self._failures = 0
        self._until = 0.
        self._probing = False
        self._delay = delay
        self._maximum = maximum

    def available(self):
        with self._lock:
            return not self._probing and time.monotonic() >= self._until

    def enter(self):
        with self._lock:
            if self._probing or time.monotonic() < self._until:
                return None
            if self._failures:
                self._probing = True
            return self._generation

    def finish(self, ticket, success):
        with self._lock:
            # Late replies from the pre-outage burst must not reset the probe.
            if ticket != self._generation:
                return
            self._probing = False
            if success:
                if self._failures:
                    self._generation += 1
                self._failures = 0
                self._until = 0.
            else:
                self._generation += 1
                delay = min(self._maximum, self._delay * 2 ** min(10, self._failures))
                self._until = time.monotonic() + delay
                self._failures += 1

    def remaining(self):
        with self._lock:
            return max(0., self._until - time.monotonic())
