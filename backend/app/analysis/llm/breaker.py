"""Circuit breaker: stop calling a provider that keeps failing (FSR ANA-014, REL-002).

closed     calls go through; consecutive failures are counted.
open       after ``failure_threshold`` consecutive failures, calls are refused at once
           for ``cooldown_seconds`` so staff are not kept waiting on timeouts.
half-open  after the cooldown ONE trial call is allowed. Success closes the breaker;
           failure opens it again.
"""

from __future__ import annotations

import threading
import time
from typing import Callable

from ..errors import DependencyUnavailable


class CircuitBreaker:
    def __init__(self, *, failure_threshold: int = 5, cooldown_seconds: float = 60.0,
                 clock: Callable[[], float] = time.monotonic):
        self.failure_threshold = failure_threshold
        self.cooldown_seconds = cooldown_seconds
        self.clock = clock
        self._failures = 0
        self._opened_at: float | None = None
        self._trial_in_flight = False
        self._lock = threading.Lock()

    @property
    def state(self) -> str:
        with self._lock:
            return self._state_locked()

    def _state_locked(self) -> str:
        if self._opened_at is None:
            return "closed"
        if self.clock() - self._opened_at >= self.cooldown_seconds:
            return "half-open"
        return "open"

    def before_call(self) -> None:
        with self._lock:
            state = self._state_locked()
            if state == "open" or (state == "half-open" and self._trial_in_flight):
                raise DependencyUnavailable(
                    "The language model is temporarily paused after repeated failures.")
            if state == "half-open":
                self._trial_in_flight = True

    def record_success(self) -> None:
        with self._lock:
            self._failures, self._opened_at, self._trial_in_flight = 0, None, False

    def record_failure(self) -> None:
        with self._lock:
            self._failures += 1
            self._trial_in_flight = False
            if self._failures >= self.failure_threshold or self._opened_at is not None:
                self._opened_at = self.clock()
