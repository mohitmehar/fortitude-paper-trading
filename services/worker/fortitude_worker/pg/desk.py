"""The desk's reads and writes on Postgres: the catalogue, its inputs and its verdicts.

Needs migration 0026 for the gate columns and ``strategy_listing_events``
(``docs/schema-requests/module-7.md`` items 1 and 2); ``pg.capability.require
(engine, "desk")`` says whether they are there.

A verdict and any status move it causes are written in **one transaction**, and
the move writes its ``strategy_listing_events`` row beside it. That table is
append-only (a trigger blocks update and delete), so it is the record of why a
strategy changed status; a typed ``audit_events`` action for it is requested in
``docs/schema-requests/module-7.md`` because the action list lives in
``fortitude_core``, which the worker may not edit.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from fortitude_core.audit import Actor, AuditAction, Subject, write_audit
from fortitude_core.db import as_system
from fortitude_core.market_hours import MarketHolidays, calendar_from_rows
from fortitude_worker.lab.gate import GateResult
from fortitude_worker.lab.launch import catalogue_seed
from fortitude_worker.lab.lifecycle import StatusChange
from fortitude_worker.lab.models import MAX_LEVERAGE, DailyBar, FundingPoint, InstrumentSpec
from fortitude_worker.lab.splice import SpliceRefused, SpliceReport, splice_backwards

#: (Assumption) the lab's instrument keys, and the venue symbol each is tested on.
#: The first three are the launch strategies'; the rest are the other five a trader's own
#: rule can name (``fortitude_rules.vocabulary.INSTRUMENT_NAMES``).
LAB_TO_SYMBOL = {
    "GOLD": "XAUTUSD",
    "NASDAQ100": "QQQBUSD",
    "SP500": "SPYBUSD",
    "SILVER": "SLVONUSD",
    "OIL": "OILUSD",
    "NVIDIA": "NVDABUSD",
    "TESLA": "TSLABUSD",
    "APPLE": "AAPLBUSD",
}

#: (Assumption) the fewest bars worth judging a rule on, per timeframe. The longest average a
#: launch strategy uses is 200 bars, so no signal is possible on fewer; daily adds 50 on top.
MIN_BARS_BY_FRAME = {"1d": 250, "1h": 200, "15m": 200}
MIN_BARS = MIN_BARS_BY_FRAME["1d"]


#: Not in ``fortitude_core.audit.AuditAction`` yet (that file is not the worker's to edit);
#: ``audit_events.action`` has no CHECK. Requested in docs/schema-requests/module-7.md.
STATUS_CHANGED: AuditAction = cast(AuditAction, "strategy.status_changed")


class NoData(Exception):
    """The daily history is not in the database (yet). The desk skips the strategy."""


@dataclass(frozen=True, slots=True)
class CatalogueRow:
    id: str
    slug: str
    version: int
    spec: dict[str, Any]
    status: str
    gate_status: str
    paper_started_at: datetime | None = None
    #: Listed by the beta switch on its backtest alone (migration 0039, ADR 0011).
    beta_unchecked: bool = False


def _default(value: object) -> str:
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError(f"cannot store {type(value).__name__}")


def gate_json(result: GateResult) -> dict[str, Any]:
    """The stored shape: plain JSON, no floats (money is integer paise)."""
    out: dict[str, Any] = json.loads(json.dumps(asdict(result), default=_default))
    return out


def _symbol(lab_key: str) -> str:
    symbol = LAB_TO_SYMBOL.get(lab_key)
    if symbol is None:
        raise NoData(f"no instrument mapping for {lab_key}")
    return symbol


async def _instrument(conn: AsyncConnection, symbol: str) -> Any:
    inst = (
        await conn.execute(
            text(
                "select id, symbol, underlying_symbol, contract_value, taker_fee_rate, "
                "funding_interval_hours, max_leverage_venue from instruments "
                "where symbol = :s order by (env = 'live') desc limit 1"
            ),
            {"s": symbol},
        )
    ).first()
    if inst is None:
        raise NoData(f"{symbol} is not in instruments")
    return inst


async def _bars(conn: AsyncConnection, series_id: Any, timeframe: str) -> list[DailyBar]:
    rows = (
        await conn.execute(
            text(
                "select ts, open, high, low, close, volume from candles "
                "where series_id = :sid and resolution = :res order by ts"
            ),
            {"sid": series_id, "res": timeframe},
        )
    ).all()
    return [DailyBar(r.ts, r.open, r.high, r.low, r.close, r.volume) for r in rows]


async def _own_bars(conn: AsyncConnection, inst: Any, timeframe: str) -> list[DailyBar]:
    """The instrument's own series at ``timeframe``: the venue's, or the underlying's."""
    series = (
        await conn.execute(
            text(
                """
                select s.id, count(*) as n
                  from series s join candles c on c.series_id = s.id
                                              and c.resolution = :res
                 where (s.instrument_id = :iid and s.source = 'delta')
                    or (s.source = 'underlying' and s.symbol = :under)
                 group by s.id order by n desc limit 1
                """
            ),
            {"iid": inst.id, "under": inst.underlying_symbol, "res": timeframe},
        )
    ).first()
    return [] if series is None else await _bars(conn, series.id, timeframe)


