"""Backtest a trader's plain-words rule through the lab and keep the result (S21).

Module 8 builds the version and asks for the backtest; nothing stored the answer,
so a return visit to S21 had nothing to show. This job runs the rules package's
own ``run_version_backtest`` (there is no second backtester) and writes the
report through ``pg.backtests``.

The job carries the trader in ``jobs.user_id`` and the version in the payload,
and the version is read scoped to that trader. A version he has not confirmed
(an amber value left) is not run.

Candles come from the database at the rule's own timeframe (daily, hourly or
15-minute), and a rule that reads the US session gets the exchange calendar; with none,
``FORTITUDE_DESK_FIXTURE=1``
falls back to the seeded series and the stored ``source_tag`` says so in words
("seeded test data, not market prices"), so S21 never shows fixture figures as
the market's.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

import structlog

from fortitude_rules.backtest import BacktestReport, _run_by_size, run_version_backtest
from fortitude_rules.versions import StrategyVersion, strategy_hash
from fortitude_worker.lab.fixture import FIXTURE_WARNING, NoFixture, fixture_inputs
from fortitude_worker.lab.gate import GateResult
from fortitude_worker.lab.models import (
    BacktestResult,
    CostProfile,
    DailyBar,
    FundingPoint,
    InstrumentSpec,
    Trade,
)
from fortitude_worker.lab.rules import spec_hash, uses_session
from fortitude_worker.pg.backtests import VersionRow
from fortitude_worker.pg.desk import NoData
from fortitude_worker.runner import JobSkipped

_log = structlog.get_logger()


class RuleBacktestStore(Protocol):
    async def version(self, user_id: UUID, version_id: UUID) -> VersionRow | None: ...

    async def save(
        self,
        *,
        user_id: UUID,
        version_id: UUID,
        report: Any,
        base: BacktestResult,
        trades: Sequence[Trade],
        gate: GateResult,
        spec_hash_hex: str,
        started_at: datetime,
        finished_at: datetime,
    ) -> UUID: ...


class Inputs(Protocol):
    """Candles for a rule. An implementation that also has ``holidays()`` supplies the NYSE
    calendar for US-session rules; ``inputs_at(key, timeframe)`` supplies intraday candles."""

    async def inputs(
        self, lab_key: str
    ) -> tuple[list[DailyBar], list[FundingPoint], InstrumentSpec]: ...


async def run_rule_backtest(
    store: RuleBacktestStore,
    data: Inputs,
    *,
    user_id: UUID,
    version_id: UUID,
    now: datetime,
    fixture: bool = False,
) -> tuple[UUID, BacktestReport]:
    row = await store.version(user_id, version_id)
    if row is None:
        raise JobSkipped("that rule version was not found for this trader")
    if not row.assumptions_confirmed:
        raise JobSkipped("the rule still has a value he has not confirmed")
    key = str(row.spec["instrument"])
    used_fixture = False
    timeframe = str(row.spec.get("timeframe", "1d"))
    try:
        if timeframe == "1d":
            bars, funding, instrument = await data.inputs(key)
        else:
            at = getattr(data, "inputs_at", None)
            if at is None:
                raise NoData(f"this data source has no {timeframe} candles")
            bars, funding, instrument = await at(key, timeframe)
    except (NoData, KeyError) as error:
        if not fixture or timeframe != "1d":  # the seeded series is daily only
            raise JobSkipped(f"no {timeframe} history to test on: {error}") from error
        try:
            bars, funding, instrument = fixture_inputs(key)
        except NoFixture as missing:
            raise JobSkipped(f"no daily history and no fixture for {key}") from missing
        used_fixture = True

    holidays = None
    load_holidays = getattr(data, "holidays", None)
    if load_holidays is not None and uses_session(row.spec):
        holidays = await load_holidays()

    version = StrategyVersion(
        strategy_id=str(row.strategy_id),
        version=row.version,
        spec=row.spec,
        risk_paise=row.risk_per_case,
        spec_hash=strategy_hash(row.spec, row.risk_per_case),
        readback={},
        diff=(),
        assumptions_confirmed=(),
    )
    report = run_version_backtest(
        version,
        bars,
        instrument,
        now=now,
        funding=funding,
        source_tag=FIXTURE_WARNING if used_fixture else "exchange price history",
        holidays=holidays,
    )
    # The report carries blocks, not trades; the same sizing run supplies them for backtest_trades.
    base = _run_by_size(version, bars, instrument, funding, 2_500_000, CostProfile(), holidays)
    trades: list[Trade] = list(base.trades)
    backtest_id = await store.save(
        user_id=user_id,
        version_id=version_id,
        report=report,
        base=base,
        trades=trades,
        gate=report.gate,
        spec_hash_hex=spec_hash(row.spec),
        started_at=now,
        finished_at=now,
    )
    _log.info(
        "rule_backtest.saved",
        backtest=str(backtest_id),
        gate=report.gate_status,
        trades=len(trades),
        fixture=used_fixture,
    )
    return backtest_id, report
