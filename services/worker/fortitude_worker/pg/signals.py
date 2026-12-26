"""Where the signal job reads switched-on runs and writes what they decided (ADR 0015).

Everything a pass learned about one run - the signals, the latch, the last
candle judged - is one transaction, guarded by the candle it started from, so
two workers on the same run cannot both write.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Final, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from fortitude_core.db import as_system
from fortitude_worker.pg.desk import LAB_TO_SYMBOL

__all__ = ["LiveRun", "NewSignal", "PgSignalStore"]


@dataclass(frozen=True, slots=True)
class LiveRun:
    """One switched-on run, as the job needs it."""

    id: UUID
    user_id: UUID
    instrument_id: UUID
    status: str
    started_at: datetime
    expires_at: datetime | None
    spec: Mapping[str, Any]
    #: A trader's own rule rather than a marketplace strategy.
    is_rule: bool
    #: What a rule risks per case, in paise; empty for a marketplace strategy.
    risk_per_case: Mapping[str, int]
    last_bar_ts: datetime | None
    armed: Mapping[str, bool]
    #: The trade this run has open now, and the case that opened it.
    open_since: datetime | None = None
    open_case: str | None = None
    #: An entry nobody has acted on yet: its case and the candle that raised it.
    waiting_case: str | None = None
    waiting_bar_ts: datetime | None = None


@dataclass(frozen=True, slots=True)
class NewSignal:
    case_id: str
    case_label: str
    kind: Literal["entry", "exit"]
    side: Literal["long", "short"]
    bar_ts: datetime
    decided_at: datetime
    stop_pct: Decimal | None = None
    target_pct: Decimal | None = None
    risk_paise: int | None = None
    exit_reason: str | None = None
    status: Literal["pending", "skipped"] = "pending"
    reason_code: str | None = None
    note: str | None = None


_RUNS: Final = """
select r.id, r.user_id, r.instrument_id, r.status, r.started_at, r.expires_at,
       coalesce(c.spec, v.spec) as spec, r.strategy_version_id is not null as is_rule,
       v.risk_per_case, st.last_bar_ts, st.armed,
       p.opened_at as open_since, placed.case_id as open_case,
       wait.case_id as waiting_case, wait.bar_ts as waiting_bar_ts
  from strategy_runs r
  left join strategy_catalogue c on c.id = r.catalogue_id
  left join strategy_versions v on v.id = r.strategy_version_id
  left join strategy_run_state st on st.run_id = r.id
  left join lateral (
    select opened_at from positions
     where user_id = r.user_id and instrument_id = r.instrument_id and env = 'paper'
       and owner_kind = 'strategy_run' and owner_id = r.id
       and closed_at is null and size_contracts <> 0
     limit 1) p on true
  left join lateral (
    select case_id from strategy_signals
     where run_id = r.id and kind = 'entry' and status = 'placed'
     order by bar_ts desc limit 1) placed on true
  left join lateral (
    select case_id, bar_ts from strategy_signals
     where run_id = r.id and kind = 'entry' and status in ('pending', 'waiting')
     order by bar_ts desc limit 1) wait on true
 where r.mode = 'paper' and (r.status in ('running', 'paused') or p.opened_at is not null)
 order by r.started_at, r.id
