"""A TTL cache with a max-stale age, and one outside call per cold key.

Past the TTL a value is refreshed; if the refresh fails the old value stays until
its max-stale age, and its stamp shows its real age. Past max-stale it is hidden
(``None``), which the panels turn into "Not available right now".
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

Clock = Callable[[], datetime]
Loader = Callable[[], Awaitable[tuple[Any, datetime]]]  # payload, as_of


@dataclass(frozen=True, slots=True)
class Cached:
    payload: Any
    as_of: datetime
    fetched_at: datetime
    stale: bool  # served past its TTL because a refresh failed


@dataclass(slots=True)
class _Entry:
    payload: Any
    as_of: datetime
    fetched_at: datetime


class ResearchCache:
    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._entries: dict[tuple[str, str], _Entry] = {}
        self._inflight: dict[tuple[str, str], asyncio.Task[tuple[Any, datetime]]] = {}
        self.hidden_count: dict[str, int] = {}  # source_stale_hidden counter

    async def get(
        self, source: str, key: str, loader: Loader, ttl: timedelta, max_stale: timedelta
    ) -> Cached | None:
        k = (source, key)
        now = self._clock()
        entry = self._entries.get(k)
        if entry is not None and now - entry.fetched_at < ttl:
            return Cached(entry.payload, entry.as_of, entry.fetched_at, False)
        try:
            task = self._inflight.get(k)
            if task is None:
                task = asyncio.ensure_future(loader())
                self._inflight[k] = task
            try:
                payload, as_of = await asyncio.shield(task)
            finally:
                if task.done():
                    self._inflight.pop(k, None)
            fresh = _Entry(payload, as_of, self._clock())
            self._entries[k] = fresh
            return Cached(fresh.payload, fresh.as_of, fresh.fetched_at, False)
        except Exception:
            if entry is not None and now - entry.fetched_at < max_stale:
                return Cached(entry.payload, entry.as_of, entry.fetched_at, True)
            self.hidden_count[source] = self.hidden_count.get(source, 0) + 1
            return None
