"""An in-memory ``JobQueue`` for unit tests of the runner and the scheduler.

It mirrors the semantics of ``PgQueue`` (dedupe keys, lock ownership, backoff,
dead-lettering) closely enough to test the code that sits on top of a queue.
It proves nothing about concurrency or SQL; ``tests/pg`` does that against
Postgres.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from fortitude_worker.queue import Job, backoff_delay


@dataclass
class _Row:
    job: Job
    status: str = "queued"
    run_at: datetime | None = None
    locked_at: datetime | None = None
    last_error: str | None = None
    dedupe_key: str | None = None


@dataclass
class MemoryQueue:
    rows: list[_Row] = field(default_factory=list)
    _next: int = 1

    async def enqueue(
        self,
        queue: str,
        kind: str,
        payload: Mapping[str, Any] | None = None,
        *,
        now: datetime,
        run_at: datetime | None = None,
        dedupe_key: str | None = None,
        max_attempts: int = 5,
        priority: int = 0,
        user_id: UUID | None = None,
    ) -> int | None:
        if dedupe_key is not None and any(r.dedupe_key == dedupe_key for r in self.rows):
            return None
        job = Job(self._next, queue, kind, dict(payload or {}), user_id, 0, max_attempts)
        self._next += 1
        self.rows.append(_Row(job, run_at=run_at or now, dedupe_key=dedupe_key))
        return job.id

    async def claim(
        self, queues: Sequence[str], worker_id: str, *, now: datetime, limit: int = 1
    ) -> list[Job]:
        out: list[Job] = []
        for r in self.rows:
            if len(out) >= limit:
                break
            if r.status == "queued" and r.job.queue in queues and (r.run_at or now) <= now:
                r.job = replace(r.job, attempts=r.job.attempts + 1, locked_by=worker_id)
                r.status, r.locked_at = "running", now
                out.append(r.job)
        return out

    def _held(self, job: Job) -> _Row | None:
        for r in self.rows:
            if r.job.id == job.id and r.status == "running" and r.job.locked_by == job.locked_by:
                return r
        return None

    async def complete(self, job: Job, *, now: datetime, note: str | None = None) -> bool:
        r = self._held(job)
        if r is None:
            return False
        r.status, r.last_error = "done", note
        return True

    async def fail(
        self, job: Job, error: str, *, now: datetime, permanent: bool = False
    ) -> str | None:
        r = self._held(job)
        if r is None:
            return None
        r.last_error = error
        if permanent or r.job.attempts >= r.job.max_attempts:
            r.status = "dead"
        else:
            r.status, r.run_at = "queued", now + backoff_delay(r.job.attempts)
        return r.status

    async def reap(self, *, now: datetime, lock_timeout: timedelta) -> list[tuple[int, str]]:
        out: list[tuple[int, str]] = []
        for r in self.rows:
            if (
                r.status == "running"
                and r.locked_at is not None
                and r.locked_at < now - lock_timeout
            ):
                r.status = "dead" if r.job.attempts >= r.job.max_attempts else "queued"
                r.run_at = now
                out.append((r.job.id, r.status))
        return out

    def status_of(self, job_id: int) -> str:
        return next(r.status for r in self.rows if r.job.id == job_id)
