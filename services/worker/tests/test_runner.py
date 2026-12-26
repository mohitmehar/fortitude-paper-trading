"""The consumer's behaviour over a queue: done, skipped, retried, dead, reaped."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fortitude_worker.queue import Job, backoff_delay
from fortitude_worker.queue_testing import MemoryQueue
from fortitude_worker.runner import Deps, JobSkipped, PermanentJobError, Registry, Worker

T0 = datetime(2026, 11, 7, 10, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


def make(reg: Registry) -> tuple[Worker, MemoryQueue, Clock]:
    clock = Clock()
    q = MemoryQueue()
    return Worker(q, reg, Deps(clock=clock), queues=["q"], worker_id="w1"), q, clock


async def test_a_handler_runs_once_and_the_job_is_done() -> None:
    seen: list[int] = []

    async def ok(job: Job, deps: Deps) -> None:
        seen.append(job.id)

    reg = Registry()
    reg.register("ok", ok)
    w, q, clock = make(reg)
    jid = await q.enqueue("q", "ok", now=clock.now)
    assert await w.run_once() == 1
    assert await w.run_once() == 0
    assert seen == [jid] and q.status_of(jid or 0) == "done"


async def test_skipped_is_done_with_the_reason_and_not_retried() -> None:
    async def skip(job: Job, deps: Deps) -> None:
        raise JobSkipped("waiting on the schema")

    reg = Registry()
    reg.register("s", skip)
    w, q, clock = make(reg)
    await q.enqueue("q", "s", now=clock.now)
    await w.run_once()
    assert q.rows[0].status == "done" and "waiting on the schema" in (q.rows[0].last_error or "")


async def test_failure_retries_with_backoff_then_dies() -> None:
    async def boom(job: Job, deps: Deps) -> None:
        raise RuntimeError("nope")

    reg = Registry()
    reg.register("b", boom)
    w, q, clock = make(reg)
    await q.enqueue("q", "b", now=clock.now, max_attempts=3)
    await w.run_once()
    assert q.rows[0].status == "queued" and q.rows[0].run_at == T0 + backoff_delay(1)
    assert await w.run_once() == 0  # not due yet
    clock.now = T0 + timedelta(minutes=10)
    await w.run_once()
    assert q.rows[0].run_at == clock.now + backoff_delay(2)
    clock.now += timedelta(hours=1)
    await w.run_once()
    assert q.rows[0].status == "dead" and "RuntimeError: nope" in (q.rows[0].last_error or "")


async def test_permanent_and_unknown_kinds_die_at_once() -> None:
    async def bad(job: Job, deps: Deps) -> None:
        raise PermanentJobError("payload can never work")

    reg = Registry()
    reg.register("p", bad)
    w, q, clock = make(reg)
    await q.enqueue("q", "p", now=clock.now)
    await q.enqueue("q", "unregistered", now=clock.now)
    await w.run_once()
    assert [r.status for r in q.rows] == ["dead", "dead"]


async def test_a_handler_that_hangs_is_failed_not_awaited_forever() -> None:
    import asyncio

    async def hang(job: Job, deps: Deps) -> None:
        await asyncio.sleep(60)

    reg = Registry()
    reg.register("h", hang, timeout=timedelta(milliseconds=20))
    w, q, clock = make(reg)
    await q.enqueue("q", "h", now=clock.now)
    await w.run_once()
    assert q.rows[0].status == "queued" and "TimeoutError" in (q.rows[0].last_error or "")


async def test_a_reaped_job_is_not_finished_by_its_old_holder() -> None:
    q = MemoryQueue()
    await q.enqueue("q", "k", now=T0)
    (old,) = await q.claim(["q"], "dead-worker", now=T0)
    await q.reap(now=T0 + timedelta(minutes=11), lock_timeout=timedelta(minutes=10))
    (new,) = await q.claim(["q"], "w2", now=T0 + timedelta(minutes=11))
    assert not await q.complete(old, now=T0 + timedelta(minutes=12))  # stale lock refused
    assert await q.complete(new, now=T0 + timedelta(minutes=12))


async def test_a_slow_job_does_not_hold_the_queue_behind_it() -> None:
    """Finding 7: a free slot is refilled while a long job is still running."""
    import asyncio

    release = asyncio.Event()
    seen: list[str] = []

    async def slow(job: Job, deps: Deps) -> None:
        seen.append("slow started")
        await release.wait()
        seen.append("slow done")

    async def fast(job: Job, deps: Deps) -> None:
        seen.append("fast")

    reg = Registry()
    reg.register("slow", slow)
    reg.register("fast", fast)
    clock = Clock()
    q = MemoryQueue()
    w = Worker(q, reg, Deps(clock=clock), queues=["q"], worker_id="w1", concurrency=2)
    await q.enqueue("q", "slow", now=clock.now)
    stop = asyncio.Event()
    serving = asyncio.create_task(w.serve(stop, poll_seconds=0.01))
    for _ in range(100):
        if seen:
            break
        await asyncio.sleep(0.01)
    await q.enqueue("q", "fast", now=clock.now)
    for _ in range(100):
        if "fast" in seen:
            break
        await asyncio.sleep(0.01)
    assert seen == ["slow started", "fast"]
    release.set()
    stop.set()
    await serving
    assert seen[-1] == "slow done"  # finished on stop, never abandoned