async def _funding(conn: AsyncConnection, instrument_id: Any) -> list[FundingPoint]:
    rows = (
        await conn.execute(
            text(
                "select ts, rate from funding_rates where instrument_id = :iid "
                "and not predicted order by ts"
            ),
            {"iid": instrument_id},
        )
    ).all()
    return [FundingPoint(r.ts, r.rate) for r in rows]


def _spec(lab_key: str, inst: Any) -> InstrumentSpec:
    return InstrumentSpec(
        key=lab_key,
        symbol=inst.symbol,
        contract_value=inst.contract_value,
        taker_fee_rate=inst.taker_fee_rate,
        funding_interval_hours=inst.funding_interval_hours,
        max_leverage=min(MAX_LEVERAGE, int(inst.max_leverage_venue)),
    )


class PgDeskStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def watched(self) -> list[CatalogueRow]:
        """Every strategy the desk still judges: candidates, and what traders can see."""
        async with as_system(self._engine) as conn:
            rows = (
                await conn.execute(
                    text(
                        "select id, slug, version, spec, status, gate_status, paper_started_at, "
                        "beta_unchecked "
                        "from strategy_catalogue "
                        "where status in ('candidate', 'paper', 'listed', 'watch') "
                        "order by slug, version"
                    )
                )
            ).all()
        return [
            CatalogueRow(
                str(r.id),
                r.slug,
                r.version,
                r.spec,
                r.status,
                r.gate_status,
                r.paper_started_at,
                bool(r.beta_unchecked),
            )
            for r in rows
        ]

    async def holidays(self) -> MarketHolidays:
        """The NYSE calendar, for the US-session conditions (every row; a few hundred at most)."""
        async with as_system(self._engine) as conn:
            rows = (
                await conn.execute(
                    text(
                        "select date, kind, close_time_local from market_holidays "
                        "where market = 'NYSE' order by date"
                    )
                )
            ).all()
        return calendar_from_rows((r.date, r.kind, r.close_time_local) for r in rows)

    async def inputs(
        self, lab_key: str
    ) -> tuple[list[DailyBar], list[FundingPoint], InstrumentSpec]:
        """Daily candles, funding and the instrument."""
        return await self.inputs_at(lab_key, "1d")

    async def inputs_at(
        self, lab_key: str, timeframe: str
    ) -> tuple[list[DailyBar], list[FundingPoint], InstrumentSpec]:
        """Candles at ``timeframe`` (``1d``, ``1h`` or ``15m``), funding and the instrument.

        The instrument's **own** candles only: ``source = 'delta'``, or the
        underlying's series. A backup series is linked to the same instrument
        (migration 0032) and is often longer, so a query that picked "the
        series with the most bars" would quietly judge a strategy on a third
        party's data and call it the market's. That is what
        :meth:`backup_inputs` is for, behind the owner's flag, labelled.
        """
        need = MIN_BARS_BY_FRAME.get(timeframe)
        if need is None:
            raise NoData(f"no {timeframe} candles are used by the lab")
        symbol = _symbol(lab_key)
        async with as_system(self._engine) as conn:
            inst = await _instrument(conn, symbol)
            bars = await _own_bars(conn, inst, timeframe)
            if len(bars) < need:
                raise NoData(f"{symbol}: {len(bars)} {timeframe} bars, need {need}")
            funding = await _funding(conn, inst.id)
        return bars, funding, _spec(lab_key, inst)

    async def backup_inputs(
        self, lab_key: str
    ) -> tuple[list[DailyBar], list[FundingPoint], InstrumentSpec, SpliceReport]:
        """Daily bars extended backwards by the instrument's backup series (ADR 0009).

        Only the desk calls this, only when ``DESK_ALLOW_BACKUP_HISTORY`` is on,
        and only after :meth:`inputs` said the instrument's own history is too
        short. The join is by returns (``lab.splice``), so a backup that trades
        at a different level cannot move a rupee figure by its offset, and it is
        refused when the two do not move together. Raises :class:`NoData` with
        the reason when there is nothing usable.
        """
        need = MIN_BARS_BY_FRAME["1d"]
        symbol = _symbol(lab_key)
        async with as_system(self._engine) as conn:
            inst = await _instrument(conn, symbol)
            own = await _own_bars(conn, inst, "1d")
            backup_id = (
                await conn.execute(
                    text(
                        "select id from series where instrument_id = :iid "
                        "and source = 'binance' order by created_at limit 1"
                    ),
                    {"iid": inst.id},
                )
            ).scalar()
            if backup_id is None:
                raise NoData(f"{symbol}: {len(own)} 1d bars, need {need}; no backup series")
            backup = await _bars(conn, backup_id, "1d")
            funding = await _funding(conn, inst.id)
        try:
            bars, report = splice_backwards(own, backup)
        except SpliceRefused as error:
            raise NoData(f"{symbol}: backup series refused: {error}") from error
        if len(bars) < need:
            raise NoData(f"{symbol}: {len(bars)} 1d bars with the backup series, need {need}")
        return bars, funding, _spec(lab_key, inst), report

    async def seed(self) -> list[str]:
        """Insert the launch strategies as ``candidate`` rows; leave existing rows alone.

        A (slug, version) is immutable once written, so a conflict is a no-op and
        never overwrites rules a trader may have switched on. Returns the slugs
        newly inserted.
        """
        inserted: list[str] = []
        async with as_system(self._engine) as conn:
            for row in catalogue_seed():
                got = (
                    await conn.execute(
                        text(
                            "insert into strategy_catalogue (slug, version, name, one_liner, spec, "
                            "source_url, source_idea, status, gate_status) "
                            "values (:slug, :version, :name, :one_liner, cast(:spec as jsonb), "
                            ":source_url, :source_idea, 'candidate', 'not_run') "
                            "on conflict (slug, version) do nothing returning slug"
                        ),
                        {**row, "spec": json.dumps(row["spec"])},
                    )
                ).first()
                if got is not None:
                    inserted.append(str(got.slug))
        return inserted

    async def record_outcome(
        self,
        row: CatalogueRow,
        result: GateResult,
        *,
        now: datetime,
        summary: dict[str, Any],
        change: StatusChange | None,
        actor: str,
    ) -> bool:
        """Store the verdict and card figures; if ``change``, move the status too.

        One transaction: the catalogue update, the ``strategy_listing_events`` row
        and the ``audit_events`` row (rule 6) stand or fall together. The move is
        conditional on the status the desk read (``where status = :from``), so a
        concurrent change makes it a no-op, never an overwrite. Returns True if
        the status moved.
        """
        params: dict[str, Any] = {
            "gs": result.outcome,
            "now": now,
            "gate": json.dumps(gate_json(result)),
            "summary": json.dumps(summary),
            "id": row.id,
            "from": row.status,
        }
        moved = False
        async with as_system(self._engine) as conn:
            if change is not None:
                params["to"] = change.to_status.value.lower()
                params["beta"] = change.beta_unchecked
                got = await conn.execute(
                    text(
                        "update strategy_catalogue set status = :to, gate_status = :gs, "
                        "gate_checked_at = :now, gate_result = cast(:gate as jsonb), "
                        "backtest_summary = cast(:summary as jsonb), "
                        "paper_started_at = case when cast(:to as text) = 'paper' "
                        "then cast(:now as timestamptz) else paper_started_at end, "
                        "listed_at = case when cast(:to as text) = 'listed' "
                        "then cast(:now as timestamptz) else listed_at end, "
                        "published = (cast(:to as text) = 'listed'), "
                        "beta_unchecked = :beta "
                        "where id = cast(:id as uuid) and status = :from"
                    ),
                    params,
                )
                moved = got.rowcount == 1
                if moved:
                    await conn.execute(
                        text(
                            "insert into strategy_listing_events "
                            "(slug, version, from_status, to_status, reason, actor, at) "
                            "values (:slug, :v, :frm, :to, :reason, :actor, :now)"
                        ),
                        {
                            "slug": row.slug,
                            "v": row.version,
                            "frm": change.from_status.value.lower(),
                            "to": params["to"],
                            "reason": change.reason,
                            "actor": actor,
                            "now": now,
                        },
                    )
                    await write_audit(
                        conn,
                        user_id=None,
                        actor=Actor("system", actor),
                        action=STATUS_CHANGED,
                        subject=Subject("strategy", f"{row.slug}@{row.version}"),
                        inputs={
                            "from": change.from_status.value.lower(),
                            "to": params["to"],
                            "gate_status": result.outcome,
                            "beta_unchecked": change.beta_unchecked,
                            "reason": change.reason,
                        },
                        # No hashes: the audit secret-scan reads a hex digest as a key. The gate
                        # (with spec and data hashes) is on the catalogue row itself.
                        payload={
                            "summary": summary,
                            "tests": {t.name: t.passed for t in result.tests},
                            "robustness_lines": list(result.robustness_lines),
                        },
                    )
            if not moved:
                await conn.execute(
                    text(
                        "update strategy_catalogue set gate_status = :gs, gate_checked_at = :now, "
                        "gate_result = cast(:gate as jsonb), "
                        "backtest_summary = cast(:summary as jsonb) "
                        "where id = cast(:id as uuid)"
                    ),
                    params,
                )
        return moved
