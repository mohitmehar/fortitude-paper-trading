"""Every row the market-data ingest writes, and nothing else.

Built **around a connection**, like ``orders/persistence.py`` and for the same
reason: it cannot open a transaction of its own, so a caller cannot write half
an ingest run. The caller owns the transaction, because the caller is the only
thing that knows whether the whole run succeeded.

What is written here, and what reads it:

===========================  =================================================
``instruments``              the catalogue and the spread check; the risk
                             engine refuses an entry on an unlisted row
``instrument_spec_log``      every venue-sourced field that moved, with the
                             sync that saw it (0020). A fee or contract value
                             that changed under us invalidates every rupee
                             figure computed before it
``series`` / ``candles``     the chart, the backtester and the indicators
``funding_rates``            the hold cost, settled and predicted kept apart
``prices_latest``            the mark price every stop triggers on, and the
                             age rule 11 fails closed on
``orderbook_snapshots``      what the paper venue replays to decide what an
                             order would really have filled at (D7)
``fx_rates``                 rupees per dollar; rule 1's whole basis
``service_heartbeats``       the admin health panel's "last seen", and the one
                             place an ingest that has stopped running is
                             visible as something other than an old price
===========================  =================================================

**Every figure is a ``Decimal`` bound to a string in the parameters** (R10).
``NUMERIC(38,18)`` columns are handed ``str(value)``, never a float: psycopg
would accept a float and Postgres would store the nearest representable
number, which is how a tick size stops being a tick size.

**No audit rows.** Rule 6 names cards, risk checks, order changes and STOP;
market data is none of those, and 0020 gave the spec log the job of saying what
changed and when. The spec-log row is written in the same transaction as the
``instruments`` update, which is the part of rule 6's shape that does apply.

**Scoping.** Every table here is reference data: the same for everyone, no
``user_id`` column, written only by ``fortitude_system`` (0013, 0019, 0023). So
the warning about an explicit ``user_id`` scope does not bite - there is
nothing to scope - and a query here cannot be a cross-user read because no row
belongs to a user.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from fortitude_core.instruments import BY_SYMBOL, ListingDecision
from fortitude_core.venues.base import (
    Candle,
    FundingRate,
    OrderBook,
    PriceSnapshot,
    ProductSpec,
    Resolution,
    VenueName,
)

__all__ = [
    "SPEC_LOG_FIELDS",
    "MarketDataStore",
    "SeriesSource",
]


class SeriesSource:
    """``series.source`` values this module writes.

    ``DELTA`` is the venue's own and the only one :meth:`ensure_series` can
    write, because that method hard-codes ``licence_tag = 'displayable'`` and a
    backup row claiming to be showable would be a licence breach rather than a
    bug (R16).

    ``BINANCE`` is written only by :meth:`ensure_backup_series`, which takes its
    ``licence_tag`` from the caller's plan and refuses ``delta``. The two
    methods are separate so that neither can write the other's rows by passing
    a different string.
    """

    DELTA: Final = "delta"
    BINANCE: Final = "binance"


#: The venue-sourced columns whose changes go in ``instrument_spec_log``, and
#: the ``ProductSpec`` attribute each comes from.
#:
#: ``listed`` is in the list although it is ours rather than the venue's,
#: because "when did this instrument stop being tradeable" is the question the
#: log gets asked first, and the spread check that decides it runs here.
#: ``display_name``, ``market_hours_profile`` and ``underlying_symbol`` are
#: not: they are product decisions in ``BETA_INSTRUMENTS`` and a sync never
#: moves them, so logging them would only record releases.
SPEC_LOG_FIELDS: Final[tuple[str, ...]] = (
    "contract_value",
    "contract_unit",
    "tick_size",
    "min_size_contracts",
    "maker_fee_rate",
    "taker_fee_rate",
    "max_leverage_venue",
    "funding_interval_hours",
    "initial_margin_fraction",
    "maintenance_margin_fraction",
    "liquidation_fee_rate",
    "max_leverage_notional",
    "impact_size_contracts",
    "quoting_asset",
    "settling_asset",
    "product_id",
    "listed",
)


#: The ``select`` behind :meth:`MarketDataStore.spec_snapshot`, built once from
#: :data:`SPEC_LOG_FIELDS` so the read and the change comparison cannot drift
#: apart. Every interpolated name is an identifier from that constant and both
#: values stay bound parameters, which is why the S608 exemption is here and
#: nowhere else in this module.
_SPEC_SELECT: Final = (
    "select symbol, "  # noqa: S608
    + ", ".join(SPEC_LOG_FIELDS)
    + " from instruments where venue = :venue and env = :env"
)


def _text(value: object) -> str | None:
    """A column value as the spec log stores it: text, or null.

    Text rather than a typed column because the set of fields grows whenever a
    product field starts mattering, and ``str`` of a ``Decimal`` is its exact
    digits - which is what makes the stored value readable as the venue sent
    it rather than as Postgres padded it.
    """
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _same(before: object, after: object) -> bool:
    """Did this field actually move? Numbers by value, everything else by text.

    This distinction is the difference between a useful log and a useless one.
    ``instruments.taker_fee_rate`` is ``NUMERIC(38,18)``, so a fee the venue
    publishes as ``0.0005`` comes back as ``0.000500000000000000``. Comparing
    the text would report **every numeric field as changed on every sync** -
    thirteen rows an hour per instrument, burying the one that matters - and
    comparing a parsed ``Decimal`` with ``==`` is exact, so a real change in
    the eighteenth place is still a change.
    """
    if before is None or after is None:
        return before is None and after is None
    if isinstance(before, bool) or isinstance(after, bool):
        return bool(before) == bool(after)
    if isinstance(before, Decimal | int) and isinstance(after, Decimal | int):
        return Decimal(before) == Decimal(after)
    return _text(before) == _text(after)


def _levels(levels: Iterable[Any]) -> list[list[str]]:
    """``[["118432.5", "14"], ...]``, best first.

    Strings because they are ``Decimal``: 0019 says so in a comment and means
    it - a JSON number is a float, and a float in the book is a float in the
    fill price.
    """
    return [[str(level.price), str(level.size)] for level in levels]


@dataclass(frozen=True, slots=True)
class CandleWrite:
    """How many bars went in, and how many were refused and why."""

    written: int = 0
    refused: tuple[str, ...] = ()


class MarketDataStore:
    """Row writers for one transaction.

    ``env`` is ``instruments.env``, which is the one ``env`` column in the
    schema whose CHECK does **not** allow ``'paper'`` - it names the venue
    environment the specs were read from, ``testnet`` or ``live``, not whether
    money is at stake. It has no default here for exactly that reason.
    """

    def __init__(
        self,
        conn: AsyncConnection,
        *,
        env: str,
        venue: VenueName = VenueName.DELTA_INDIA,
    ) -> None:
        self.conn = conn
        self.env = env
        self.venue = venue

    @property
    def _scope(self) -> dict[str, str]:
        return {"venue": str(self.venue.value), "env": self.env}

    # ------------------------------------------------------------------
    # instruments
    # ------------------------------------------------------------------
    async def instrument_ids(self) -> dict[str, UUID]:
        """``symbol -> id`` for this venue and environment.

        Everything else here is keyed on ``instrument_id``, so a job that has
        not synced yet writes nothing rather than inventing a row - which is
        the right order: a price for an instrument nobody has looked at is not
        a price anybody should act on.
        """
        rows = await self.conn.execute(
            text("select symbol, id from instruments where venue = :venue and env = :env"),
            self._scope,
        )
        return {str(row.symbol): UUID(str(row.id)) for row in rows}

    async def spec_snapshot(self) -> dict[str, dict[str, Any]]:
        """The current value of every :data:`SPEC_LOG_FIELDS` column, by symbol.

        Read before the upsert so the log can say what moved. Columns are named
        rather than ``select *``: a column added by a later migration must not
        change what this reads, and one renamed under us should fail here.
        """
        rows = await self.conn.execute(text(_SPEC_SELECT), self._scope)
        return {
            str(row.symbol): {field: getattr(row, field) for field in SPEC_LOG_FIELDS}
            for row in rows
        }

    async def upsert_instrument(
        self, spec: ProductSpec, decision: ListingDecision, *, at: datetime
    ) -> UUID:
        """Write one instrument's specs and listing verdict. Returns its id.

        ``listed`` comes from the spread check every sync, never from what the
        row said before: an instrument whose book has widened has to stop being
        tradeable on this run, not on the next one that happens to look.
        """
        catalogue = BY_SYMBOL[spec.symbol]
        row = await self.conn.execute(
            text(
                """
                insert into instruments
                  (venue, env, symbol, product_id, display_name, underlying_symbol,
                   contract_value, contract_unit, quoting_asset, settling_asset,
                   tick_size, min_size_contracts, maker_fee_rate, taker_fee_rate,
                   max_leverage_venue, funding_interval_hours, market_hours_profile,
                   listed, spread_bps_last, spread_checked_at,
                   initial_margin_fraction, maintenance_margin_fraction,
                   liquidation_fee_rate, max_leverage_notional, impact_size_contracts,
                   updated_at)
                values
                  (:venue, :env, :symbol, :product_id, :display_name, :underlying_symbol,
                   :contract_value, :contract_unit, :quoting_asset, :settling_asset,
                   :tick_size, :min_size_contracts, :maker_fee_rate, :taker_fee_rate,
                   :max_leverage_venue, :funding_interval_hours, :market_hours_profile,
                   :listed, :spread_bps_last, :spread_checked_at,
                   :initial_margin_fraction, :maintenance_margin_fraction,
                   :liquidation_fee_rate, :max_leverage_notional, :impact_size_contracts,
                   :at)
                on conflict (venue, env, symbol) do update set
                   product_id = excluded.product_id,
                   display_name = excluded.display_name,
                   underlying_symbol = excluded.underlying_symbol,
                   contract_value = excluded.contract_value,
                   contract_unit = excluded.contract_unit,
                   quoting_asset = excluded.quoting_asset,
                   settling_asset = excluded.settling_asset,
                   tick_size = excluded.tick_size,
                   min_size_contracts = excluded.min_size_contracts,
                   maker_fee_rate = excluded.maker_fee_rate,
                   taker_fee_rate = excluded.taker_fee_rate,
                   max_leverage_venue = excluded.max_leverage_venue,
                   funding_interval_hours = excluded.funding_interval_hours,
                   market_hours_profile = excluded.market_hours_profile,
                   listed = excluded.listed,
                   spread_bps_last = excluded.spread_bps_last,
                   spread_checked_at = excluded.spread_checked_at,
                   initial_margin_fraction = excluded.initial_margin_fraction,
                   maintenance_margin_fraction = excluded.maintenance_margin_fraction,
                   liquidation_fee_rate = excluded.liquidation_fee_rate,
                   max_leverage_notional = excluded.max_leverage_notional,
                   impact_size_contracts = excluded.impact_size_contracts,
                   updated_at = excluded.updated_at
                returning id
                """
            ),
            {
                **self._scope,
                "symbol": spec.symbol,
                "product_id": spec.product_id,
                "display_name": catalogue.display_name,
                "underlying_symbol": catalogue.underlying_symbol or spec.underlying_symbol,
                "contract_value": str(spec.contract_value),
                "contract_unit": spec.contract_unit,
                "quoting_asset": spec.quoting_asset,
                "settling_asset": spec.settling_asset,
                "tick_size": str(spec.tick_size),
                "min_size_contracts": spec.min_size_contracts,
                "maker_fee_rate": str(spec.maker_fee_rate),
                "taker_fee_rate": str(spec.taker_fee_rate),
                "max_leverage_venue": str(spec.max_leverage_venue),
                "funding_interval_hours": spec.funding_interval_hours,
                "market_hours_profile": str(catalogue.market_hours_profile.value),
                "listed": decision.listed,
                "spread_bps_last": (
                    None if decision.spread_bps is None else str(decision.spread_bps)
                ),
                "spread_checked_at": at,
                "initial_margin_fraction": _opt(spec.initial_margin_fraction),
                "maintenance_margin_fraction": _opt(spec.maintenance_margin_fraction),
                "liquidation_fee_rate": _opt(spec.liquidation_fee_rate),
                "max_leverage_notional": _opt(spec.max_leverage_notional),
                "impact_size_contracts": spec.impact_size_contracts,
                "at": at,
            },
        )
        return UUID(str(row.scalar_one()))

    async def log_spec_changes(
        self,
        instrument_id: UUID,
        *,
        before: Mapping[str, Any] | None,
        spec: ProductSpec,
        decision: ListingDecision,
        at: datetime,
        observed_by: str = "product_sync",
    ) -> tuple[str, ...]:
        """One ``instrument_spec_log`` row per field that moved.

        ``before`` is ``None`` for an instrument seen for the first time, and
        nothing is logged then: a first sync is not a change, and eighteen rows
        saying "was null, now the venue's value" would bury the one that
        matters later.
        """
        if before is None:
            return ()

        after = dict(_after_values(spec, decision))
        changed = [field for field in SPEC_LOG_FIELDS if not _same(before.get(field), after[field])]
        if not changed:
            return ()

        await self.conn.execute(
            text(
                """
                insert into instrument_spec_log
                  (instrument_id, at, field, old_value, new_value, observed_by)
                values (:instrument_id, :at, :field, :old_value, :new_value, :observed_by)
                """
            ),
            [
                {
                    "instrument_id": instrument_id,
                    "at": at,
                    "field": field,
                    "old_value": _text(before.get(field)),
                    "new_value": _text(after[field]),
                    "observed_by": observed_by,
                }
                for field in changed
            ],
        )
        return tuple(changed)

    async def unlist_retired(self, symbols: Sequence[str], *, at: datetime) -> tuple[str, ...]:
        """Unlist every instrument that is no longer one of ``symbols``.

        The upsert only touches what is still in the catalogue, so a contract
        we replaced (the venue closed the xStock perpetuals on 30 Nov 2026)
        would stay ``listed`` for good, shown beside its replacement with a
        dead price. The row stays, because old trades point at it, and
        a close is never blocked. Logged like any other spec change.
        """
        rows = await self.conn.execute(
            text(
                """
                with gone as (
                  update instruments set listed = false, updated_at = :at
                   where venue = :venue and env = :env and listed
                     and not (symbol = any(cast(:symbols as text[])))
                  returning id, symbol
                ), logged as (
                  insert into instrument_spec_log
                    (instrument_id, at, field, old_value, new_value, observed_by)
                  select id, :at, 'listed', :was, :now_is, 'product_sync' from gone
                )
                select symbol from gone order by symbol
                """
            ),
            {
                **self._scope,
                "at": at,
                "symbols": list(symbols),
                "was": _text(True),
                "now_is": _text(False),
            },
        )
        return tuple(str(row.symbol) for row in rows)

    # ------------------------------------------------------------------
    # prices and books
    # ------------------------------------------------------------------
    async def write_price(self, instrument_id: UUID, snapshot: PriceSnapshot) -> bool:
        """Upsert ``prices_latest``. Returns whether the row moved.

        **An older message never moves a price back** (spec 01, acceptance test
        5). The ``where`` on the update is the whole of that rule: a REST poll
        that overtakes a socket message, or a retry that lands late, is a
        no-op rather than a price going backwards in time. A caller that wants
        to know whether it was ignored gets ``False``.

        ``ts`` is the venue's, never ``now()``. The age of this row is what
        rule 11 fails closed on, so stamping it with our own clock would make
        every stale price look fresh - which is the one failure that cannot be
        allowed to be quiet.
        """
        result = await self.conn.execute(
            text(
                """
                insert into prices_latest
                  (instrument_id, mark, index_price, best_bid, best_ask, last, ts)
                values (:instrument_id, :mark, :index_price, :best_bid, :best_ask, :last, :ts)
                on conflict (instrument_id) do update set
                   mark = excluded.mark,
                   index_price = excluded.index_price,
                   best_bid = excluded.best_bid,
                   best_ask = excluded.best_ask,
                   last = excluded.last,
                   ts = excluded.ts
                 where prices_latest.ts < excluded.ts
                """
            ),
            {
                "instrument_id": instrument_id,
                "mark": _opt(snapshot.mark),
                "index_price": _opt(snapshot.index_price),
                "best_bid": _opt(snapshot.best_bid),
                "best_ask": _opt(snapshot.best_ask),
                "last": _opt(snapshot.last),
                "ts": snapshot.ts,
            },
        )
        return bool(result.rowcount)

    async def write_book(self, instrument_id: UUID, book: OrderBook) -> None:
        """Record one depth snapshot (D7).

        ``bid_levels`` and ``ask_levels`` are counted from the arrays actually
        stored, not from what was asked for: a thin book at 03:00 may not have
        twenty levels, and 0019's constraint refuses a count that disagrees
        with its array - correctly, but at insert time rather than here.
        """
        bids, asks = _levels(book.bids), _levels(book.asks)
        await self.conn.execute(
            text(
                """
                insert into orderbook_snapshots
                  (instrument_id, ts, bids, asks, bid_levels, ask_levels, venue_sequence)
                values
                  (:instrument_id, :ts, cast(:bids as jsonb), cast(:asks as jsonb),
                   :bid_levels, :ask_levels, :venue_sequence)
                on conflict (instrument_id, ts) do update set
                   bids = excluded.bids,
                   asks = excluded.asks,
                   bid_levels = excluded.bid_levels,
                   ask_levels = excluded.ask_levels,
                   venue_sequence = excluded.venue_sequence
                """
            ),
            {
                "instrument_id": instrument_id,
                "ts": book.ts,
                "bids": json.dumps(bids),
                "asks": json.dumps(asks),
                "bid_levels": len(bids),
                "ask_levels": len(asks),
                "venue_sequence": book.venue_sequence,
            },
        )

    async def sweep_orderbook_snapshots(self, *, before: datetime) -> int:
        """Drop snapshots older than ``before``. Returns how many went.

        D7 keeps thirty days (Assumption, ``ORDERBOOK_SNAPSHOT_RETENTION_DAYS``,
        OPEN-QUESTIONS Q10) - roughly 700k rows a month at eight instruments.
        0013 grants DELETE on reference data and nowhere else, which is what
        makes this the one kind of row the system does remove.
        """
        result = await self.conn.execute(
            text("delete from orderbook_snapshots where ts < :before"),
            {"before": before},
        )
        return int(result.rowcount or 0)

    # ------------------------------------------------------------------
    # candles and funding
    # ------------------------------------------------------------------
    async def ensure_series(self, instrument_id: UUID, symbol: str) -> UUID:
        """The venue's own series for this instrument, created once.

        ``licence_tag`` is ``displayable`` because this is the venue's own data,
        which is what the chart shows. Nothing here can write an ``internal``
        series, and nothing here writes a Binance one - that is the backup
        loader's, and the import-linter contract keeps the two apart so that
        backup history can never price a paper fill.
        """
        row = await self.conn.execute(
            text(
                """
                insert into series (source, symbol, instrument_id, licence_tag)
                values (:source, :symbol, :instrument_id, 'displayable')
                on conflict (source, symbol) do update
                   set instrument_id = excluded.instrument_id
                returning id
                """
            ),
            {"source": SeriesSource.DELTA, "symbol": symbol, "instrument_id": instrument_id},
        )
        return UUID(str(row.scalar_one()))

    async def ensure_backup_series(
        self,
        instrument_id: UUID,
        *,
        symbol: str,
        source: str,
        licence_tag: str,
    ) -> UUID:
        """A stand-in series from somewhere that is not the venue, created once.

        Separate from :meth:`ensure_series` rather than a parameter on it,
        because the two differ in the one way that matters: that one may only
        ever write ``displayable``, and this one may never write ``delta``.
        Collapsing them into a single method with a ``source`` argument is how a
        backup row eventually gets written as the venue's own.

        ``symbol`` is the **source's** symbol (``CLUSDT``), not ours. It is
        internal and never shown: rule 9's reasoning extends past the venue's
        name to any third party's, and ``series.symbol`` is unique per source,
        so storing their spelling is also what keeps a re-run idempotent.

        ``licence_tag`` comes from the caller's
        :class:`~fortitude_core.venues.base.BackupSeriesPlan`: ``internal`` for
        oil, and ``displayable`` for gold on a pre-existing (Assumption) about
        Binance's terms. It is not defaulted here: a default
        would be the one place a wrong value could enter silently, and R16 makes
        that a licence breach rather than a bug.
        """
        if source == SeriesSource.DELTA:
            raise ValueError("a backup series cannot claim to be the venue's own")
        if licence_tag not in ("displayable", "internal"):
            raise ValueError(f"unknown licence_tag {licence_tag!r}")
        # The plan's symbol can change: gold's daily series moved from XAUTUSDT
        # to PAXGUSDT for depth (ADR 0009). Migration 0032 allows one backup
        # series per (instrument, source), so the old row is unlinked from the
        # instrument first - kept, with its bars, but no longer what a reader of
        # "this instrument's backup series" finds. Nothing is deleted.
        await self.conn.execute(
            text(
                "update series set instrument_id = null "
                "where instrument_id = :instrument_id and source = :source and symbol <> :symbol"
            ),
            {"instrument_id": instrument_id, "source": source, "symbol": symbol},
        )
        row = await self.conn.execute(
            text(
                """
                insert into series (source, symbol, instrument_id, licence_tag)
                values (:source, :symbol, :instrument_id, :licence_tag)
                on conflict (source, symbol) do update
                   set instrument_id = excluded.instrument_id,
                       licence_tag = excluded.licence_tag
                returning id
                """
            ),
            {
                "source": source,
                "symbol": symbol,
                "instrument_id": instrument_id,
                "licence_tag": licence_tag,
            },
        )
        return UUID(str(row.scalar_one()))

    async def write_candles(
        self, series_id: UUID, resolution: Resolution, candles: Sequence[Candle]
    ) -> CandleWrite:
        """Upsert bars. A re-run writes nothing twice (spec 01, test 2).

        A bar whose high is below its low is refused rather than written: it is
        a shape error at the venue or in the parse, 0007's
        ``candles_high_is_highest`` would reject the whole batch for it, and
        one bad bar is not a reason to lose the other 499. The refusal is
        reported, not swallowed.
        """
        rows: list[dict[str, Any]] = []
        refused: list[str] = []
        for candle in candles:
            if candle.high < candle.low:
                refused.append(candle.ts.isoformat())
                continue
            rows.append(
                {
                    "series_id": series_id,
                    "resolution": str(resolution.value),
                    "ts": candle.ts,
                    "open": str(candle.open),
                    "high": str(candle.high),
                    "low": str(candle.low),
                    "close": str(candle.close),
                    "volume": str(candle.volume),
                }
            )

        if rows:
            await self.conn.execute(
                text(
                    """
                    insert into candles
                      (series_id, resolution, ts, open, high, low, close, volume)
                    values
                      (:series_id, :resolution, :ts, :open, :high, :low, :close, :volume)
                    on conflict (series_id, resolution, ts) do update set
                       open = excluded.open,
                       high = excluded.high,
                       low = excluded.low,
                       close = excluded.close,
                       volume = excluded.volume
                    """
                ),
                rows,
            )
        return CandleWrite(written=len(rows), refused=tuple(refused))

    async def write_funding(self, instrument_id: UUID, rates: Sequence[FundingRate]) -> int:
        """Upsert funding observations, settled and predicted.

        **A prediction never overwrites a settlement.** 0007 keys the table on
        ``(instrument_id, ts)``, so the predicted rate for a window and the
        rate that window actually settled at collide - and "what did it cost
        me" has to win over "what we thought it would", or a backtest ends up
        marking its own homework. The ``where`` clause is that rule.
        """
        if not rates:
            return 0
        result = await self.conn.execute(
            text(
                """
                insert into funding_rates (instrument_id, ts, rate, interval_hours, predicted)
                values (:instrument_id, :ts, :rate, :interval_hours, :predicted)
                on conflict (instrument_id, ts) do update set
                   rate = excluded.rate,
                   interval_hours = excluded.interval_hours,
                   predicted = excluded.predicted
                 where not excluded.predicted or funding_rates.predicted
                """
            ),
            [
                {
                    "instrument_id": instrument_id,
                    "ts": rate.ts,
                    "rate": str(rate.rate),
                    "interval_hours": rate.interval_hours,
                    "predicted": rate.predicted,
                }
                for rate in rates
            ],
        )
        return int(result.rowcount or 0)

    # ------------------------------------------------------------------
    # fx and heartbeats
    # ------------------------------------------------------------------
    async def write_fx_rate(
        self, *, ts: datetime, rate: Decimal, source: str, source_ref: str | None
    ) -> None:
        """One ``USDINR`` observation. Rule 1's whole basis.

        ``source`` is recorded per row because D7 leaves the choice open, and
        which source a given rupee figure came from is a question the trader is
        entitled to an answer to - it cannot be reconstructed from config after
        the fact. ``source_ref`` is internal and never shown (rule 9).
        """
        await self.conn.execute(
            text(
                """
                insert into fx_rates (pair, ts, rate, source, source_ref)
                values ('USDINR', :ts, :rate, :source, :source_ref)
                on conflict (pair, ts) do update set
                   rate = excluded.rate,
                   source = excluded.source,
                   source_ref = excluded.source_ref,
                   fetched_at = now()
                """
            ),
            {"ts": ts, "rate": str(rate), "source": source, "source_ref": source_ref},
        )

    async def latest_fx(self, *, source: str | None = None) -> datetime | None:
        """When the newest ``USDINR`` row was stamped, optionally of one source."""
        sql = "select max(ts) from fx_rates where pair = 'USDINR'"
        params: dict[str, str] = {}
        if source is not None:
            sql += " and source = :source"
            params["source"] = source
        value = (await self.conn.execute(text(sql), params)).scalar()
        return value if isinstance(value, datetime) else None

    async def feed_states(self) -> dict[str, str]:
        """``symbol -> the feed state the last run recorded``.

        Read back out of ``service_heartbeats`` so that a stateless job body
        can still tell a feed that has *recovered* from one that was fine all
        along. Spec 01 names ``feed.recovered`` as an event, and a recovery is
        by definition a comparison with the run before - the heartbeat row is
        the only thing that remembers it, and it is already being written.

        A symbol with no row yet simply is not in the mapping, which is
        different from one recorded as ``down``.
        """
        rows = await self.conn.execute(
            text(
                "select service, detail->>'state' as state from service_heartbeats "
                " where service like 'feed:%'"
            )
        )
        return {
            str(row.service).removeprefix("feed:"): str(row.state)
            for row in rows
            if row.state is not None
        }

    async def beat(self, service: str, *, at: datetime, detail: Mapping[str, Any]) -> None:
        """Upsert ``service_heartbeats``. How the ingest's own health is seen.

        Spec 06 names ``feed:<symbol>`` as one of the services, and this is
        what fills it. It matters more than it looks: without it, an ingest
        that has stopped running is indistinguishable from a venue that has
        stopped quoting - both are just an old ``prices_latest.ts`` - and the
        admin health panel would show "price 40 minutes old" with nothing to
        say why.

        ``detail`` carries no free text from anywhere but our own code: an
        exception's *type* and never its message (rule 12 - a message can carry
        a URL or a header), and ages rounded, so nothing in it can look like a
        secret or like a 38-digit figure.
        """
        await self.conn.execute(
            text(
                """
                insert into service_heartbeats (service, beat_at, detail)
                values (:service, :at, cast(:detail as jsonb))
                on conflict (service) do update set
                   beat_at = excluded.beat_at,
                   detail = excluded.detail
                """
            ),
            {"service": service, "at": at, "detail": json.dumps(dict(detail), default=str)},
        )


def _opt(value: Decimal | None) -> str | None:
    """A nullable ``NUMERIC(38,18)`` parameter. ``str``, never float (R10)."""
    return None if value is None else str(value)


def _after_values(spec: ProductSpec, decision: ListingDecision) -> Iterable[tuple[str, Any]]:
    """What the row will hold, in :data:`SPEC_LOG_FIELDS` order."""
    values: dict[str, Any] = {
        "contract_value": spec.contract_value,
        "contract_unit": spec.contract_unit,
        "tick_size": spec.tick_size,
        "min_size_contracts": spec.min_size_contracts,
        "maker_fee_rate": spec.maker_fee_rate,
        "taker_fee_rate": spec.taker_fee_rate,
        "max_leverage_venue": spec.max_leverage_venue,
        "funding_interval_hours": spec.funding_interval_hours,
        "initial_margin_fraction": spec.initial_margin_fraction,
        "maintenance_margin_fraction": spec.maintenance_margin_fraction,
        "liquidation_fee_rate": spec.liquidation_fee_rate,
        "max_leverage_notional": spec.max_leverage_notional,
        "impact_size_contracts": spec.impact_size_contracts,
        "quoting_asset": spec.quoting_asset,
        "settling_asset": spec.settling_asset,
        "product_id": spec.product_id,
        "listed": decision.listed,
    }
    return ((field, values[field]) for field in SPEC_LOG_FIELDS)
