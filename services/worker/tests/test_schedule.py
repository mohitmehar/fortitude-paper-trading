"""The schedule: slots, dedupe keys, and the two IST rules converted to UTC."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta

import pytest

from fortitude_core.config import Settings
from fortitude_worker.jobs.registry import schedules_for
from fortitude_worker.queue_testing import MemoryQueue
from fortitude_worker.schedule import Schedule, Scheduler, latest_slot


def utc(*a: int) -> datetime:
    return datetime(*a, tzinfo=UTC)


DEFAULT_SCHEDULES = schedules_for(
    Settings(
        {"SERVICE_NAME": "worker", "DATABASE_URL_SYSTEM": "postgresql+psycopg://u:p@localhost/db"}
    )
)


def by_name(name: str) -> Schedule:
    return next(s for s in DEFAULT_SCHEDULES if s.name == name)


def test_fifteen_minute_slots_align_to_the_clock() -> None:
    s = by_name("news_fetch")
    assert latest_slot(s, utc(2026, 11, 7, 10, 29, 59)) == utc(2026, 11, 7, 10, 15)
    assert latest_slot(s, utc(2026, 11, 7, 10, 30)) == utc(2026, 11, 7, 10, 30)


def test_summary_runs_at_2000_ist_which_is_1430_utc() -> None:
    s = by_name("summary_run_for_everyone")
    assert latest_slot(s, utc(2026, 11, 7, 14, 29)) is None  # yesterday's slot is stale
    assert latest_slot(s, utc(2026, 11, 7, 14, 31)) == utc(2026, 11, 7, 14, 30)


def test_flush_runs_at_0700_ist_which_is_0130_utc() -> None:
    s = by_name("alerts_flush_held")
    assert latest_slot(s, utc(2026, 11, 7, 1, 31)) == utc(2026, 11, 7, 1, 30)


def test_a_slot_too_old_is_dropped_not_caught_up() -> None:
    s = by_name("summary_run_for_everyone")  # grace 6 h
    assert latest_slot(s, utc(2026, 11, 7, 23, 0)) is None


def test_weekly_job_lands_on_its_weekday() -> None:
    s = by_name("desk_recheck")  # Monday 03:00 UTC
    assert latest_slot(s, utc(2026, 11, 9, 4, 0)) == utc(2026, 11, 9, 3, 0)  # a Monday
    assert latest_slot(s, utc(2026, 11, 10, 4, 0)) is None  # Tuesday: past the 24 h grace


def test_naive_time_is_refused() -> None:
    with pytest.raises(ValueError):
        latest_slot(by_name("news_fetch"), datetime(2026, 11, 7, 10, 0))  # noqa: DTZ001


def test_a_schedule_needs_exactly_one_trigger() -> None:
    with pytest.raises(ValueError):
        Schedule("x", "x", "q")
    with pytest.raises(ValueError):
        Schedule("x", "x", "q", every=timedelta(1), at=time(1))


def test_every_registered_kind_has_a_schedule_and_the_reverse() -> None:
    from fortitude_worker.jobs.registry import build_registry

    # On-demand kinds are enqueued by a request (the api), never by the clock.
    # These two are on the clock only while STRATEGY_RUNS_ENABLED is on.
    on_demand = {"rule_backtest", "strategy_signals", "alerts_push_runs"}
    assert {s.kind for s in DEFAULT_SCHEDULES} == set(build_registry().kinds()) - on_demand


async def test_a_restarted_scheduler_does_not_enqueue_the_slot_again() -> None:
    q = MemoryQueue()
    now = utc(2026, 11, 7, 10, 20)
    first = await Scheduler(q, DEFAULT_SCHEDULES).tick(now)
    second = await Scheduler(q, DEFAULT_SCHEDULES).tick(now + timedelta(minutes=2))  # a restart
    assert first and not second
    assert len([r for r in q.rows if r.job.kind == "news_fetch"]) == 1
    assert q.rows[0].dedupe_key is not None


async def test_the_next_slot_is_a_new_job() -> None:
    q = MemoryQueue()
    sched = Scheduler(q, [by_name("news_fetch")])
    await sched.tick(utc(2026, 11, 7, 10, 20))
    await sched.tick(utc(2026, 11, 7, 10, 31))
    assert len(q.rows) == 2


async def test_a_process_only_offers_schedules_for_its_queues() -> None:
    q = MemoryQueue()
    await Scheduler(q, DEFAULT_SCHEDULES).tick(utc(2026, 11, 9, 3, 1), ["notify"])
    assert q.rows == []
