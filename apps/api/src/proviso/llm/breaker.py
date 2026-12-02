"""Circuit breaker: stop calling a model that keeps failing, then try again after a cooldown."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Literal

BreakerState = Literal["closed", "open", "half_open"]


class CircuitBreaker:
    def __init__(
        self,
        *,
        failure_threshold: int = 3,
        cooldown_s: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._threshold = failure_threshold
        self._cooldown_s = cooldown_s
        self._clock = clock
        self._failures: dict[str, int] = {}
        self._opened_at: dict[str, float] = {}

    def state(self, key: str) -> BreakerState:
        opened = self._opened_at.get(key)
        if opened is None:
            return "closed"
        return "half_open" if self._clock() - opened >= self._cooldown_s else "open"

    def allow(self, key: str) -> bool:
        """Closed: yes. Open: no. Half-open (cooldown over): let a trial call through."""
        return self.state(key) != "open"

    def record_success(self, key: str) -> None:
        self._failures.pop(key, None)
        self._opened_at.pop(key, None)

    def record_failure(self, key: str) -> None:
        failures = self._failures.get(key, 0) + 1
        self._failures[key] = failures
        if failures >= self._threshold:
            self._opened_at[key] = self._clock()
