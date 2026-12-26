# ruff: noqa: T201 - a command-line report: printing is the point
"""Judge the launch strategies on the real candles in the database, and print what happens.

Read-only: it reads candles and prints. It writes no verdict and moves no status, so it is
safe to run against the shared development database. Run it from the repo root::

    python -m fortitude_worker.pg.real_check [--backup]

The desk itself refuses to judge a strategy on fewer bars than ``MIN_BARS_BY_FRAME`` (it
skips, which is different from failing). This check lowers that floor to two bars *for the
look only*, so the gate's own words are visible, and says plainly whether the strategy had
enough history to be judged. It never changes a threshold of the gate.

With ``--backup`` (or ``DESK_ALLOW_BACKUP_HISTORY=1`` in the environment) it also judges
each strategy the way the desk does when the owner's flag is on (ADR 0009): the
instrument's own bars extended backwards by its backup series' returns. Still read-only.
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import create_async_engine

from fortitude_worker.lab.backtest import run_backtest
from fortitude_worker.lab.gate import GateThresholds, run_gate
from fortitude_worker.lab.launch import load_launch_strategies
from fortitude_worker.lab.models import CostProfile, DailyBar, FundingPoint, InstrumentSpec
from fortitude_worker.lab.rules import Evaluator, spec_hash
from fortitude_worker.pg import desk as pgdesk


def _url() -> str:
    url = os.environ.get("DATABASE_URL_SYSTEM", "").split("#")[0].strip()
    if not url:
        sys.exit("DATABASE_URL_SYSTEM is not set (load .env first)")
    return url.replace("postgresql://", "postgresql+psycopg://", 1)


def _judge(
    label: str,
    spec: Mapping[str, Any],
    bars: list[DailyBar],
    funding: list[FundingPoint],
    instrument: InstrumentSpec,
    *,
    desk_floor: int,
) -> None:
    thresholds = GateThresholds()
    span_days = (bars[-1].ts - bars[0].ts).days + 1
    frame = spec["timeframe"]
    print(f"  {label}: {len(bars)} {frame} bars, {span_days} days, from {bars[0].ts.date()}")
    print(f"    desk floor {desk_floor} bars: {'met' if len(bars) >= desk_floor else 'NOT met'}")
    ev = Evaluator(spec, bars)
    for cond in ev.cases[0].entry:
        n = sum(ev.condition(cond, i) for i in range(len(bars)))
        print(f"    condition {cond['type']}: true on {n} bars")
    costs = CostProfile()
    base = run_backtest(spec, bars, instrument, funding=funding, costs=costs)
    stress = run_backtest(spec, bars, instrument, funding=funding, costs=costs.stressed())
    got = base.metrics.trades
    print(
        f"    trades {got}, net {int(base.metrics.net_pnl_paise)} paise after costs, "
        f"{int(stress.metrics.net_pnl_paise)} paise at 2x costs"
    )
    if got:
        years = span_days * thresholds.min_trades / got / 365
        print(f"    at this rate {thresholds.min_trades} trades need about {years:.1f} years")
    gate = run_gate(base, stress, spec_hash=spec_hash(spec), now=datetime.now(UTC))
    print(f"    gate: {gate.outcome}")
    for test in gate.tests:
        print(f"      {'pass' if test.passed else 'FAIL'}  {test.name}: {test.detail}")


def _with_backup() -> bool:
    flag = os.environ.get("DESK_ALLOW_BACKUP_HISTORY", "").strip().lower()
    return "--backup" in sys.argv[1:] or flag in ("1", "true", "yes", "on")


async def main() -> None:
    with_backup = _with_backup()
    engine = create_async_engine(_url())
    store = pgdesk.PgDeskStore(engine)
    floors = dict(pgdesk.MIN_BARS_BY_FRAME)
    for frame in floors:
        pgdesk.MIN_BARS_BY_FRAME[frame] = 2  # for the look only
    try:
        for slug, spec in load_launch_strategies().items():
            key = str(spec["instrument"])
            frame = str(spec["timeframe"])
            desk_floor = floors[frame]
            print(f"\n{slug} ({key}, {frame})")
            try:
                bars, funding, instrument = await store.inputs_at(key, frame)
            except pgdesk.NoData as error:
                print(f"  own history: {error}")
            else:
                label = f"own history on {instrument.symbol}"
                _judge(label, spec, bars, funding, instrument, desk_floor=desk_floor)
            if not with_backup or frame != "1d":  # the backup series is daily only
                continue
            try:
                bars, funding, instrument, report = await store.backup_inputs(key)
            except pgdesk.NoData as error:
                print(f"  with backup history: {error}")
                continue
            print(
                f"  with backup history: {report.backup_bars} backup bars before "
                f"{report.own_bars} own; {report.overlap_days} shared days, daily-return "
                f"correlation {report.correlation}, scale {report.scale}"
            )
            _judge("own + backup", spec, bars, funding, instrument, desk_floor=desk_floor)
    finally:
        pgdesk.MIN_BARS_BY_FRAME.update(floors)
        await engine.dispose()


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(main())
