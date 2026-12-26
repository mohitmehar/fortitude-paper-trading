"""A plain-words rule's backtest is run through the lab and handed to the store (S21)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest

from fortitude_worker.jobs.rule_backtest import run_rule_backtest
from fortitude_worker.lab.fixture import FIXTURE_WARNING
from fortitude_worker.lab.launch import load_launch_strategies
from fortitude_worker.pg.backtests import VersionRow, rule_metrics
from fortitude_worker.pg.desk import NoData
from fortitude_worker.runner import JobSkipped

NOW = datetime(2026, 11, 7, 12, 0, tzinfo=UTC)
ME, OTHER = uuid4(), uuid4()


class Store:
    def __init__(self, confirmed: bool = True) -> None:
        self.row = VersionRow(
            uuid4(),
            ME,
            uuid4(),
            1,
            dict(load_launch_strategies()["gold-trend-follower"]),
            {"trend": 50_000},
            confirmed,
        )
        self.saved: list[dict[str, Any]] = []

    async def version(self, user_id: UUID, version_id: UUID) -> VersionRow | None:
        # Mirrors the SQL: scoped to the trader, so someone else's id reads as absent.
        return self.row if user_id == self.row.user_id and version_id == self.row.id else None

    async def save(self, **kwargs: Any) -> UUID:
        self.saved.append(kwargs)
        return uuid4()


class NoCandles:
    async def inputs(self, lab_key: str) -> Any:
        raise NoData("0 daily bars, need 250")


async def test_a_rule_backtest_is_run_and_saved_with_its_trades() -> None:
    store = Store()
    _, report = await run_rule_backtest(
        store, NoCandles(), user_id=ME, version_id=store.row.id, now=NOW, fixture=True
    )
    (saved,) = store.saved
    assert saved["user_id"] == ME and saved["trades"] and saved["gate"] is report.gate
    metrics = rule_metrics(report)
    assert set(metrics) == {"total", "cases", "source_tag"}
    assert metrics["source_tag"] == FIXTURE_WARNING  # never passed off as the market
    assert isinstance(metrics["total"]["avg_hold_days"], str)
    assert metrics["total"]["trades"] == len(saved["trades"])


async def test_another_traders_version_and_unconfirmed_rules_are_not_run() -> None:
    store = Store()
    with pytest.raises(JobSkipped):
        await run_rule_backtest(
            store, NoCandles(), user_id=OTHER, version_id=store.row.id, now=NOW, fixture=True
        )
    amber = Store(confirmed=False)
    with pytest.raises(JobSkipped):
        await run_rule_backtest(
            amber, NoCandles(), user_id=ME, version_id=amber.row.id, now=NOW, fixture=True
        )
    assert store.saved == [] and amber.saved == []


async def test_without_candles_or_fixture_mode_it_skips() -> None:
    store = Store()
    with pytest.raises(JobSkipped):
        await run_rule_backtest(store, NoCandles(), user_id=ME, version_id=store.row.id, now=NOW)


# ---- intraday rules (Q25) -------------------------------------------------------------------


class Hourly:
    """Hourly candles for the rule's timeframe, and a calendar with no holidays."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, str]] = []
        self.calendar_loaded = False

    async def inputs(self, lab_key: str) -> Any:
        raise AssertionError("an hourly rule must not ask for daily candles")

    async def inputs_at(self, lab_key: str, timeframe: str) -> Any:
        from datetime import timedelta
        from decimal import Decimal

        from fortitude_worker.lab.models import DailyBar
        from fortitude_worker.lab.testing_data import HAND_INSTRUMENT

        self.asked.append((lab_key, timeframe))
        start = datetime(2026, 1, 5, tzinfo=UTC)
        bars = [
            DailyBar(start + timedelta(hours=i), *(Decimal(100 + i % 3),) * 4)
            for i in range(24 * 30)
        ]
        return bars, [], HAND_INSTRUMENT

    async def holidays(self) -> Any:
        from fortitude_core.market_hours import MarketHolidays

        self.calendar_loaded = True
        return MarketHolidays()


async def test_an_intraday_rule_is_tested_on_its_own_bars_with_the_calendar() -> None:
    store = Store()
    spec = {
        "name": "Close it",
        "version": 1,
        "instrument": "GOLD",
        "timeframe": "1h",
        "cases": [
            {
                "id": "trend",
                "label": "At the close",
                "direction": "long",
                "entry": {"all_of": [{"type": "us_session", "state": "closes"}]},
                "stop": {"pct_from_entry": "2"},
                "time_exit": {"after_hours": 3},
            }
        ],
    }
    store.row = VersionRow(
        store.row.id, ME, store.row.strategy_id, 1, spec, {"trend": 50_000}, True
    )
    data = Hourly()
    _, report = await run_rule_backtest(store, data, user_id=ME, version_id=store.row.id, now=NOW)
    assert data.asked == [("GOLD", "1h")] and data.calendar_loaded
    assert report.total.trades > 10
    assert not any("holidays" in w for w in report.warnings)  # the calendar was applied
    assert report.source_tag != FIXTURE_WARNING


async def test_an_intraday_rule_never_falls_back_to_the_daily_fixture() -> None:
    store = Store()
    store.row = VersionRow(
        store.row.id,
        ME,
        store.row.strategy_id,
        1,
        {**store.row.spec, "timeframe": "1h", "cases": [dict(store.row.spec["cases"][0])]},
        {"trend": 50_000},
        True,
    )
    # The gold trend spec uses 'ma' and 'range_break', which validate on hourly bars too, but the
    # candles are missing and the seeded series is daily only: the job must skip, not fake it.
    with pytest.raises(JobSkipped):
        await run_rule_backtest(
            store, NoCandles(), user_id=ME, version_id=store.row.id, now=NOW, fixture=True
        )
