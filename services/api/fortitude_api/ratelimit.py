"""A small sliding-window limiter.

Process-local, which is right for the one-box beta (Assumption). The per-account
send ceiling is also enforced from the database for accounts that exist, so a
restart cannot reset it for a real user.
"""

from __future__ import annotations

import math
from collections import defaultdict, deque
from collections.abc import Callable
from datetime import datetime

__all__ = ["Clock", "SlidingWindowLimiter"]

Clock = Callable[[], datetime]


class SlidingWindowLimiter:
    """Allow ``limit`` hits per ``window_seconds`` per key."""

    def __init__(self, limit: int, window_seconds: int, clock: Clock) -> None:
        self._limit = limit
        self._window = window_seconds
        self._clock = clock
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, key: str, now: float) -> deque[float]:
        hits = self._hits[key]
        while hits and now - hits[0] >= self._window:
            hits.popleft()
        return hits

    def check(self, key: str) -> int:
        """Seconds to wait if ``key`` is at its limit, else 0. Does not count."""
        now = self._clock().timestamp()
        hits = self._prune(key, now)
        if len(hits) < self._limit:
            return 0
        return max(1, math.ceil(self._window - (now - hits[0])))

    def count(self, key: str) -> int:
        """Hits for ``key`` inside the current window."""
        return len(self._prune(key, self._clock().timestamp()))

    def hit(self, key: str) -> None:
        now = self._clock().timestamp()
        self._prune(key, now).append(now)

    def take(self, key: str) -> int:
        """Count a hit if allowed. Returns 0 when allowed, else seconds to wait."""
        wait = self.check(key)
        if wait == 0:
            self.hit(key)
        return wait

    def reset(self, key: str) -> None:
        self._hits.pop(key, None)
