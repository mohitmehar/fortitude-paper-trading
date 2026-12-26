"""The Postgres job queue: enqueue, claim, complete, fail, reap.

Our own queue on the ``jobs`` table (handover 13.1), not procrastinate. Every
call is one statement in one transaction, run as ``fortitude_system`` (rule 7:
never the owner, and forced RLS applies to it like everyone else).

What a queue has to get right, and where it is done:

**A job is claimed once.** ``claim`` is a single ``UPDATE ... WHERE id IN
(SELECT ... FOR UPDATE SKIP LOCKED)``. Two consumers that race for the same row
cannot both get it: the loser's subselect skips the locked row and takes the
next. There is no read-then-write gap to lose.

**A failure retries, with backoff, and stops.** ``fail`` puts the job back to
``queued`` with ``run_at`` pushed out by an exponential delay, until
``attempts`` reaches ``max_attempts``; then it is ``dead`` and stays where an
admin can read ``last_error``. ``attempts`` counts claims, so a job that keeps
crashing its worker is bounded too.

**A restart does not duplicate work.** Two mechanisms. A scheduled job carries
a ``dedupe_key`` derived from its schedule slot (``jobs.dedupe_key`` is unique),
so a restarted scheduler that re-offers the same slot inserts nothing. And a
job whose consumer died mid-run is not lost or doubled: ``reap`` returns a
``running`` row whose lock has expired to ``queued`` (or ``dead`` if it is out
of attempts), and ``complete`` / ``fail`` only act on a row the caller still
holds the lock on, so a consumer that wakes up late cannot finish a job another
consumer has since taken. Delivery is therefore at-least-once for a consumer
that dies mid-run; handlers are written to be safe to run twice.

**Bookkeeping is not audited.** ``audit_events`` is for cards, orders, stops and
the like (rule 6). Queue state is operational; a job that changes something a
trader or the desk relies on writes its own audit or log row in its own
transaction, in the handler.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Final, Protocol
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from fortitude_core.db import as_system

__all__ = [
    "BACKOFF_BASE",
    "BACKOFF_CAP",
    "Job",
    "JobQueue",
    "PgQueue",
    "backoff_delay",
]

#: (Assumption) first retry after 30 s, doubling, capped at one hour.
BACKOFF_BASE: Final = timedelta(seconds=30)
BACKOFF_CAP: Final = timedelta(hours=1)
_MAX_ERROR_CHARS: Final = 2_000


def backoff_delay(attempts: int) -> timedelta:
    """Delay before the next try, given how many claims the job has used.

    ``attempts`` is 1 after the first failure: 30 s, then 60 s, 120 s ... capped.
    No jitter: this is one consumer pool on one box, and a deterministic delay
    is a delay a test can assert.
    """
    exponent = min(max(attempts - 1, 0), 20)
    return min(BACKOFF_BASE * (2**exponent), BACKOFF_CAP)  # type: ignore[no-any-return]


@dataclass(frozen=True, slots=True)
class Job:
    id: int
    queue: str
    kind: str
    payload: Mapping[str, Any] = field(default_factory=dict)
    user_id: UUID | None = None
    attempts: int = 0
    max_attempts: int = 5
    locked_by: str | None = None


class JobQueue(Protocol):
    """What the runner and the scheduler need. ``PgQueue`` is the real one."""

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
    ) -> int | None: ...

    async def claim(
        self, queues: Sequence[str], worker_id: str, *, now: datetime, limit: int = 1
    ) -> list[Job]: ...

    async def complete(self, job: Job, *, now: datetime, note: str | None = None) -> bool: ...

    async def fail(
        self, job: Job, error: str, *, now: datetime, permanent: bool = False
    ) -> str | None: ...

    async def reap(self, *, now: datetime, lock_timeout: timedelta) -> list[tuple[int, str]]: ...


_ENQUEUE = text(
    """
    insert into jobs (queue, kind, payload, user_id, run_at, priority, max_attempts, dedupe_key)
    values (:queue, :kind, cast(:payload as jsonb), :user_id, :run_at, :priority,
            :max_attempts, :dedupe_key)
    on conflict (dedupe_key) do nothing
    returning id
    """
)

# One statement: pick under SKIP LOCKED and mark running in the same breath.
_CLAIM = text(
    """
    with picked as (
      select id from jobs
       where queue = any(cast(:queues as text[]))
         and status = 'queued'
         and run_at <= :now
       order by priority desc, run_at, id
       for update skip locked
       limit :n
    )
    update jobs j
       set status = 'running',
           attempts = j.attempts + 1,
           locked_by = :worker,
           locked_at = :now
      from picked
     where j.id = picked.id
    returning j.id, j.queue, j.kind, j.payload, j.user_id, j.attempts, j.max_attempts,
              j.locked_by
    """
)

_COMPLETE = text(
    """
    update jobs
       set status = 'done', finished_at = :now, last_error = :note
     where id = :id and status = 'running' and locked_by = :worker
    """
)

_FAIL = text(
    """
    update jobs
       set status = case when :permanent or attempts >= max_attempts
                         then 'dead' else 'queued' end,
           run_at = case when :permanent or attempts >= max_attempts
                         then run_at else :next_run end,
           finished_at = case when :permanent or attempts >= max_attempts
                              then :now else null end,
           last_error = :error,
           locked_by = null,
           locked_at = null
     where id = :id and status = 'running' and locked_by = :worker
    returning status
    """
)

_REAP = text(
    """
    update jobs
       set status = case when attempts >= max_attempts then 'dead' else 'queued' end,
           run_at = :now,
           finished_at = case when attempts >= max_attempts then :now else null end,
           last_error = 'lock expired: the consumer stopped before finishing',
           locked_by = null,
           locked_at = null
     where status = 'running' and locked_at < :cutoff
    returning id, status
    """
)


class PgQueue:
    """The ``jobs`` table, as ``fortitude_system``. Pass the system engine."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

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
        """The new job's id, or ``None`` when ``dedupe_key`` was already used."""
        async with as_system(self._engine) as conn:
            row = (
                await conn.execute(
                    _ENQUEUE,
                    {
                        "queue": queue,
                        "kind": kind,
                        "payload": json.dumps(dict(payload or {}), sort_keys=True),
                        "user_id": user_id,
                        "run_at": run_at or now,
                        "priority": priority,
                        "max_attempts": max_attempts,
                        "dedupe_key": dedupe_key,
                    },
                )
            ).first()
        return None if row is None else int(row.id)

    async def claim(
        self, queues: Sequence[str], worker_id: str, *, now: datetime, limit: int = 1
    ) -> list[Job]:
        async with as_system(self._engine) as conn:
            rows = (
                await conn.execute(
                    _CLAIM, {"queues": list(queues), "worker": worker_id, "now": now, "n": limit}
                )
            ).all()
        jobs = [
            Job(
                id=r.id,
                queue=r.queue,
                kind=r.kind,
                payload=r.payload or {},
                user_id=r.user_id,
                attempts=r.attempts,
                max_attempts=r.max_attempts,
                locked_by=r.locked_by,
            )
            for r in rows
        ]
        return sorted(jobs, key=lambda j: j.id)

    async def complete(self, job: Job, *, now: datetime, note: str | None = None) -> bool:
        """``False`` means the lock was lost (the job was reaped and may be running elsewhere)."""
        async with as_system(self._engine) as conn:
            result = await conn.execute(
                _COMPLETE,
                {"id": job.id, "worker": job.locked_by, "now": now, "note": _clip(note)},
            )
        return result.rowcount == 1

    async def fail(
        self, job: Job, error: str, *, now: datetime, permanent: bool = False
    ) -> str | None:
        """Retry with backoff, or ``dead`` when out of attempts or ``permanent``.

        Returns the new status, or ``None`` when the lock was already lost.
        """
        async with as_system(self._engine) as conn:
            row = (
                await conn.execute(
                    _FAIL,
                    {
                        "id": job.id,
                        "worker": job.locked_by,
                        "now": now,
                        "next_run": now + backoff_delay(job.attempts),
                        "error": _clip(error),
                        "permanent": permanent,
                    },
                )
            ).first()
        return None if row is None else str(row.status)

    async def reap(self, *, now: datetime, lock_timeout: timedelta) -> list[tuple[int, str]]:
        """Return jobs whose consumer vanished to the queue. ``[(id, new_status)]``."""
        async with as_system(self._engine) as conn:
            rows = (await conn.execute(_REAP, {"now": now, "cutoff": now - lock_timeout})).all()
        return [(int(r.id), str(r.status)) for r in rows]


def _clip(value: str | None) -> str | None:
    if value is None:
        return None
    return value if len(value) <= _MAX_ERROR_CHARS else value[: _MAX_ERROR_CHARS - 1] + "..."
