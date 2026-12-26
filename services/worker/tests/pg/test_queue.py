"""What a queue must do, proved against Postgres as ``fortitude_system``."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from fortitude_core.db import as_system
from fortitude_worker.queue import Job, PgQueue, backoff_delay
from fortitude_worker.runner import Deps, JobSkipped, Registry, Worker
from fortitude_worker.schedule import Schedule, Scheduler

pytestmark = pytest.mark.db

T0 = datetime(2026, 11, 7, 10, 0, tzinfo=UTC)


async def row(engine: AsyncEngine, job_id: int | None) -> dict[str, object]:
    async with as_system(engine) as conn:
        r = (
            await conn.execute(
                text(
                    "select status, attempts, run_at, last_error, locked_by from jobs where id = :i"
                ),
                {"i": job_id},
            )
        ).one()
    return dict(r._mapping)


async def settle(engine: AsyncEngine, queue: str) -> None:
    """Leave nothing queued or running behind: the role cannot delete."""
    async with as_system(engine) as conn:
        await conn.execute(
            text(
                "update jobs set status = 'done', finished_at = now() "
                "where queue = :q and status in ('queued', 'running')"
            ),
            {"q": queue},
        )


async def test_connects_as_the_system_role_and_not_the_owner(engine: AsyncEngine) -> None:
    async with as_system(engine) as conn:
        who = (
            await conn.execute(
                text(
                    "select current_user, "
                    "(select rolbypassrls from pg_roles where rolname = current_user), "
                    "exists (select 1 from pg_tables where schemaname = 'public' "
                    "and tableowner = current_user)"
                )
            )
        ).one()
    assert who[0] == "fortitude_system" and who[1] is False and who[2] is False


async def test_a_job_is_claimed_exactly_once_under_concurrency(
    engine: AsyncEngine, queue_name: str
) -> None:
    q = PgQueue(engine)
    total = 60
    ids = {await q.enqueue(queue_name, "k", {"n": i}, now=T0) for i in range(total)}
    assert None not in ids and len(ids) == total

    start = asyncio.Barrier(8)

    async def consumer(name: str) -> list[int]:
        mine: list[int] = []
        await start.wait()  # all eight begin together
        while True:
            got = await q.claim([queue_name], name, now=T0, limit=2)
            if not got:
                return mine
            mine.extend(j.id for j in got)
            await asyncio.sleep(0.01)  # hold the floor briefly so the others contend

    results = await asyncio.gather(*(consumer(f"c{i}") for i in range(8)))
    claimed = [i for r in results for i in r]
    assert len(claimed) == total, "every job was claimed"
    assert len(set(claimed)) == total, "no job was claimed twice"
    assert set(claimed) == ids
    assert sum(1 for r in results if r) > 1, "the work was actually shared"
    async with as_system(engine) as conn:
        attempts = (
            await conn.execute(
                text("select distinct attempts from jobs where queue = :q"), {"q": queue_name}
            )
        ).all()
    assert [a[0] for a in attempts] == [1]
    await settle(engine, queue_name)


async def test_two_workers_racing_for_one_job_give_it_to_one(
    engine: AsyncEngine, queue_name: str
) -> None:
    q = PgQueue(engine)
    await q.enqueue(queue_name, "k", now=T0)
    a, b = await asyncio.gather(
        q.claim([queue_name], "a", now=T0), q.claim([queue_name], "b", now=T0)
    )
    assert len(a) + len(b) == 1
    await settle(engine, queue_name)


async def test_a_job_is_not_claimed_before_it_is_due(engine: AsyncEngine, queue_name: str) -> None:
    q = PgQueue(engine)
    await q.enqueue(queue_name, "k", now=T0, run_at=T0 + timedelta(minutes=5))
    assert await q.claim([queue_name], "w", now=T0) == []
    assert len(await q.claim([queue_name], "w", now=T0 + timedelta(minutes=5))) == 1
    await settle(engine, queue_name)


async def test_failure_retries_with_backoff_and_then_dies(
    engine: AsyncEngine, queue_name: str
) -> None:
    q = PgQueue(engine)
    jid = await q.enqueue(queue_name, "k", now=T0, max_attempts=3)

    (j1,) = await q.claim([queue_name], "w", now=T0)
    assert await q.fail(j1, "first", now=T0) == "queued"
    r = await row(engine, jid)
    assert r["status"] == "queued" and r["run_at"] == T0 + backoff_delay(1)
    assert r["last_error"] == "first" and r["locked_by"] is None
    assert await q.claim([queue_name], "w", now=T0 + timedelta(seconds=29)) == []

    t1 = T0 + timedelta(seconds=30)
    (j2,) = await q.claim([queue_name], "w", now=t1)
    assert j2.attempts == 2
    assert await q.fail(j2, "second", now=t1) == "queued"
    assert (await row(engine, jid))["run_at"] == t1 + backoff_delay(2)  # doubled: 60 s

    t2 = t1 + timedelta(seconds=60)
    (j3,) = await q.claim([queue_name], "w", now=t2)
    assert await q.fail(j3, "third", now=t2) == "dead"
    r = await row(engine, jid)
    assert r["status"] == "dead" and r["attempts"] == 3 and r["last_error"] == "third"
    assert await q.claim([queue_name], "w", now=t2 + timedelta(days=1)) == []


async def test_a_permanent_failure_is_dead_immediately(
    engine: AsyncEngine, queue_name: str
) -> None:
    q = PgQueue(engine)
    jid = await q.enqueue(queue_name, "k", now=T0)
    (j,) = await q.claim([queue_name], "w", now=T0)
    assert await q.fail(j, "never", now=T0, permanent=True) == "dead"
    assert (await row(engine, jid))["status"] == "dead"


async def test_a_dedupe_key_enqueues_once_even_after_the_job_finished(
    engine: AsyncEngine, queue_name: str
) -> None:
    q = PgQueue(engine)
    key = f"{queue_name}:slot"
    first = await q.enqueue(queue_name, "k", now=T0, dedupe_key=key)
    (j,) = await q.claim([queue_name], "w", now=T0)
    assert await q.complete(j, now=T0)
    again = await q.enqueue(queue_name, "k", now=T0, dedupe_key=key)
    assert first is not None and again is None


async def test_a_restarted_scheduler_does_not_duplicate_work(
    engine: AsyncEngine, queue_name: str
) -> None:
    q = PgQueue(engine)
    sched = Schedule(f"s-{queue_name}", "k", queue_name, every=timedelta(minutes=15))
    ran: list[int] = []

    async def handler(job: Job, deps: Deps) -> None:
        ran.append(job.id)

    reg = Registry()
    reg.register("k", handler)
    clock = [T0 + timedelta(minutes=3)]

    def now() -> datetime:
        return clock[0]

    for restart in range(3):  # three process lifetimes inside one 15 minute slot
        worker = Worker(
            q,
            reg,
            Deps(clock=now),
            queues=[queue_name],
            worker_id=f"proc{restart}",
            scheduler=Scheduler(q, [sched]),
        )
        await worker.run_once()
        await worker.run_once()
        clock[0] += timedelta(minutes=2)
    assert len(ran) == 1, "one slot, one run, however many restarts"

    clock[0] = T0 + timedelta(minutes=16)  # the next slot is new work
    worker = Worker(q, reg, Deps(clock=now), queues=[queue_name], scheduler=Scheduler(q, [sched]))
    await worker.run_once()
    assert len(ran) == 2
    await settle(engine, queue_name)


async def test_a_dead_consumers_job_is_reaped_and_the_late_holder_cannot_finish_it(
    engine: AsyncEngine, queue_name: str
) -> None:
    q = PgQueue(engine)
    jid = await q.enqueue(queue_name, "k", now=T0, max_attempts=2)
    (old,) = await q.claim([queue_name], "crashed", now=T0)
    timeout = timedelta(minutes=10)

    assert await q.reap(now=T0 + timedelta(minutes=5), lock_timeout=timeout) == []  # still locked
    reaped = await q.reap(now=T0 + timedelta(minutes=11), lock_timeout=timeout)
    assert (jid, "queued") in reaped

    (new,) = await q.claim([queue_name], "healthy", now=T0 + timedelta(minutes=11))
    assert new.id == old.id and new.attempts == 2
    assert not await q.complete(old, now=T0 + timedelta(minutes=12)), "stale lock refused"
    assert await q.fail(old, "late", now=T0 + timedelta(minutes=12)) is None
    assert await q.complete(new, now=T0 + timedelta(minutes=12))
    assert (await row(engine, jid))["status"] == "done"


async def test_a_job_that_keeps_killing_its_consumer_ends_up_dead(
    engine: AsyncEngine, queue_name: str
) -> None:
    q = PgQueue(engine)
    jid = await q.enqueue(queue_name, "k", now=T0, max_attempts=2)
    reaped: list[tuple[int, str]] = []
    for n in range(2):
        t = T0 + timedelta(hours=n)
        await q.claim([queue_name], f"w{n}", now=t)
        reaped = await q.reap(now=t + timedelta(minutes=11), lock_timeout=timedelta(minutes=10))
    assert (jid, "dead") in reaped


async def test_the_worker_loop_end_to_end_on_postgres(engine: AsyncEngine, queue_name: str) -> None:
    q = PgQueue(engine)
    calls = {"flaky": 0}

    async def ok(job: Job, deps: Deps) -> None:
        return None

    async def skip(job: Job, deps: Deps) -> None:
        raise JobSkipped("waiting on 0099")

    async def flaky(job: Job, deps: Deps) -> None:
        calls["flaky"] += 1
        raise RuntimeError("down")

    reg = Registry()
    reg.register("ok", ok)
    reg.register("skip", skip)
    reg.register("flaky", flaky)
    ids = {
        k: await q.enqueue(queue_name, k, now=T0, max_attempts=2)
        for k in ("ok", "skip", "flaky", "nobody_registered_me")
    }
    clock = [T0]
    worker = Worker(
        q, reg, Deps(clock=lambda: clock[0]), queues=[queue_name], worker_id=uuid4().hex
    )
    assert await worker.run_once() == 4
    got = {k: await row(engine, i) for k, i in ids.items()}
    assert got["ok"]["status"] == "done"
    assert got["skip"]["status"] == "done" and "waiting on 0099" in str(got["skip"]["last_error"])
    assert got["flaky"]["status"] == "queued"
    assert got["nobody_registered_me"]["status"] == "dead"
    clock[0] = T0 + timedelta(minutes=1)
    assert await worker.run_once() == 1
    assert (await row(engine, ids["flaky"]))["status"] == "dead" and calls["flaky"] == 2