"""


@dataclass
class PgSignalStore:
    engine: AsyncEngine

    async def runs(self) -> list[LiveRun]:
        """Every run that may enter, and every run with a trade it may have to exit.

        A paused, switched-off or expired run with a trade open is still here: its
        exit rule keeps looking after the trade (rule 11).
        """
        async with as_system(self.engine) as conn:
            rows = (await conn.execute(text(_RUNS))).all()
        return [
            LiveRun(
                id=UUID(str(r.id)),
                user_id=UUID(str(r.user_id)),
                instrument_id=UUID(str(r.instrument_id)),
                status=r.status,
                started_at=r.started_at,
                expires_at=r.expires_at,
                spec=r.spec,
                is_rule=bool(r.is_rule),
                risk_per_case={k: int(v) for k, v in (r.risk_per_case or {}).items()},
                last_bar_ts=r.last_bar_ts,
                armed=r.armed or {},
                open_since=r.open_since,
                open_case=r.open_case,
                waiting_case=r.waiting_case,
                waiting_bar_ts=r.waiting_bar_ts,
            )
            for r in rows
        ]

    async def newest_closed(self, lab_key: str, timeframe: str) -> datetime | None:
        """Start of the newest candle that has closed, cheaply.

        The one before the newest stored: the newest may still be forming, and its
        presence proves the one before it was read again after it closed.
        """
        symbol = LAB_TO_SYMBOL.get(lab_key)
        async with as_system(self.engine) as conn:
            row = (
                await conn.execute(
                    text(
                        """
                        select c.ts from candles c join series s on s.id = c.series_id
                          join instruments i on (s.instrument_id = i.id and s.source = 'delta')
                            or (s.source = 'underlying' and s.symbol = i.underlying_symbol)
                         where i.symbol = :s and c.resolution = :r
                         group by c.ts order by c.ts desc offset 1 limit 1
                        """
                    ),
                    {"s": symbol, "r": timeframe},
                )
            ).first()
        return None if row is None else row.ts

    async def problem(self, run: LiveRun, *, now: datetime, problem: str) -> None:
        """This pass could not judge the run; say why, and leave the latch alone."""
        async with as_system(self.engine) as conn:
            await conn.execute(
                text(
                    "insert into strategy_run_state (run_id, user_id, checked_at, problem) "
                    "values (:r, :u, :now, :p) on conflict (run_id) do update "
                    "set checked_at = :now, problem = :p"
                ),
                {"r": run.id, "u": run.user_id, "now": now, "p": problem},
            )

    async def seen(self, runs: Sequence[LiveRun], *, now: datetime) -> None:
        """Nothing new to judge: note that we looked."""
        if not runs:
            return
        async with as_system(self.engine) as conn:
            await conn.execute(
                text(
                    "update strategy_run_state set checked_at = :now, problem = null "
                    "where run_id = any(:ids)"
                ),
                {"now": now, "ids": [r.id for r in runs]},
            )

    async def save(
        self,
        run: LiveRun,
        *,
        now: datetime,
        last_bar_ts: datetime,
        armed: Mapping[str, bool],
        signals: Sequence[NewSignal],
        withdraw: str | None,
    ) -> bool:
        """Write one run's pass. False when another worker had already moved it on."""
        async with as_system(self.engine) as conn:
            await conn.execute(
                text(
                    "insert into strategy_run_state (run_id, user_id) values (:r, :u) "
                    "on conflict (run_id) do nothing"
                ),
                {"r": run.id, "u": run.user_id},
            )
            stored = (
                await conn.execute(
                    text("select last_bar_ts from strategy_run_state where run_id = :r for update"),
                    {"r": run.id},
                )
            ).scalar_one()
            if stored != run.last_bar_ts:
                return False
            if withdraw is not None:
                await conn.execute(
                    text(
                        "update strategy_signals set status = 'withdrawn', settled_at = :now, "
                        "reason_code = 'EXIT_FIRST', note = :n "
                        "where run_id = :r and kind = 'entry' and status in ('pending', 'waiting')"
                    ),
                    {"r": run.id, "now": now, "n": withdraw},
                )
            for s in signals:
                await conn.execute(
                    text(
                        """
                        insert into strategy_signals
                          (user_id, run_id, instrument_id, case_id, case_label, kind, side,
                           stop_pct, target_pct, risk_paise, exit_reason, bar_ts, decided_at,
                           status, reason_code, note, settled_at)
                        values (:u, :r, :i, :case, :label, :kind, :side, :stop, :target, :risk,
                                :exit, :bar, :decided, :status, :code, :note, :settled)
                        on conflict on constraint strategy_signals_once do nothing
                        """
                    ),
                    {
                        "u": run.user_id,
                        "r": run.id,
                        "i": run.instrument_id,
                        "case": s.case_id,
                        "label": s.case_label,
                        "kind": s.kind,
                        "side": s.side,
                        "stop": s.stop_pct,
                        "target": s.target_pct,
                        "risk": s.risk_paise,
                        "exit": s.exit_reason,
                        "bar": s.bar_ts,
                        "decided": s.decided_at,
                        "status": s.status,
                        "code": s.reason_code,
                        "note": s.note,
                        "settled": now if s.status == "skipped" else None,
                    },
                )
            await conn.execute(
                text(
                    "update strategy_run_state set last_bar_ts = :b, armed = cast(:a as jsonb), "
                    "checked_at = :now, problem = null where run_id = :r"
                ),
                {"b": last_bar_ts, "a": json.dumps(dict(armed)), "now": now, "r": run.id},
            )
        return True
