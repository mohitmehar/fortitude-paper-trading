"""The wired job bodies, on in-memory stores. No database, no socket."""

from __future__ import annotations

import socket
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest

from fortitude_worker import jobs as jobs_pkg
from fortitude_worker.jobs import module6
from fortitude_worker.jobs.desk import run_desk_recheck
from fortitude_worker.jobs.registry import build_registry, idea_scout, research_macro
from fortitude_worker.lab.gate import GateResult
from fortitude_worker.lab.launch import load_launch_strategies
from fortitude_worker.lab.models import InstrumentSpec
from fortitude_worker.lab.testing_data import HAND_INSTRUMENT, random_walk
from fortitude_worker.pg.desk import CatalogueRow, NoData, gate_json
from fortitude_worker.queue import Job
from fortitude_worker.runner import Deps, JobSkipped

NOW = datetime(2026, 11, 7, 14, 30, tzinfo=UTC)


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_a: object, **_k: object) -> None:
        raise AssertionError("job tests must not open a socket")

    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


def job(kind: str) -> Job:
    return Job(1, "q", kind)


# ---- Module 6 --------------------------------------------------------------


def fake_ctx(users: list[UUID], seen: list[UUID]) -> Any:
    class Sys:
        async def active_user_ids(self) -> list[UUID]:
            return users

    @asynccontextmanager
    async def system() -> Any:
        yield Sys()

    @asynccontextmanager
    async def user(uid: UUID) -> Any:
        seen.append(uid)
        yield SimpleNamespace(user_id=uid)

    return SimpleNamespace(store=SimpleNamespace(system=system, user=user))


