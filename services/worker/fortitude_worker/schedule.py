"""The schedule: which job is due, and the key that makes it due only once.

A schedule never stores local time. It names a wall-clock time and a zone
("20:00 Asia/Kolkata"), and :func:`latest_slot` converts that to a UTC instant
each time it is asked. What goes into ``jobs.run_at`` and ``jobs.dedupe_key`` is
always UTC (CLAUDE.md, Time).

``dedupe_key = "<schedule name>:<slot start, UTC ISO>"``. ``jobs.dedupe_key`` is
unique, so any number of schedulers, restarts and clock re-reads can offer the
same slot and exactly one row exists. A scheduler that was down only catches up
on the **latest** slot, and only within ``grace``: a daily summary is not worth
sending at 3 a.m. because the box was off at 8 p.m.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Any

from fortitude_worker.queue import JobQueue

__all__ = ["Schedule", "Scheduler", "latest_slot"]


@dataclass(frozen=True, slots=True)
class Schedule:
    name: str
    kind: str
    queue: str
    #: Exactly one of ``every`` and ``at`` is set.
    every: timedelta | None = None
    at: time | None = None
    tz: tzinfo = UTC
    #: 0 = Monday. ``None`` means every day. Only with ``at``.
    weekday: int | None = None
    #: How late a slot may still be run. Defaults to the interval, or six hours.
    grace: timedelta | None = None
    payload: Mapping[str, Any] = field(default_factory=dict)
    max_attempts: int = 5

    def __post_init__(self) -> None:
        if (self.every is None) == (self.at is None):
            raise ValueError(f"{self.name}: set exactly one of every / at")
        if self.every is not None and self.every <= timedelta(0):
            raise ValueError(f"{self.name}: every must be positive")
        if self.weekday is not None and (self.at is None or not 0 <= self.weekday <= 6):
            raise ValueError(f"{self.name}: weekday needs `at` and must be 0-6")

    def window(self) -> timedelta:
        if self.grace is not None:
            return self.grace
        return self.every if self.every is not None else timedelta(hours=6)


def latest_slot(schedule: Schedule, now: datetime) -> datetime | None:
    """Start (UTC) of the latest slot at or before ``now``, or ``None`` if too old."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    now = now.astimezone(UTC)
    slot: datetime | None
    if schedule.every is not None:
        step = int(schedule.every.total_seconds())
        epoch = int(now.timestamp())
        slot = datetime.fromtimestamp(epoch - epoch % step, tz=UTC)
    else:
        assert schedule.at is not None
        slot = None
        local_today: date = now.astimezone(schedule.tz).date()
        for back in range(0, 9):
            day = local_today - timedelta(days=back)
            if schedule.weekday is not None and day.weekday() != schedule.weekday:
                continue
            candidate = datetime.combine(day, schedule.at, tzinfo=schedule.tz).astimezone(UTC)
            if candidate <= now:
                slot = candidate
                break
    if slot is None or now - slot > schedule.window():
        return None
    return slot


def dedupe_key(schedule: Schedule, slot: datetime) -> str:
    return f"{schedule.name}:{slot.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')}"


class Scheduler:
    """Offers each due slot to the queue. Safe to run in every worker process."""

    def __init__(self, queue: JobQueue, schedules: Sequence[Schedule]) -> None:
        self._queue = queue
        self._schedules = tuple(schedules)
        self._offered: dict[str, str] = {}  # schedule name -> last key offered, to spare the db

    async def tick(self, now: datetime, queues: Sequence[str] | None = None) -> list[str]:
        """Enqueue what is due. Returns the keys that created a new job."""
        created: list[str] = []
        for sched in self._schedules:
            if queues is not None and sched.queue not in queues:
                continue
            slot = latest_slot(sched, now)
            if slot is None:
                continue
            key = dedupe_key(sched, slot)
            if self._offered.get(sched.name) == key:
                continue
            job_id = await self._queue.enqueue(
                sched.queue,
                sched.kind,
                {**sched.payload, "slot": slot.isoformat()},
                now=now,
                run_at=slot,
                dedupe_key=key,
                max_attempts=sched.max_attempts,
            )
            self._offered[sched.name] = key
            if job_id is not None:
                created.append(key)
        return created