async def test_summary_job_calls_the_apis_function_for_the_utc_trading_day(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[date] = []

    async def spy(ctx: Any, day: date) -> int:
        calls.append(day)
        return 3

    monkeypatch.setattr(module6.summary, "run_for_everyone", spy)
    # 20:00 IST on 7 Nov is 14:30 UTC, still the 7 Nov trading day.
    await module6.run_summary(job("s"), Deps(clock=lambda: NOW, api_ctx=lambda: object()))
    assert calls == [date(2026, 11, 7)]


async def test_flush_job_walks_every_active_user(monkeypatch: pytest.MonkeyPatch) -> None:
    flushed: list[UUID] = []

    async def spy(ctx: Any, tx: Any) -> int:
        flushed.append(tx.user_id)
        return 1

    monkeypatch.setattr(module6.alerts, "flush_held", spy)
    users, opened = [uuid4(), uuid4()], []
    deps = Deps(clock=lambda: NOW, api_ctx=lambda: fake_ctx(users, opened))
    await module6.run_flush_held(job("f"), deps)
    assert flushed == users == opened


async def test_the_api_context_builds_without_the_admin_login_and_refuses_admin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Production's worker is never given it. Asking for it skipped every summary and flush."""
    from fortitude_worker.wiring import _api_ctx_factory

    base = "postgresql+psycopg://{}:x@127.0.0.1:1/none"
    for name in ("DATABASE_URL_ADMIN", "TEST_DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DATABASE_URL_APP", base.format("fortitude_app"))
    monkeypatch.setenv("DATABASE_URL_SYSTEM", base.format("fortitude_system"))
    monkeypatch.setenv("FORTITUDE_ENV", "ci")
    monkeypatch.setenv("OTP_PEPPER", "test-pepper-not-a-secret-0123456789")
    monkeypatch.setattr("fortitude_core.config.read_dotenv", lambda *_a, **_k: {})
    ctx = _api_ctx_factory()()
    with pytest.raises(RuntimeError, match="no admin access"):
        async with ctx.store.admin(uuid4(), "test"):
            pass


async def test_module6_jobs_skip_when_the_api_context_is_unavailable() -> None:
    with pytest.raises(JobSkipped):
        await module6.run_summary(job("s"), Deps(clock=lambda: NOW))


# ---- skips -----------------------------------------------------------------


async def test_idea_scout_does_nothing_until_the_owner_adds_a_feed() -> None:
    with pytest.raises(JobSkipped, match="no idea feeds"):
        await idea_scout(job("i"), Deps(clock=lambda: NOW))


async def test_macro_is_off_unless_the_owner_turned_fred_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("FORTITUDE_FRED_ENABLED", raising=False)
    with pytest.raises(JobSkipped, match="FRED is off"):
        await research_macro(job("m"), Deps(clock=lambda: NOW))


def test_every_kind_is_registered_once() -> None:
    assert build_registry().kinds() == sorted(
        [
            "news_fetch",
            "research_filings",
            "research_macro",
            "research_warm",
            "market_scan",
            "idea_scout",
            "desk_recheck",
            "rule_backtest",
            "strategy_signals",
            "alerts_push_runs",
            "marketdata.instrument_sync",
            "marketdata.candles",
            "marketdata.backup_history",
            "marketdata.funding",
            "marketdata.fx",
            "marketdata.orderbook_sweep",
            "summary_run_for_everyone",
            "alerts_flush_held",
        ]
    )


#: The engine modules the worker may name, both of them ingest job runners that
#: the engine packaged for exactly this (RECONCILE 6b). Neither can place an
#: order: one reads the venue's public feed, the other reads a backup history
#: source. Nothing else in the engine may be named from here, and a third entry
#: on this list should be argued for rather than appended to.
ALLOWED_ENGINE_IMPORTS = (
    "fortitude_engine.marketdata.jobs",
    "fortitude_engine.marketdata.backup_history",
)


def test_the_worker_has_no_path_to_the_order_engine() -> None:
    root = Path(jobs_pkg.__file__).resolve().parents[1]
    for path in root.rglob("*.py"):
        raw = path.read_text(encoding="utf-8")
        text = raw
        for allowed in ALLOWED_ENGINE_IMPORTS:
            # Blanking an allowed path would also bless anything hanging off it:
            # `fortitude_engine.marketdata.jobs.whatever` survives the replace
            # with only `.whatever` left behind, and passes. Each exemption is
            # one module, not a doorway into the engine, so refuse the dotted
            # form outright.
            assert f"{allowed}." not in raw, path
            text = text.replace(allowed, "")
        assert "fortitude_engine" not in text, path
        assert "place_bracket" not in text, path


def _settings(**env: str) -> Any:
    from fortitude_core.config import Settings

    return Settings(
        {
            "SERVICE_NAME": "worker",
            "DATABASE_URL_SYSTEM": "postgresql+psycopg://u:p@localhost/db",
            **env,
        }
    )


def test_strategy_runs_are_scheduled_only_while_the_setting_is_on() -> None:
    from fortitude_worker.jobs.registry import schedules_for

    def kinds(**env: str) -> set[str]:
        return {s.kind for s in schedules_for(_settings(**env))}

    extra = {"strategy_signals", "alerts_push_runs"}
    assert kinds(STRATEGY_RUNS_ENABLED="true") - kinds() == extra
    assert extra <= set(build_registry().kinds())


def test_every_scheduled_kind_has_a_handler_and_every_market_data_job_has_a_home() -> None:
    from fortitude_engine.marketdata.jobs import JOBS
    from fortitude_worker.jobs.registry import schedules_for

    kinds = set(build_registry().kinds())
    schedules = schedules_for(_settings())
    scheduled = {s.kind for s in schedules}
    assert scheduled <= kinds
    # RECONCILE 6b: a job body nobody schedules is the pile this must not add to.
    # Each market-data job is run either by the worker's queue or by the engine's
    # own ingest loop, never by neither and never by both.
    by_worker = {k for k, spec in JOBS.items() if spec.home == "worker"}
    by_engine = {k for k, spec in JOBS.items() if spec.home == "engine"}
    assert by_worker | by_engine == set(JOBS) and not by_worker & by_engine
    # `marketdata.backup_history` is scheduled here but is deliberately not one of
    # the engine's JobSpecs: every spec in that table is built around the venue's
    # feed and `MarketDataIngest`, and this job takes a different protocol with a
    # different lifetime. So it is excluded from the comparison rather than
    # bending JobSpec to hold both - but it is still asserted to have a handler
    # and a schedule, below.
    assert by_worker == {
        k for k in scheduled if k.startswith("marketdata.") and k != "marketdata.backup_history"
    }
    assert "marketdata.backup_history" in kinds and "marketdata.backup_history" in scheduled
    assert by_worker <= kinds and not by_engine & kinds


def test_the_market_data_schedule_reads_its_interval_from_the_jobs_own_spec() -> None:
    """The schedule and the body cannot drift: change the config, the schedule follows."""
    from fortitude_engine.marketdata.jobs import JOBS
    from fortitude_worker.jobs.registry import marketdata_schedules

    for env in ({}, {"DELTA_PRODUCT_SYNC_INTERVAL_MINUTES": "15"}):
        settings = _settings(**env)
        for sched in marketdata_schedules(settings):
            assert sched.every is not None
            assert sched.every.total_seconds() == JOBS[sched.kind].interval_seconds(settings)
    quick = {
        s.kind: s.every
        for s in marketdata_schedules(_settings(DELTA_PRODUCT_SYNC_INTERVAL_MINUTES="15"))
    }
    assert quick["marketdata.candles"].total_seconds() == 15 * 60


async def test_the_candle_job_runs_the_engines_job_and_fails_loudly_when_nothing_landed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fortitude_worker.jobs import registry

    seen: list[str] = []
    outcome: dict[str, Any] = {"written": 0, "failed": {"XAUTUSD": "not_synced"}}

    async def fake_run(kind: str, **_k: Any) -> Any:
        seen.append(kind)
        return SimpleNamespace(**outcome)

    monkeypatch.setattr(registry, "run_marketdata_job", fake_run)
    deps = Deps(clock=lambda: NOW, engine=object(), extras={"settings": object()})
    with pytest.raises(RuntimeError):
        await registry.marketdata_candles(job("marketdata.candles"), deps)
    outcome.update(written=12, failed={})
    await registry.marketdata_candles(job("marketdata.candles"), deps)
    assert seen == ["marketdata.candles", "marketdata.candles"]


async def test_the_market_data_jobs_skip_without_settings() -> None:
    from fortitude_worker.jobs import registry

    with pytest.raises(JobSkipped):
        await registry.marketdata_instrument_sync(
            job("marketdata.instrument_sync"), Deps(clock=lambda: NOW, engine=object())
        )


# ---- desk re-check ---------------------------------------------------------


class MemoryDesk:
    def __init__(self, rows: list[CatalogueRow], have_data: bool = True) -> None:
        self.rows, self.have_data = rows, have_data
        self.verdicts: list[tuple[str, GateResult, str | None]] = []

    async def watched(self) -> list[CatalogueRow]:
        return self.rows

    async def inputs(self, lab_key: str) -> Any:
        if not self.have_data:
            raise NoData("0 daily bars, need 250")
        spec = InstrumentSpec(
            key=lab_key,
            symbol="X",
            contract_value=HAND_INSTRUMENT.contract_value,
            taker_fee_rate=HAND_INSTRUMENT.taker_fee_rate,
        )
        return random_walk(400, seed=7), [], spec

    async def record_outcome(
        self,
        row: CatalogueRow,
        result: GateResult,
        *,
        now: datetime,
        summary: dict[str, Any],
        change: Any,
        actor: str,
    ) -> bool:
        reason = change.reason if change is not None else None
        self.verdicts.append((row.slug, result, reason))
        return change is not None


def catalogue(status: str) -> CatalogueRow:
    spec = dict(load_launch_strategies()["gold-trend-follower"])
    return CatalogueRow(str(uuid4()), "gold-trend-follower", 1, spec, status, "passed")


async def test_recheck_demotes_a_listed_strategy_that_no_longer_passes() -> None:
    store = MemoryDesk([catalogue("listed")])
    report = await run_desk_recheck(store, now=NOW)
    (_, result, reason) = store.verdicts[0]
    assert not result.passed  # a random walk has no edge; the gate says so
    assert report.demoted == ["gold-trend-follower@1"]
    assert reason is not None and "Weekly re-check did not pass" in reason


async def test_recheck_never_moves_a_paper_strategy_or_lists_anything() -> None:
    store = MemoryDesk([catalogue("paper"), catalogue("watch")])
    report = await run_desk_recheck(store, now=NOW)
    assert report.demoted == [] and all(r is None for _, _, r in store.verdicts)


async def test_recheck_skips_a_strategy_whose_history_is_missing() -> None:
    store = MemoryDesk([catalogue("listed")], have_data=False)
    report = await run_desk_recheck(store, now=NOW)
    assert report.checked == [] and report.skipped and store.verdicts == []


def test_the_stored_gate_is_plain_json_with_no_floats() -> None:
    import json

    store = MemoryDesk([catalogue("listed")])
    import asyncio

    asyncio.run(run_desk_recheck(store, now=NOW))
    stored = gate_json(store.verdicts[0][1])
    assert "float" not in json.dumps(stored) and stored["outcome"] == "did_not_pass"
    assert not any(isinstance(v, float) for v in _walk(stored))


def _walk(value: Any) -> Any:
    if isinstance(value, dict):
        for v in value.values():
            yield from _walk(v)
    elif isinstance(value, list):
        for v in value:
            yield from _walk(v)
    else:
        yield value
