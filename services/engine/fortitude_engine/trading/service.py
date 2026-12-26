"""The trade service: the one place the HTTP surface reaches the engine.

Reads (instruments, candles, positions, orders, stop-odds) are queries. Writes
are two: building a card and placing an order. Both go through the engine's own
functions, nothing else:

- a card is :func:`fortitude_engine.risk.cardbuild.build_card`, which sizes with
  ``size_the_trade`` and judges with ``check(..., "card_build")``;
- an order is :class:`fortitude_engine.orders.OrderEngine`: ``submit_card``
  (``card_build`` again, on fresh figures), ``approve``, ``send`` (``pre_send``)
  and the paper venue. There is no second path to an order here, and no
  ``insert into orders`` anywhere in this file.

**State.** The paper venue holds its wallet, resting orders and stops in
memory. One :class:`TradeHost` per process keeps one session per trader so a
stop placed in one request is still watched in the next. The wallet is rebuilt
from ``paper_ledger`` after a restart; open positions and resting orders are
**not**, so while the database shows exposure the session does not know about,
new entries are refused (rule 11) and the trader is told why. Reads, and the
venue's own stop handling, are never gated on that.
"""

from __future__ import annotations

import asyncio
import json
import time
import zlib
from collections.abc import AsyncIterator, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from decimal import ROUND_CEILING, Decimal
from typing import Any, Final, Literal, Protocol
from uuid import UUID, uuid4

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from fortitude_core.audit import Actor, Subject, write_audit
from fortitude_core.instruments import BY_SYMBOL
from fortitude_core.market_hours import MarketHolidays
from fortitude_core.money import MONEY_CONTEXT, PAISE_PER_RUPEE, Paise
from fortitude_core.timeutil import utc_now
from fortitude_core.venues.base import VenueError
from fortitude_engine.contracts import (
    CROSS_RESERVE_BPS,
    DEFAULT_MARGIN_MODE,
    InstrumentSpec,
    MarginMode,
    fee_usd,
    gst_usd,
    liquidation_price,
    notional_usd,
    round_to_tick,
    usd_to_paise,
)
from fortitude_engine.instruments import load_specs
from fortitude_engine.orders import Card, OrderEngine
from fortitude_engine.orders.persistence import PostgresJournal
from fortitude_engine.orders.result import TradeResult
from fortitude_engine.paper import PaperVenue
from fortitude_engine.paper.behaviour import BOOK_MAX_AGE_SECONDS
from fortitude_engine.paper.book import BookFill, OrderBookSnapshot, walk
from fortitude_engine.paper.venue import LedgerRow
from fortitude_engine.reconcile import Reconciler
from fortitude_engine.risk import StopMoveDraft, check, check_stop_move
from fortitude_engine.risk.cardbuild import (
    DEFAULT_HOLD_DAYS,
    CardRefusal,
    bounded,
    build_card,
    choose_leverage,
    default_target,
)
from fortitude_engine.risk.checks import MAX_LEVERAGE, PRICE_BLOCK_SECONDS
from fortitude_engine.risk.context import (
    claim_instrument,
    gate_for,
    load_holidays,
    load_instrument_owner,
    release_idle_instruments,
)
from fortitude_engine.risk.stoprisk import (
    distance_to_stop_paise,
    loss_at_stop_paise,
    price_move_paise,
)
from fortitude_engine.risk.types import (
    GuardState,
    IntentDraft,
    Limits,
    Phase,
    RiskContext,
    RiskDecision,
)
from fortitude_engine.trading.feed import DbFeed
from fortitude_engine.trading.livebook import LiveBookSource, snapshot_from_venue
from fortitude_engine.trading.models import (
    AccountView,
    CandleBar,
    CandlesResult,
    CardResult,
    CloseAllOutcome,
    ClosePositionPreview,
    ClosePreviewView,
    EntryCancelled,
    HaltedOwner,
    InstrumentView,
    LeverageContext,
    LeverageLevelView,
    OrderView,
    PlaceResult,
    PositionClosed,
    PositionView,
    ResetBlocked,
    ResetOutcome,
    ResetPreviewView,
    ResumedView,
    SizedCard,
    StopMoved,
    StopPreview,
    StopReceiptView,
    StopStateView,
    TradeRefusal,
)
from fortitude_engine.trading.recovery import recover_session, users_with_exposure
from fortitude_engine.trading.runs import RunOwner, load_run, settle_signal
from fortitude_engine.trading.sizing import distance_pct, stop_for_position, target_from_multiple
from fortitude_engine.trading.stopodds import DailyBar, StopOdds, count_stop_odds
from fortitude_engine.venues import VenueFill, VenuePosition

__all__ = [
    "CARD_LIFETIME",
    "INTERVALS",
    "LIVE_BOOK_TIMEOUT_SECONDS",
    "RANGES",
    "REPRICE_FRACTION",
    "SystemClock",
    "TradeDb",
    "TradeHost",
    "TradeService",
]

CARD_LIFETIME: Final = timedelta(minutes=10)

# Cards he starts himself. A ticket preview and a card he reviewed look the same
# in `trade_cards` (both `awaiting_approval`), so STOP withdraws them but does
# not count them on its receipt.
_HAND_STARTED_CARDS: Final = frozenset({"manual", "chart"})
"""Spec 04 / D7: a manual card lasts ten minutes."""

REPRICE_FRACTION: Final = Decimal("0.5")
"""Spec 04: price moved more than half the stop distance means re-price or expire."""

LIVE_BOOK_TIMEOUT_SECONDS: Final = 3.0
"""Assumption: how long a fill waits for the live book before it falls back to
the stored snapshot (and so, almost always, to a refusal). A book that takes
longer than this to arrive is not a live book."""

EXIT_BOOK_SHARE_SECONDS: Final = 2.0
"""Assumption (review R5): how long one live read of a book serves the exit
watch of every trader holding that instrument. The poll runs every 2 s, so this
is one read per instrument per poll, however many traders hold it."""

SESSION_IDLE_SECONDS: Final = 300.0

#: The longest one trader's turn may take in a stop-watcher or reconciler pass.
#: Three positions' live books at 3 s each fit inside it. (Assumption)
TRADER_PASS_SECONDS: Final = 20.0
"""Assumption: five minutes. A session with nothing open and no use for this
long is dropped from memory and rebuilt from the ledger when next needed."""

LEVERAGE_ABOVE_CAP_SENTENCE: Final = "That is above the most leverage allowed."

INTERVALS: Final = ("1m", "5m", "15m", "1h", "4h", "1d")
_STORED: Final = {"1m": "1m", "5m": "1m", "15m": "15m", "1h": "1h", "4h": "1h", "1d": "1d"}
log = structlog.get_logger(__name__)

_BUCKET: Final = {"5m": (timedelta(minutes=5), 5), "4h": (timedelta(hours=4), 4)}
RANGES: Final = {
    "1d": timedelta(days=1),
    "5d": timedelta(days=5),
    "1mo": timedelta(days=31),
    "3mo": timedelta(days=93),
    "1y": timedelta(days=366),
}
_MAX_BARS: Final = 5000

#: Venue reject codes to a sentence a trader can read. Rule 9: no venue name.
REJECT_SENTENCES: Final[dict[str, str]] = {
    "STALE_BOOK": "Prices are too old to fill against, so nothing was placed.",
    "NO_LIQUIDITY": "There is not enough on the book to fill this, so nothing was placed.",
    "DEPTH_EXHAUSTED": "There is not enough on the book to fill this, so nothing was placed.",
    "INSUFFICIENT_MARGIN": "There is not enough free money for this trade.",
    "BELOW_MIN_SIZE": "This is smaller than the smallest trade allowed.",
    "BAD_TICK": "A price is not on the allowed step, so nothing was placed.",
    "NO_FX": "Prices are paused, so nothing was placed.",
    "NO_MARK": "There is no price right now, so nothing was placed.",
    "STOP_ON_WRONG_SIDE": "The stop is on the wrong side of the price, so nothing was placed.",
    "BOOT_RECONCILE": "We are still catching up, so nothing was placed.",
}
_GENERIC_REJECT: Final = "This trade was not placed."


class SystemClock:
    def utc_now(self) -> datetime:
        return utc_now()


class TradeDb(Protocol):
    """How the service gets a transaction. The api owns the roles behind it."""

    def reader(self, user_id: UUID) -> AbstractAsyncContextManager[AsyncConnection]: ...

    def writer(self) -> AbstractAsyncContextManager[AsyncConnection]: ...


class _DbSequencer:
    """Order-id counters seeded from ``orders``, so a restart never reuses one.

    The counter only moves forward: an id minted for one trader is not in
    ``orders`` for anybody else to read until that trader's transaction commits,
    so :meth:`prime` never takes it back below what this process handed out. That
    is what lets two traders mint at once without a lock between them.
    """

    def __init__(self) -> None:
        self._next: dict[date, int] = {}

    async def prime(self, conn: AsyncConnection, day: date) -> None:
        prefix = f"FT-{day.month:02d}{day.day:02d}-"
        top = (
            await conn.execute(
                text(
                    "select max(substring(client_order_id from 9 for 4)::int) as n "
                    "from orders where client_order_id like :p"
                ),
                {"p": prefix + "%"},
            )
        ).scalar()
        self._next[day] = max(self._next.get(day, 1), int(top or 0) + 1)

    def next_counter(self, day: date) -> int:
        n = self._next[day]  # KeyError if not primed: a loud failure, not a reuse
        self._next[day] = n + 1
        return n


@dataclass
class _Session:
    venue: PaperVenue
    engine: OrderEngine
    feed: DbFeed
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    wallet_opened: bool = False
    #: Built on the first reconcile pass; it keeps the "unprotected since" clock
    #: that O4's 30-second rule needs, so it must outlive a single request.
    reconciler: Reconciler | None = None
    #: When a request or a watcher pass last bound this session, so one with
    #: nothing open can be let go (``TradeService.evict_idle``).
    last_used: datetime | None = None


class TradeHost:
    """One session per trader, and the order-id counter they share.

    There is no lock here on purpose. One held across traders used to be taken
    before a trader's database lock by an order and after it by the reconciler,
    so the two could wait for each other for ever, with every stop behind them.
    The order is now the same everywhere: the trader's advisory lock
    (``TradeService._lock_trader``), then ``_Session.lock``.
    """

    def __init__(self) -> None:
        self.sessions: dict[UUID, _Session] = {}
        self.sequencer = _DbSequencer()


@dataclass(frozen=True, slots=True)
class _Account:
    starting_paise: int
    limits: Limits


@dataclass(frozen=True, slots=True)
class _Priced:
    """What a card is built from: the risk context and the three prices."""

    ctx: RiskContext
    entry: Decimal
    stop: Decimal
    target: Decimal | None
    asked: Paise
    order_type: Literal["market", "limit"]
    marketable: bool


def _crosses(
    book: OrderBookSnapshot | None, side: Literal["long", "short"], price: Decimal
) -> bool:
    """Would a limit at ``price`` take liquidity from this book right now?

    With no book the answer is yes: an order we cannot show to be resting is
    treated as marketable, so check 5's band still applies to it.
    """
    if book is None:
        return True
    if side == "long":
        return book.best_ask is not None and price >= book.best_ask
    return book.best_bid is not None and price <= book.best_bid


class TradeService:
    def __init__(
        self,
        db: TradeDb,
        *,
        env: str,
        clock: Any | None = None,
        host: TradeHost | None = None,
        cross_reserve_bps: int = CROSS_RESERVE_BPS,
        live_books: LiveBookSource | None = None,
        book_levels: int = 20,
        allow_backup_stop_odds: bool = False,
    ) -> None:
        #: R16/rule 10, and off by default. When true, the stop-odds count may
        #: fall back to an `internal` backup daily series for an instrument
        #: whose own history is shorter than the window (oil: 44 days against a
        #: 90-day question), and the answer is labelled `backup`. Nothing else
        #: in this service reads a non-`delta` series, and nothing may: the
        #: backup bars sit about 60% below the venue's oil price. Whether a
        #: derived count may be shown at all is the owner's (Q27).
        self.allow_backup_stop_odds = allow_backup_stop_odds
        self.live_books = live_books
        # The last live book read per symbol, with when we read it (our clock,
        # not the venue's stamp). Only the exit watch reuses it (review R5); an
        # entry always reads afresh.
        self._shared_books: dict[str, tuple[OrderBookSnapshot, datetime]] = {}
        self.book_levels = book_levels
        self.trader_pass_seconds = TRADER_PASS_SECONDS
        self.cross_reserve_bps = cross_reserve_bps
        self.db = db
        self.env = env
        self.clock = clock or SystemClock()
        self.host = host or TradeHost()

    def now(self) -> datetime:
        now: datetime = self.clock.utc_now()
        return now

    # ------------------------------------------------------------------
    # reads: instruments, candles, stop-odds
    # ------------------------------------------------------------------
    async def _specs(self, conn: AsyncConnection) -> dict[UUID, InstrumentSpec]:
        load = await load_specs(conn, env=self.env)
        return {i: s for i, s in load.specs.items() if s.listed}

    async def _spec_by_symbol(self, conn: AsyncConnection, symbol: str) -> InstrumentSpec:
        for spec in (await self._specs(conn)).values():
            if spec.symbol.lower() == symbol.lower():
                return spec
        raise TradeRefusal(404, "UNKNOWN_INSTRUMENT", "We could not find that market.")

    async def instruments(self, user_id: UUID) -> list[InstrumentView]:
        now = self.now()
        async with self.db.reader(user_id) as conn:
            specs = await self._specs(conn)
            feed = DbFeed()
            await feed.refresh(
                conn, [(i, s.symbol) for i, s in specs.items()], now=now, heartbeats=False
            )
            holidays = await load_holidays(conn)
        fx = feed.usd_inr()
        out: list[InstrumentView] = []
        for spec in sorted(specs.values(), key=lambda s: s.symbol):
            gate = gate_for(spec, at=now, holidays=holidays)
            mark = feed.mark(spec.instrument_id)
            catalogue = BY_SYMBOL.get(spec.symbol)
            out.append(
                InstrumentView(
                    symbol=spec.symbol,
                    display_name=spec.display_name,
                    contract_value=bounded(spec.contract_value),
                    tick_size=bounded(spec.tick_size),
                    min_size_contracts=spec.min_size_contracts,
                    taker_fee_rate=bounded(spec.taker_fee_rate),
                    maker_fee_rate=bounded(spec.maker_fee_rate),
                    max_leverage=min(Decimal(5), spec.max_leverage_venue),
                    funding_interval_hours=spec.funding_interval_hours,
                    market_hours_profile=spec.market_hours_profile,
                    market_open=gate.market_open,
                    next_open_utc=gate.next_open_utc,
                    next_close_utc=gate.next_close_utc,
                    mark=bounded(mark[0]) if mark else None,
                    mark_age_seconds=_age(now, mark[1]) if mark else None,
                    funding_rate=_opt(feed.funding_rate(spec.instrument_id)),
                    mark_paise=(
                        int(usd_to_paise(mark[0], fx_rate=fx))
                        if mark is not None and fx is not None
                        else None
                    ),
                    note=catalogue.note if catalogue else None,
                    unit=catalogue.unit if catalogue else "unit",
                    contract_unit=spec.contract_unit,
                )
            )
        return out

    async def _series(self, conn: AsyncConnection, instrument_id: UUID) -> UUID | None:
        """The displayable series for an instrument. ``internal`` never qualifies (R16)."""
        row = (
            await conn.execute(
                text(
                    "select id from series where instrument_id = :i and source = 'delta' "
                    "and licence_tag = 'displayable' limit 1"
                ),
                {"i": instrument_id},
            )
        ).first()
        return UUID(str(row.id)) if row else None

    async def candles(
        self, user_id: UUID, symbol: str, interval: str, range_: str
    ) -> CandlesResult:
        if interval not in INTERVALS:
            raise TradeRefusal(422, "BAD_INTERVAL", "That chart timeframe is not available.")
        if range_ not in RANGES:
            raise TradeRefusal(422, "BAD_RANGE", "That chart range is not available.")
        now = self.now()
        since = now - RANGES[range_]
        async with self.db.reader(user_id) as conn:
            spec = await self._spec_by_symbol(conn, symbol)
            series = await self._series(conn, spec.instrument_id)
            rows: list[Any] = []
            if series is not None:
                rows = list(
                    (
                        await conn.execute(
                            text(
                                "select ts, open, high, low, close, volume from candles "
                                "where series_id = :s and resolution = :r and ts >= :since "
                                "order by ts desc limit :n"
                            ),
                            {
                                "s": series,
                                "r": _STORED[interval],
                                "since": since,
                                "n": _MAX_BARS * 5,
                            },
                        )
                    ).all()
                )
        bars = [CandleBar(r.ts, r.open, r.high, r.low, r.close, r.volume) for r in reversed(rows)]
        if interval in _BUCKET:
            bars = _aggregate(bars, *_BUCKET[interval])
        bars = bars[-_MAX_BARS:]
        return CandlesResult(
            spec.symbol, interval, range_, "ok" if bars else "no_data", tuple(bars)
        )

    async def _backup_series(self, conn: AsyncConnection, instrument_id: UUID) -> UUID | None:
        """The instrument's stand-in daily series, if one has been loaded.

        ``source <> 'delta'`` rather than ``= 'binance'`` so that a second
        backup source added later needs no edit here, and migration 0032's
        partial unique index on ``(instrument_id, source)`` is what keeps the
        ``limit 1`` from being a silent choice between two of them.

        No ``licence_tag`` filter, unlike :meth:`_series`, and that is the one
        deliberate exception in this file: every backup row is ``internal`` by
        construction, so filtering on ``displayable`` here would return nothing
        and the fallback would be dead code pretending to work. What stops an
        ``internal`` row reaching a screen is the caller - only
        :meth:`stop_odds` uses this, only when the owner has switched it on, and
        only to produce a count of days rather than any price from it.
        """
        row = (
            await conn.execute(
                text(
                    "select id from series where instrument_id = :i and source <> 'delta' "
                    "order by created_at limit 1"
                ),
                {"i": instrument_id},
            )
        ).first()
        return UUID(str(row.id)) if row else None

    async def stop_odds(self, user_id: UUID, symbol: str, stop_pct: Decimal, days: int) -> StopOdds:
        """How often a stop this far away was reached, over the last ``days``.

        Reads the venue's own daily bars. If they are shorter than the window
        and the owner has switched the backup source on, counts the stand-in
        series instead and labels the answer ``backup``; otherwise returns the
        venue's own short answer unchanged, which is ``not_enough_history``.

        The fallback is tried only when the venue's own history is *short*, not
        when it is merely imperfect: an instrument with 90 days of its own is
        always answered from its own, because the backup agrees closely but is
        not the same instrument.
        """
        now = self.now()
        source: Literal["venue", "backup"] = "venue"
        async with self.db.reader(user_id) as conn:
            spec = await self._spec_by_symbol(conn, symbol)
            series = await self._series(conn, spec.instrument_id)
            rows = await self._daily_bars(conn, series, days)
            if len(rows) < days and self.allow_backup_stop_odds:
                backup = await self._backup_series(conn, spec.instrument_id)
                backup_rows = await self._daily_bars(conn, backup, days)
                # Only if it is actually an improvement. A backup series that is
                # also too short should leave the answer saying how many days
                # the instrument's own history has, which is the more useful
                # number and the one a trader can act on.
                if len(backup_rows) > len(rows):
                    rows, source = backup_rows, "backup"
        bars = [DailyBar(r.ts, r.open, r.high, r.low) for r in rows]
        return count_stop_odds(bars, stop_pct=stop_pct, days=days, now=now, source=source)

    async def _daily_bars(self, conn: AsyncConnection, series: UUID | None, days: int) -> list[Any]:
        """The newest ``days`` daily bars of one series, or nothing."""
        if series is None:
            return []
        return list(
            (
                await conn.execute(
                    text(
                        "select ts, open, high, low from candles where series_id = :s "
                        "and resolution = '1d' order by ts desc limit :n"
                    ),
                    {"s": series, "n": days},
                )
            ).all()
        )

    # ------------------------------------------------------------------
    # the session: venue + engine, wallet rebuilt from the ledger
    # ------------------------------------------------------------------
    async def _account(self, conn: AsyncConnection, user_id: UUID) -> _Account:
        acct = (
            await conn.execute(
                text("select starting_paise from paper_accounts where user_id = :u"),
                {"u": user_id},
            )
        ).first()
        if acct is None:
            raise TradeRefusal(409, "NO_ACCOUNT", "Set up your practice account first.")
        row = (
            await conn.execute(
                text(
                    "select budget_paise, per_trade_loss_bps, daily_loss_bps, total_loss_bps, "
                    "account_daily_loss_bps, max_leverage, max_open_positions, "
                    "max_trades_per_day, cooldown_after_stop_min, max_stopouts_per_day, "
                    "expires_at, signed_at, version from risk_limits "
                    "where user_id = :u and scope = 'account' order by version desc limit 1"
                ),
                {"u": user_id},
            )
        ).first()
        starting = int(acct.starting_paise)
        if row is None:
            return _Account(starting, Limits(budget_paise=Paise(starting)))
        return _Account(
            starting,
            Limits(
                budget_paise=Paise(int(row.budget_paise)),
                scope="account",
                version=row.version,
                per_trade_loss_bps=row.per_trade_loss_bps,
                daily_loss_bps=row.daily_loss_bps,
                total_loss_bps=row.total_loss_bps,
                account_daily_loss_bps=row.account_daily_loss_bps,
                max_leverage=row.max_leverage,
                max_open_positions=row.max_open_positions,
                max_trades_per_day=row.max_trades_per_day,
                cooldown_after_stop_min=row.cooldown_after_stop_min,
                max_stopouts_per_day=row.max_stopouts_per_day,
                expires_at=row.expires_at,
                signed_at=row.signed_at,
            ),
        )

    async def _lock_trader(self, conn: AsyncConnection, user_id: UUID) -> None:
        """One writer per trader at a time, across processes; held to commit or rollback.

        The api polls and the engine's watcher polls; both hold an in-memory venue
        for the same trader, and two venues advancing the same stop would each fill
        it. Taking it twice in one transaction is free, so a path that writes any of
        the trader's rows before it needs the session takes it first: row locks
        taken ahead of it are how two requests come to wait on each other.
        """
        await conn.execute(
            text("select pg_advisory_xact_lock(:k)"),
            {"k": zlib.crc32(f"fortitude.session:{user_id}".encode())},
        )

    async def _session(
        self, conn: AsyncConnection, user_id: UUID, specs: dict[UUID, InstrumentSpec]
    ) -> _Session:
        await self._lock_trader(conn, user_id)
        session = self.host.sessions.get(user_id)
        if session is not None and await self._is_stale(conn, user_id, session):
            # Another process moved this trader on (or a transaction of ours rolled
            # back after the venue had already acted). The database is the truth:
            # drop the in-memory copy and rebuild it, positions and stops included.
            log.warning("session.stale_rebuilt", user_id=str(user_id))
            del self.host.sessions[user_id]
            session = None
        if session is None:
            feed = DbFeed()
            venue = PaperVenue(
                user_id=user_id,
                feed=feed,
                clock=self.clock,
                specs=specs,
                cross_reserve_bps=self.cross_reserve_bps,
            )
            ledger = (
                await conn.execute(
                    text(
                        "select kind, amount_paise, at, client_order_id, venue_fill_id "
                        "from paper_ledger where user_id = :u order by id"
                    ),
                    {"u": user_id},
                )
            ).all()
            if ledger:
                venue.restore_ledger(
                    [
                        LedgerRow(
                            r.kind,
                            Paise(int(r.amount_paise)),
                            r.at,
                            r.client_order_id,
                            r.venue_fill_id,
                        )
                        for r in ledger
                    ]
                )
            journal = PostgresJournal(conn, user_id=user_id)
            engine = OrderEngine(
                user_id=user_id,
                venue=venue,
                clock=self.clock,
                sequencer=self.host.sequencer,
                specs=specs,
                audit=journal,
                journal=journal,
            )
            engine.ledger_cursor = len(ledger)
            # Open positions, stops and targets come back too (restart recovery).
            # The feed is refreshed first so the first poll after this compares
            # each stop with a real mark, not an empty feed.
            held_specs = await self._specs_with_exposure(conn, user_id, specs)
            await feed.refresh(
                conn, [(i, sp.symbol) for i, sp in held_specs.items()], now=self.now()
            )
            venue._specs = dict(held_specs)
            engine.specs = dict(held_specs)
            await recover_session(
                conn, user_id=user_id, venue=venue, engine=engine, specs=held_specs
            )
            session = _Session(venue, engine, feed, wallet_opened=bool(ledger))
            self.host.sessions[user_id] = session
        session.last_used = self.now()
        # Bind this request's transaction, and refresh what the venue can see.
        journal = PostgresJournal(conn, user_id=user_id)
        session.engine.audit = journal
        session.engine.journal = journal
        # An instrument that is no longer listed still has to be watched while the
        # trader holds it: delisting must never silence a stop (rule 11).
        held_specs = await self._specs_with_exposure(conn, user_id, specs)
        session.venue._specs = dict(held_specs)
        session.engine.specs = dict(held_specs)
        await session.feed.refresh(
            conn, [(i, s.symbol) for i, s in held_specs.items()], now=self.now()
        )
        return session

    async def _specs_with_exposure(
        self, conn: AsyncConnection, user_id: UUID, listed: dict[UUID, InstrumentSpec]
    ) -> dict[UUID, InstrumentSpec]:
        """The listed specs, plus any instrument this trader holds or has an order on."""
        held = {
            UUID(str(r.instrument_id))
            for r in (
                await conn.execute(
                    text(
                        "select instrument_id from positions where user_id = :u "
                        "and env = 'paper' and closed_at is null and size_contracts <> 0 "
                        "union select instrument_id from orders where user_id = :u "
                        "and env = 'paper' and state in ('approved', 'sent', 'partly_filled')"
                    ),
                    {"u": user_id},
                )
            ).all()
        }
        missing = held - set(listed)
        if not missing:
            return dict(listed)
        every = (await load_specs(conn, env=self.env)).specs
        return {**listed, **{i: every[i] for i in missing if i in every}}

    async def _is_stale(self, conn: AsyncConnection, user_id: UUID, session: _Session) -> bool:
        """Does the database show something this in-memory session has not seen?

        Compared on what the venue cannot invent: how many ledger rows the
        trader has, and which instruments hold an open position at what size.
        Called under the trader's advisory lock, so nothing can change between
        the comparison and the work that follows it.
        """
        stored = (
            await conn.execute(
                text("select count(*) from paper_ledger where user_id = :u"), {"u": user_id}
            )
        ).scalar()
        if int(stored or 0) != len(session.venue.ledger()):
            return True
        rows = (
            await conn.execute(
                text(
                    "select instrument_id, size_contracts from positions where user_id = :u "
                    "and env = 'paper' and closed_at is null and size_contracts <> 0"
                ),
                {"u": user_id},
            )
        ).all()
        theirs = {UUID(str(r.instrument_id)): int(r.size_contracts) for r in rows}
        ours = {p.instrument_id: p.size_contracts for p in await session.venue.positions()}
        return theirs != ours

    async def _advance(self, session: _Session) -> None:
        """Let the venue see fresh prices: stops, targets, funding, fills.

        Never gated on feed freshness or on the entry checks: an exit is never
        blocked (rule 11). If prices are missing the venue simply has nothing
        to trigger on.
        """
        # A resting entry fills when the live book crosses it, so it is watched
        # against the live book and not a snapshot up to 30 s old. So is every
        # open position (review R5): its stop and target fill on the book read
        # now, not on the stored one. The position read is shared across
        # traders for EXIT_BOOK_SHARE_SECONDS, so watching many positions is one
        # read per instrument per poll, not one per trader. If the read fails the
        # venue prices the exit on the mark less slippage once the stored book
        # is too old (paper.behaviour.EXIT_BOOK_MAX_AGE_SECONDS) - never refused.
        seen: set[UUID] = set()
        for entry in session.engine.open_entries():
            spec = session.engine.specs.get(entry.instrument_id)
            if spec is not None and entry.instrument_id not in seen:
                seen.add(entry.instrument_id)
                await self._read_live_book(session, spec)
        for position in await session.venue.positions():
            spec = session.engine.specs.get(position.instrument_id)
            if spec is not None and position.instrument_id not in seen:
                seen.add(position.instrument_id)
                await self._read_live_book(session, spec, share_for=EXIT_BOOK_SHARE_SECONDS)
        await session.venue.poll()
        await session.engine.sync()
        await session.engine.tick()
        await session.engine.ingest_fills()
        # Once more, so a stop or target that just filled is recorded as filled and
        # its bracket closed *now*. Nobody syncs a trader with no exposure again,
        # so without this the stop stayed `sent` in `orders` for good.
        await session.engine.sync()
        journal = session.engine.journal
        if isinstance(journal, PostgresJournal):
            # A market with nothing open on it is nobody's (ADR 0015).
            await release_idle_instruments(journal.conn, user_id=session.engine.user_id)

    @asynccontextmanager
    async def _bounded(self, user_id: UUID) -> AsyncIterator[None]:
        """Give one trader's turn in a watcher pass a limit, so it cannot hold up the rest.

        On a timeout the transaction rolls back and the in-memory session is let
        go: it may have moved past what was saved, or be locked by whatever is
        stuck. The next pass rebuilds it, stops included, from the database.
        """
        try:
            async with asyncio.timeout(self.trader_pass_seconds):
                yield
        except TimeoutError:
            self.host.sessions.pop(user_id, None)
            raise

    async def poll_sessions(self) -> int:
        """Advance every trader who holds exposure, so stops fire without a request.

        Who to watch comes from the database as well as from this process's
        sessions. Before, only a session already in memory was ever polled, so a
        freshly started process watched nobody until someone opened a screen -
        and a position that survived a restart had no stop firing for it. Now a
        trader with an open position or a live entry gets a session (rebuilt
        from the journal, see :mod:`fortitude_engine.trading.recovery`) on the
        first pass.

        One trader failing is logged and does not stop the others. Never gated on
        the feed: an exit is never blocked (rule 11), and with no fresh price the
        venue simply has nothing to trigger on.
        """
        async with self.db.writer() as conn:
            watched = set(await users_with_exposure(conn))
        for user_id, session in list(self.host.sessions.items()):
            if session.engine.open_entries() or await session.venue.positions():
                watched.add(user_id)

        advanced = 0
        began = time.monotonic()
        for user_id in sorted(watched, key=str):
            try:
                async with self._bounded(user_id), self.db.writer() as conn:
                    specs = await self._specs(conn)
                    live = await self._session(conn, user_id, specs)
                    async with live.lock:
                        await self._advance(live)
                advanced += 1
            except Exception as error:
                log.error(
                    "trading.poll_failed",
                    user_id=str(user_id),
                    error_type=type(error).__name__,
                    error=str(error),
                )
        if watched:
            # How long one pass over every exposed trader takes: a stop can fire
            # no sooner than this after its mark crosses (system review, finding 9).
            log.info(
                "trading.poll_pass",
                traders=len(watched),
                advanced=advanced,
                ms=int((time.monotonic() - began) * 1000),
            )
        self.evict_idle(watched)
        return advanced

    def evict_idle(self, watched: set[UUID]) -> int:
        """Let go of sessions with nothing open that nobody has used for a while.

        Every trader who ever opened a screen used to stay in memory for the life
        of the process, on a 952 MB box (system review, finding 8). A session
        with no position and no live entry holds nothing a stop needs: the next
        request rebuilds it from the ledger. One with exposure is never evicted,
        and neither is one in use (its lock is held).
        """
        now = self.now()
        dropped = 0
        for user_id, session in list(self.host.sessions.items()):
            if user_id in watched or session.lock.locked():
                continue
            if session.engine.open_entries():
                continue
            used = session.last_used
            if used is not None and (now - used).total_seconds() < SESSION_IDLE_SECONDS:
                continue
            del self.host.sessions[user_id]
            dropped += 1
        if dropped:
            log.info("trading.sessions_evicted", dropped=dropped, kept=len(self.host.sessions))
        return dropped

    async def reconcile_sessions(self) -> int:
        """O4's ten-second beat: pull the venue's state and fix what drifted.

        For every trader with exposure: advance the venue, let the reconciler
        compare it with the journal (missed fills, unknown orders, a position
        with no stop), then persist whatever that changed. The unprotected sweep
        is the part that matters: a position without a confirmed stop is given
        one or closed inside 30 seconds (R5).

        Exits are never gated here either (rule 11): nothing in this pass looks
        at feed freshness. One trader failing is logged and does not stop the
        others.
        """
        async with self.db.writer() as conn:
            watched = set(await users_with_exposure(conn))
        for user_id, session in list(self.host.sessions.items()):
            if session.engine.open_entries() or await session.venue.positions():
                watched.add(user_id)

        done = 0
        for user_id in sorted(watched, key=str):
            try:
                async with self._bounded(user_id), self.db.writer() as conn:
                    specs = await self._specs(conn)
                    live = await self._session(conn, user_id, specs)
                    async with live.lock:
                        await self._advance(live)
                        if live.reconciler is None:
                            live.reconciler = Reconciler(
                                user_id=user_id,
                                engine=live.engine,
                                venue=live.venue,
                                clock=self.clock,
                                audit=live.engine.audit,
                            )
                        live.reconciler.audit = live.engine.audit  # this request's connection
                        # It mints an order id when it places a protective stop or
                        # closes a position, and the counter is only valid once
                        # primed from the day's orders (as place_order does).
                        await self.host.sequencer.prime(conn, _id_day(self.now()))
                        run = await live.reconciler.run_once()
                        await live.engine.ingest_fills()
                        if run.drifts:
                            log.warning(
                                "reconcile.drift",
                                user_id=str(user_id),
                                kinds=sorted({d.kind for d in run.drifts}),
                                fixed=run.fixed,
                                stops_replaced=run.stops_replaced,
                                positions_closed=run.positions_closed,
                            )
                done += 1
            except Exception as error:
                log.error(
                    "reconcile.failed",
                    user_id=str(user_id),
                    error_type=type(error).__name__,
                    error=str(error),
                )
        return done

    async def _unknown_exposure(
        self, conn: AsyncConnection, user_id: UUID, session: _Session
    ) -> bool:
        """Open positions or live orders in the database that this session lacks."""
        known = {p.instrument_id for p in await session.venue.positions()}
        rows = (
            await conn.execute(
                text(
                    "select instrument_id from positions where user_id = :u "
                    "and closed_at is null and size_contracts <> 0"
                ),
                {"u": user_id},
            )
        ).all()
        if any(UUID(str(r.instrument_id)) not in known for r in rows):
            return True
        live = (
            await conn.execute(
                text(
                    "select count(*) from orders where user_id = :u and role = 'entry' "
                    "and state in ('approved', 'sent', 'partly_filled')"
                ),
                {"u": user_id},
            )
        ).scalar()
        return bool(live) and not session.engine.open_entries()

    # ------------------------------------------------------------------
    # the risk context, assembled from the database and the venue's wallet
    # ------------------------------------------------------------------
    async def _context(
        self,
        conn: AsyncConnection,
        user_id: UUID,
        spec: InstrumentSpec,
        session: _Session,
        account: _Account,
        *,
        run: RunOwner | None = None,
        whole_account: bool = False,
    ) -> RiskContext:
        """What the risk engine judges a trade against.

        For a run's trade it is asked twice (:meth:`_check_account`): once with
        ``run``, where the limits, the losses and the counts are that run's own,
        and once with ``whole_account``, where they are the account's and every
        loss counts, whoever made it.
        """
        now = self.now()
        day_start = datetime(now.year, now.month, now.day, tzinfo=now.tzinfo)
        feed = session.feed
        mark = feed.mark(spec.instrument_id)
        wallet = await session.venue.wallet()
        if not session.wallet_opened:
            # Nothing on the ledger yet: the account exists but has not traded.
            balance = Paise(account.starting_paise)
            equity, locked = balance, Paise(0)
        else:
            equity, locked = wallet.equity_paise, wallet.locked_margin_paise

        async def scalar(sql: str, **p: Any) -> Any:
            return (await conn.execute(text(sql), {"u": user_id, **p})).scalar()

        # ``:run`` null reads the whole account; set, only that run's own trades.
        run_id = None if run is None else run.run_id
        realised_today = int(
            await scalar(
                "select coalesce(sum(realised_paise), 0) from positions where user_id = :u "
                "and closed_at >= :d and case when cast(:run as uuid) is not null "
                "then owner_kind = 'strategy_run' and owner_id = :run "
                "else :everyone or owner_kind = 'manual' end",
                d=day_start,
                run=run_id,
                everyone=whole_account,
            )
            or 0
        )
        all_today = int(
            await scalar(
                "select coalesce(sum(realised_paise), 0) from positions where user_id = :u "
                "and closed_at >= :d",
                d=day_start,
            )
            or 0
        )
        # The account's total starts again at a practice reset. A reset closes every
        # trade, so what was opened before it belongs to the old balance. The day's
        # losses above do not restart, or a reset would be a way round them. A run's
        # total is what its trader signed, so it does not restart either.
        realised_total = int(
            await scalar(
                "select coalesce(sum(realised_paise), 0) from positions where user_id = :u "
                "and closed_at is not null and case when cast(:run as uuid) is not null "
                "then owner_kind = 'strategy_run' and owner_id = :run "
                "else opened_at > coalesce((select max(at) from paper_ledger "
                "where user_id = :u and kind = 'reset'), '-infinity') end",
                run=run_id,
            )
            or 0
        )
        unrealised = sum(
            int(p.unrealised_paise)
            for p in await session.venue.positions()
            if run_id is None or _owner_of(session, p.instrument_id) == run_id
        )
        open_positions = int(
            await scalar(
                "select count(*) from positions where user_id = :u "
                "and closed_at is null and size_contracts <> 0 and (cast(:run as uuid) is null "
                "or (owner_kind = 'strategy_run' and owner_id = :run))",
                run=run_id,
            )
            or 0
        )
        entries_today = int(
            await scalar(
                "select count(*) from orders where user_id = :u and role = 'entry' "
                "and created_at >= :d and state in ('sent','partly_filled','filled','protected') "
                "and (cast(:run as uuid) is null or trade_card_id in (select id from trade_cards "
                "where user_id = :u and owner_kind = 'strategy_run' and owner_id = :run))",
                d=day_start,
                run=run_id,
            )
            or 0
        )
        foreign = bool(
            await scalar(
                "select exists (select 1 from positions where user_id = :u and instrument_id = :i "
                "and closed_at is null and is_foreign)",
                i=spec.instrument_id,
            )
        )
        stopped = bool(
            await scalar(
                "select exists (select 1 from kill_switches where engaged and "
                "(scope = 'global' or (scope = 'user' and user_id = :u)))"
            )
        )
        # K2. The cooldown is this market's, and one that began just before the day
        # turned still runs; the stop-out count is the whole account's, today.
        guard_row = (
            await conn.execute(
                text(
                    "select max(last_stop_at) filter (where instrument_id = :i) as last_stop_at, "
                    "coalesce(sum(stopouts_today) filter (where trading_day = :d), 0) as stopouts "
                    "from guard_state where user_id = :u and trading_day >= :y"
                ),
                {
                    "u": user_id,
                    "i": spec.instrument_id,
                    "d": day_start.date(),
                    "y": day_start.date() - timedelta(days=1),
                },
            )
        ).one()
        owner = await load_instrument_owner(conn, user_id=user_id, instrument_id=spec.instrument_id)
        gate = gate_for(spec, at=now, holidays=await _holidays(conn), instrument_owner=owner)
        return RiskContext(
            now=now,
            spec=spec,
            limits=account.limits if run is None else _run_limits(run, account),
            gate=gate,
            mandate=None if run is None else run.mandate,
            guard=GuardState(guard_row.last_stop_at, int(guard_row.stopouts)),
            mark=mark[0] if mark else None,
            mark_age_seconds=_age(now, mark[1]) if mark else None,
            feed_state="live" if feed.feed_state(spec.symbol) == "live" else "unknown",
            fx_rate=feed.usd_inr(),
            funding_rate=feed.funding_rate(spec.instrument_id) or Decimal(0),
            equity_paise=equity,
            locked_margin_paise=locked,
            cross_reserve_bps=self.cross_reserve_bps,
            realised_loss_today_paise=loss(realised_today),
            unrealised_loss_paise=Paise(max(0, -unrealised)),
            total_loss_paise=loss(realised_total),
            account_loss_today_paise=loss(all_today),
            account_equity_paise=equity,
            open_positions=open_positions,
            entries_today=entries_today,
            position_is_foreign=foreign,
            stopped=stopped,
        )

    async def _check_account(
        self,
        conn: AsyncConnection,
        user_id: UUID,
        spec: InstrumentSpec,
        session: _Session,
        account: _Account,
        draft: IntentDraft,
        phase: Phase,
    ) -> RiskDecision:
        """The same eight checks on a run's trade, against the account's own limits.

        A run's trade has to pass both: its signed limits and the account's.
        Whichever is stricter is the one that stops it.
        """
        ctx = await self._context(conn, user_id, spec, session, account, whole_account=True)
        return check(draft, ctx, phase)

    # ------------------------------------------------------------------
    # live book: what a fill is priced against
    # ------------------------------------------------------------------
    async def aclose(self) -> None:
        """Release what the live-book source holds open (the api's shutdown)."""
        closer = getattr(self.live_books, "aclose", None)
        if closer is not None:
            await closer()

    async def _read_live_book(
        self, session: _Session, spec: InstrumentSpec, *, share_for: float | None = None
    ) -> bool:
        """Put the venue's live book for this instrument in front of the paper venue.

        CLAUDE.md: the paper venue "fills on the live order book". The stored
        snapshots are written every 30 s (D7) for the replay harness, so pricing
        a fill from one means a fill is refused as ``STALE_BOOK`` about two times
        in three. The read goes through the market-data seam
        (``VenueMarketData.order_book``), and the venue then reads it from the
        feed in memory as before.

        Fails closed (rule 11). A venue that cannot be reached leaves the stored
        snapshot where it was, so the venue's own 10 s rule still refuses a new
        entry on an old book; and a live book that is itself old (the venue's
        own timestamp) is refused by the same rule. Never raises: this must not
        turn a stop or a close into an error.
        """
        if self.live_books is None:
            return False
        if share_for is not None:
            shared = self._shared_books.get(spec.symbol)
            if shared is not None and (self.now() - shared[1]).total_seconds() <= share_for:
                session.feed.adopt_live_book(spec.instrument_id, shared[0])
                return True
        try:
            raw = await asyncio.wait_for(
                self.live_books.order_book(spec.symbol, levels=self.book_levels),
                timeout=LIVE_BOOK_TIMEOUT_SECONDS,
            )
        except (VenueError, TimeoutError) as error:
            log.warning(
                "live_book.unavailable", symbol=spec.symbol, error_type=type(error).__name__
            )
            return False
        snapshot = snapshot_from_venue(raw)
        if snapshot is None:
            log.warning("live_book.unusable", symbol=spec.symbol)
            return False
        self._shared_books[spec.symbol] = (snapshot, self.now())
        session.feed.adopt_live_book(spec.instrument_id, snapshot)
        return True

    # ------------------------------------------------------------------
    # POST /cards, GET /leverage/context
    # ------------------------------------------------------------------
    async def _open(
        self, conn: AsyncConnection, user_id: UUID, symbol: str
    ) -> tuple[InstrumentSpec, _Account, _Session]:
        specs = await self._specs(conn)
        spec = next((s for s in specs.values() if s.symbol.lower() == symbol.lower()), None)
        if spec is None:
            raise TradeRefusal(404, "UNKNOWN_INSTRUMENT", "We could not find that market.")
        account = await self._account(conn, user_id)
        session = await self._session(conn, user_id, specs)
        return spec, account, session

    async def _price(
        self,
        conn: AsyncConnection,
        user_id: UUID,
        spec: InstrumentSpec,
        session: _Session,
        account: _Account,
        *,
        side: Literal["long", "short"],
        stop: Decimal | None,
        target: Decimal | None,
        risk_paise: int | None,
        entry: Decimal | None,
        position_paise: int | None = None,
        target_multiple: Decimal | None = None,
        run: RunOwner | None = None,
        stop_pct: Decimal | None = None,
        target_pct: Decimal | None = None,
    ) -> _Priced:
        """The prices a card is built from. The caller holds ``session.lock``."""
        await self._read_live_book(session, spec)
        ctx = await self._context(conn, user_id, spec, session, account, run=run)
        if ctx.mark is None or ctx.fx_rate is None:
            raise TradeRefusal(
                503, "PRICES_PAUSED", "Prices are paused, so a trade cannot be built right now."
            )
        book = session.feed.order_book(spec.instrument_id)
        touch = (book.best_ask if side == "long" else book.best_bid) if book else None
        if entry is None:
            # No price chosen: the touch, as a market order would take it.
            entry_px = round_to_tick(touch or ctx.mark, tick=spec.tick_size, side=side)
            order_type: Literal["market", "limit"] = "market"
            marketable = True
        else:
            # The trader set the price. It stands; it is never swapped for the
            # touch. D2: only a price that would take liquidity now is marketable.
            entry_px = round_to_tick(entry, tick=spec.tick_size, side=side)
            order_type = "limit"
            marketable = _crosses(book, side, entry_px)
        asked = Paise(risk_paise if risk_paise is not None else _per_trade_paise(account.limits))
        if stop_pct is not None:
            # A strategy's stop and target are a distance from the price it gets.
            sign = 1 if side == "long" else -1
            stop = entry_px * (1 - stop_pct / 100 * sign)
            target = None if target_pct is None else entry_px * (1 + target_pct / 100 * sign)
        if position_paise is not None:
            # Option A: the stop goes where his rupees at risk are lost on the
            # position he chose (capital x leverage), the target a multiple of
            # that distance away. The contracts are still sized below.
            placed = stop_for_position(
                entry=entry_px,
                side=side,
                risk_paise=int(asked),
                position_paise=position_paise,
                tick=spec.tick_size,
            )
            if placed is None:
                raise TradeRefusal(
                    422,
                    "NO_STOP_FOR_POSITION",
                    "There is no stop price for that much at risk on this position. "
                    "Put in more capital or more leverage.",
                )
            stop = placed
            if target_multiple is not None:
                target = target_from_multiple(
                    entry=entry_px,
                    stop=placed,
                    side=side,
                    multiple=target_multiple,
                    tick=spec.tick_size,
                )
        if stop is None:
            raise TradeRefusal(422, "NEEDS_STOP", "Every trade needs a stop.")
        snapped_stop = round_to_tick(stop, tick=spec.tick_size, side=side)
        target_px = (
            round_to_tick(target, tick=spec.tick_size, side=side)
            if target is not None
            # A strategy without a target has none; a trader's card gets the default.
            else None
            if stop_pct is not None
            else _safe_default_target(entry_px, snapped_stop, side, spec.tick_size)
        )
        return _Priced(ctx, entry_px, snapped_stop, target_px, asked, order_type, marketable)

    async def build_card(
        self,
        user_id: UUID,
        *,
        symbol: str,
        side: Literal["long", "short"],
        stop: Decimal | None,
        risk_paise: int | None,
        leverage: int | None,
        target: Decimal | None = None,
        hold_days: Decimal = Decimal(1),
        margin_mode: MarginMode = DEFAULT_MARGIN_MODE,
        entry: Decimal | None = None,
        position_paise: int | None = None,
        target_multiple: Decimal | None = None,
    ) -> CardResult:
        if risk_paise is None and leverage is None:
            raise TradeRefusal(
                422, "NEEDS_RISK_OR_LEVERAGE", "Say how much you would risk, or pick a leverage."
            )
        async with self.db.writer() as conn:
            spec, account, session = await self._open(conn, user_id, symbol)
            # One card at a time per trader in this process. The database lock
            # taken by ``_session`` already orders requests; this keeps the
            # session's in-memory prices from being swapped under a build.
            async with session.lock:
                card, _ = await self._build(
                    conn,
                    user_id,
                    spec,
                    session,
                    account,
                    side=side,
                    stop=stop,
                    risk_paise=risk_paise,
                    leverage=leverage,
                    target=target,
                    hold_days=hold_days,
                    margin_mode=margin_mode,
                    entry=entry,
                    position_paise=position_paise,
                    target_multiple=target_multiple,
                )
                return card

    async def _build(
        self,
        conn: AsyncConnection,
        user_id: UUID,
        spec: InstrumentSpec,
        session: _Session,
        account: _Account,
        *,
        side: Literal["long", "short"],
        stop: Decimal | None,
        risk_paise: int | None,
        leverage: int | None,
        target: Decimal | None = None,
        hold_days: Decimal = Decimal(1),
        margin_mode: MarginMode = DEFAULT_MARGIN_MODE,
        entry: Decimal | None = None,
        position_paise: int | None = None,
        target_multiple: Decimal | None = None,
        run: RunOwner | None = None,
        signal_id: UUID | None = None,
        stop_pct: Decimal | None = None,
        target_pct: Decimal | None = None,
    ) -> tuple[CardResult, RiskDecision]:
        """Build, check and store one card. The caller holds ``session.lock``.

        The one card builder, for a trader's own card and for a run's (``run``).
        """
        now = self.now()
        priced = await self._price(
            conn,
            user_id,
            spec,
            session,
            account,
            side=side,
            stop=stop,
            target=target,
            risk_paise=risk_paise,
            entry=entry,
            position_paise=position_paise,
            target_multiple=target_multiple,
            run=run,
            stop_pct=stop_pct,
            target_pct=target_pct,
        )
        ctx, asked = priced.ctx, priced.asked
        card_id = uuid4()
        signal = f"card:{card_id}"
        common = dict(
            user_id=user_id,
            side=side,
            entry=priced.entry,
            stop=priced.stop,
            target=priced.target,
            asked_loss_paise=asked,
            ctx=ctx,
            signal_key=signal,
            hold_days=hold_days,
            margin_mode=margin_mode,
            set_price=priced.order_type == "limit",
            marketable=priced.marketable,
            owner_kind="manual" if run is None else "strategy_run",
            owner_id=None if run is None else run.run_id,
        )
        try:
            chosen_by_code = leverage is None
            lev = (
                choose_leverage(**common)  # type: ignore[arg-type]
                if leverage is None
                else Decimal(leverage)
            )
            built = build_card(leverage=lev, trade_card_id=card_id, **common)  # type: ignore[arg-type]
        except CardRefusal as refusal:
            raise TradeRefusal(422, refusal.code, refusal.message) from refusal

        journal = PostgresJournal(conn, user_id=user_id)
        account_verdict: RiskDecision | None = None
        if run is not None and built.figures.contracts >= 1:
            account_verdict = await self._check_account(
                conn, user_id, spec, session, account, built.draft, "card_build"
            )
            if built.allowed and not account_verdict.passed:
                built = replace(built, decision=account_verdict)

        expires = now + CARD_LIFETIME
        persisted: UUID | None = None
        if built.figures.contracts >= 1:
            status = "awaiting_approval" if built.allowed else "rejected"
            await conn.execute(
                text(
                    "insert into trade_cards (id, user_id, source_kind, source_ref_id, "
                    "owner_kind, owner_id, env, "
                    "instrument_id, side, body, max_loss_paise, target_gain_paise, "
                    "funding_per_day_paise, status, expires_at) values (:id, :u, :source, :ref, "
                    ":owner, :owner_id, 'paper', :i, :side, cast(:body as jsonb), :ml, :tg, :fd, "
                    ":status, :exp)"
                ),
                {
                    "id": card_id,
                    "u": user_id,
                    "source": "manual" if run is None else run.source_kind,
                    "ref": signal_id,
                    "owner": built.draft.owner_kind,
                    "owner_id": built.draft.owner_id,
                    "i": spec.instrument_id,
                    "side": side,
                    "body": json.dumps(_body(built.draft, built.figures, ctx, now)),
                    "ml": int(built.figures.max_loss_paise) or 1,
                    "tg": int(built.figures.target_gain_paise),
                    "fd": int(built.figures.funding_per_day_paise),
                    "status": status,
                    "exp": expires,
                },
            )
            await write_audit(
                conn,
                user_id=user_id,
                actor=Actor(kind="system", id="engine"),
                action="card.created",
                subject=Subject(kind="trade_card", id=str(card_id)),
                inputs={
                    "symbol": spec.symbol,
                    "side": side,
                    "asked_loss_paise": int(asked),
                    "order_type": priced.order_type,
                },
                payload={"contracts": built.figures.contracts, "allowed": built.allowed},
            )
            await journal.record_risk_checks(trade_card_id=card_id, decision=built.decision)
            if account_verdict is not None and account_verdict is not built.decision:
                await journal.record_risk_checks(trade_card_id=card_id, decision=account_verdict)
            persisted = card_id
        else:
            # Nothing to hang a trade_cards row on (a card needs a positive
            # loss), but a block is still logged (rule 5).
            await write_audit(
                conn,
                user_id=user_id,
                actor=Actor(kind="system", id="engine"),
                action="risk.checked",
                subject=Subject(kind="trade_card_attempt", id=str(card_id)),
                inputs={
                    "phase": "card_build",
                    "passed": False,
                    "codes": list(built.decision.codes),
                },
                payload={"results": built.decision.as_json()},
            )

        gate = ctx.gate
        gap = (
            gate.next_close_utc
            if (
                gate.next_close_utc is not None
                and gate.next_close_utc <= now + timedelta(seconds=int(hold_days * 86400))
            )
            else None
        )
        assert ctx.mark is not None  # _price refuses before this when it is absent
        result = CardResult(
            card_id=persisted,
            symbol=spec.symbol,
            display_name=spec.display_name,
            side=side,
            figures=built.figures,
            allowed=built.allowed,
            approvable=built.decision.approvable,
            block_message=built.decision.message,
            block_codes=built.decision.codes,
            checks=built.decision.results,
            nearest_size=built.nearest_size,
            asked_loss_paise=int(asked),
            leverage_chosen_by_code=chosen_by_code,
            expires_at=expires,
            mark=bounded(ctx.mark),
            mark_age_seconds=ctx.mark_age_seconds,
            gap_close_at=gap,
            market_open=gate.market_open,
            next_open_utc=gate.next_open_utc,
            order_type=priced.order_type,
            rests=priced.order_type == "limit" and not priced.marketable,
        )
        return result, built.decision

    async def sized_card(
        self,
        user_id: UUID,
        *,
        symbol: str,
        side: Literal["long", "short"],
        capital_paise: int,
        leverage: int,
        target_multiple: Decimal,
        hold_days: Decimal = Decimal(1),
        margin_mode: MarginMode = DEFAULT_MARGIN_MODE,
        entry: Decimal | None = None,
        odds_days: int = 90,
    ) -> SizedCard:
        """Option A: a card whose stop is placed by the position he chose.

        The rupees at the stop are his per-trade limit; capital x leverage is
        the position; the stop and target follow (``sizing.py``). The card is
        built, sized and checked exactly as any other, so the leverage on it is
        the one he set and never above 5x. Then the past-days counts: how often
        a stop that far away was reached, and how often the target was.
        """
        if not 1 <= leverage <= 5:
            raise TradeRefusal(422, "LEVERAGE_OUT_OF_RANGE", "Leverage is 1x to 5x.")
        if capital_paise <= 0:
            raise TradeRefusal(422, "NEEDS_CAPITAL", "Put some capital in.")
        card = await self.build_card(
            user_id,
            symbol=symbol,
            side=side,
            stop=None,
            risk_paise=None,
            leverage=leverage,
            hold_days=hold_days,
            margin_mode=margin_mode,
            entry=entry,
            position_paise=capital_paise * leverage,
            target_multiple=target_multiple,
        )
        f = card.figures
        stop_pct = distance_pct(f.entry, f.stop)
        target_pct = None if f.target is None else distance_pct(f.entry, f.target)
        stop_odds = await self.stop_odds(user_id, symbol, stop_pct, odds_days)
        # The target is reached by a move the other way: for a buy, a day whose
        # high rose that far above its open - the count a sell's stop uses.
        target_odds = (
            None
            if target_pct is None
            else await self.stop_odds(user_id, symbol, target_pct, odds_days)
        )
        return SizedCard(
            card=card,
            capital_paise=capital_paise,
            leverage=leverage,
            position_paise=capital_paise * leverage,
            target_multiple=target_multiple,
            stop_pct=stop_pct,
            target_pct=target_pct,
            stop_odds=stop_odds,
            target_odds=target_odds,
        )

    async def leverage_context(
        self,
        user_id: UUID,
        *,
        symbol: str,
        side: Literal["long", "short"],
        stop: Decimal,
        risk_paise: int,
        margin_mode: MarginMode = DEFAULT_MARGIN_MODE,
        entry: Decimal | None = None,
        hold_days: Decimal = Decimal(1),
    ) -> LeverageContext:
        """Which leverage levels the risk engine would allow, with nothing saved.

        The same sizing and the same ``card_build`` checks as :meth:`build_card`,
        run once per level, but no ``trade_cards`` row, no audit row and no
        order: a question, not a card. Checks 3 (the forced close stays clear of
        the stop) and 4 (margin leaves spare) are what separate one level from
        the next; every other check judges the trade and is the same at all
        five, so a market that is shut would otherwise grey out the whole ladder
        for a reason that has nothing to do with leverage.
        """
        async with self.db.writer() as conn:
            spec, account, session = await self._open(conn, user_id, symbol)
            async with session.lock:
                priced = await self._price(
                    conn,
                    user_id,
                    spec,
                    session,
                    account,
                    side=side,
                    stop=stop,
                    target=None,
                    risk_paise=risk_paise,
                    entry=entry,
                )
                cap = min(MAX_LEVERAGE, priced.ctx.limits.max_leverage, spec.max_leverage_venue)
                levels: list[LeverageLevelView] = []
                contracts = 0
                default_taken = False
                trade_block: str | None = None
                for level in range(1, 6):
                    try:
                        built = build_card(
                            user_id=user_id,
                            side=side,
                            entry=priced.entry,
                            stop=priced.stop,
                            target=priced.target,
                            asked_loss_paise=priced.asked,
                            leverage=Decimal(level),
                            ctx=priced.ctx,
                            signal_key=f"ladder:{user_id}",
                            hold_days=hold_days,
                            margin_mode=margin_mode,
                            set_price=priced.order_type == "limit",
                            marketable=priced.marketable,
                        )
                    except CardRefusal as refusal:
                        raise TradeRefusal(422, refusal.code, refusal.message) from refusal
                    contracts = built.figures.contracts
                    if trade_block is None:
                        # Check 2 judges the trade, not the leverage: an
                        # oversized risk fails every level on margin or the
                        # buffer only as a consequence, so say the cause.
                        trade_block = next(
                            (
                                r.message
                                for r in built.decision.results
                                if r.check == 2 and not r.passed and r.message
                            ),
                            None,
                        )
                    by_id = {r.check: r for r in built.decision.results}
                    forced, spare = by_id.get(3), by_id.get(4)
                    failed = next(
                        (r for r in (forced, spare) if r is not None and not r.passed), None
                    )
                    over_cap = Decimal(level) > cap
                    ok = failed is None and not over_cap
                    reason: str | None = None
                    if not ok:
                        reason = (
                            failed.message if failed is not None else LEVERAGE_ABOVE_CAP_SENTENCE
                        )
                    figures = built.figures
                    levels.append(
                        LeverageLevelView(
                            level=level,
                            margin_paise=int(figures.margin_paise),
                            forced_close_pct=(
                                figures.forced_close_pct_cross
                                if margin_mode == "cross"
                                else figures.forced_close_pct_isolated
                            ),
                            allowed=ok,
                            reason=reason,
                            is_default=ok and not default_taken,
                        )
                    )
                    default_taken = default_taken or ok
                return LeverageContext(
                    symbol=spec.symbol,
                    side=side,
                    margin_mode=margin_mode,
                    contracts=contracts,
                    levels=tuple(levels),
                    blocked=trade_block,
                )

    # ------------------------------------------------------------------
    # POST /orders
    # ------------------------------------------------------------------
    async def place_order(self, user_id: UUID, card_id: UUID) -> PlaceResult:
        now = self.now()
        async with self.db.writer() as conn:
            await self._lock_trader(conn, user_id)
            row = (
                await conn.execute(
                    text(
                        "select id, instrument_id, side, status, expires_at, body, owner_kind, "
                        "owner_id from trade_cards "
                        "where id = :c and user_id = :u for update"
                    ),
                    {"c": card_id, "u": user_id},
                )
            ).first()
            if row is None:
                raise TradeRefusal(404, "UNKNOWN_CARD", "We could not find that trade card.")
            if row.status == "sent":
                raise TradeRefusal(409, "CARD_USED", "This card was already used. Build a new one.")
            if row.status != "awaiting_approval":
                raise TradeRefusal(
                    409, "CARD_NOT_APPROVABLE", "This card cannot be placed. Build a new one."
                )
            if now >= row.expires_at:
                await conn.execute(
                    text("update trade_cards set status = 'expired' where id = :c"), {"c": card_id}
                )
                raise TradeRefusal(409, "CARD_EXPIRED", "This card expired. Build a new one.")

            specs = await self._specs(conn)
            spec = specs.get(UUID(str(row.instrument_id)))
            if spec is None:
                raise TradeRefusal(
                    409, "NOT_LISTED", "That market is not available for trading right now."
                )
            draft, price_at_build = _draft_from_body(row.body, user_id, spec, row.side, card_id)
            run_id = UUID(str(row.owner_id)) if row.owner_kind == "strategy_run" else None
            draft = replace(draft, owner_kind=row.owner_kind, owner_id=run_id)

            await self.host.sequencer.prime(conn, _id_day(now))
            account = await self._account(conn, user_id)
            session = await self._session(conn, user_id, specs)
            async with session.lock:
                # A run's card: his slide is the approval, and the run and its
                # signal must still stand (ADR 0015).
                run, signal_id = None, None
                if run_id is not None:
                    run, signal_id = await self._run_for_card(conn, user_id, run_id, card_id)
                placed = await self._place(
                    conn,
                    user_id,
                    spec,
                    session,
                    account,
                    card_id,
                    draft,
                    price_at_build,
                    row.expires_at,
                    run=run,
                )
                if placed.placed and signal_id is not None:
                    await settle_signal(conn, signal_id, "placed", now=now, card_id=card_id)
                # The mode the card was built in, whatever the outcome: a
                # refusal still says what was refused.
                return replace(placed, margin_mode=draft.margin_mode)

    async def _place(
        self,
        conn: AsyncConnection,
        user_id: UUID,
        spec: InstrumentSpec,
        session: _Session,
        account: _Account,
        card_id: UUID,
        draft: IntentDraft,
        price_at_build: Decimal,
        expires_at: datetime,
        *,
        run: RunOwner | None = None,
        approval: Literal["tap", "mandate"] = "tap",
    ) -> PlaceResult:
        placed = await self._place_checked(
            conn,
            user_id,
            spec,
            session,
            account,
            card_id,
            draft,
            price_at_build,
            expires_at,
            run=run,
            approval=approval,
        )
        if not placed.placed:
            # A refused entry leaves nothing open, so its claim goes back too.
            await release_idle_instruments(conn, user_id=user_id)
        return placed

    async def _place_checked(
        self,
        conn: AsyncConnection,
        user_id: UUID,
        spec: InstrumentSpec,
        session: _Session,
        account: _Account,
        card_id: UUID,
        draft: IntentDraft,
        price_at_build: Decimal,
        expires_at: datetime,
        *,
        run: RunOwner | None,
        approval: Literal["tap", "mandate"],
    ) -> PlaceResult:
        engine = session.engine
        await self._advance(session)

        async def refuse(code: str, message: str, status: str = "rejected") -> PlaceResult:
            await conn.execute(
                text("update trade_cards set status = :s where id = :c"),
                {"s": status, "c": card_id},
            )
            return PlaceResult(card_id, False, code, message, None, None, None, False, 0, None)

        if await self._unknown_exposure(conn, user_id, session):
            raise TradeRefusal(
                503,
                "CATCHING_UP",
                "We are catching up with your open trades, so new trades are on hold for a moment.",
            )
        if any(
            p.instrument_id == spec.instrument_id for p in await session.venue.positions()
        ) or any(
            o.instrument_id == spec.instrument_id
            for o in engine.orders.values()
            if o.role == "entry" and o.state in ("approved", "sent", "partly_filled")
        ):
            return await refuse(
                "ALREADY_OPEN", f"You already have a {spec.display_name} trade open.", "cancelled"
            )

        if not session.wallet_opened:
            session.venue.open_account(Paise(account.starting_paise))
            session.wallet_opened = True
            await engine.ingest_fills()  # flushes the deposit row to paper_ledger
        engine.boot_reconciled = True  # nothing to reconcile: unknown exposure was refused above

        # The fill is priced on the live book, read now (see _read_live_book).
        await self._read_live_book(session, spec)
        ctx = await self._context(conn, user_id, spec, session, account, run=run)
        if draft.set_price:
            # Whether a limit rests or takes liquidity is a fact about the book
            # at send time, not at build time (up to ten minutes ago): the band
            # in check 5 must see what is true now.
            crossing = _crosses(
                session.feed.order_book(spec.instrument_id), draft.side, draft.entry
            )
            draft = replace(draft, marketable=crossing)

        # Spec 04: price moved over half the stop distance since the card: expire it.
        if (
            ctx.mark is not None
            and draft.stop is not None
            and abs(ctx.mark - price_at_build) > REPRICE_FRACTION * abs(draft.entry - draft.stop)
        ):
            return await refuse("PRICE_MOVED", "Price moved. Build a new card.", "repriced")

        if run is not None:
            verdict = await self._check_account(
                conn, user_id, spec, session, account, draft, "pre_send"
            )
            await PostgresJournal(conn, user_id=user_id).record_risk_checks(
                trade_card_id=card_id, decision=verdict
            )
            if not verdict.passed and not (approval == "tap" and verdict.approvable):
                return await _blocked(conn, card_id, verdict, _first_code(verdict))
            if approval == "mandate":
                # What he signed covers a clean pass and nothing else (D2, D14).
                own = check(draft, ctx, "pre_send")
                if not own.passed:
                    return await _blocked(conn, card_id, own, _first_code(own))

        card = Card(
            id=card_id,
            draft=draft,
            expires_at=expires_at,
            approval_mode="confirm_each" if approval == "tap" else "automatic",
            price_at_build=price_at_build,
        )
        submitted = await engine.submit_card(card, ctx)  # risk engine: card_build, on fresh figures
        if not submitted.accepted:
            return await _blocked(conn, card_id, submitted.decision, submitted.rejected_reason)
        # "tap": the explicit POST is the trader's slide. "mandate": what he signed.
        await engine.approve(
            card_id,
            kind=approval,
            ref=run.mandate_id if run is not None and approval == "mandate" else None,
        )

        held = await claim_instrument(
            conn,
            user_id=user_id,
            instrument_id=spec.instrument_id,
            owner_kind=draft.owner_kind,
            owner_id=draft.owner_id,
        )
        if held != (draft.owner_kind, draft.owner_id):
            return await refuse(
                "WRONG_OWNER", "Something else is already trading this market.", "rejected"
            )

        sent = await engine.send(card_id, ctx)  # risk engine: pre_send, then the paper venue
        if not sent.accepted:
            reason = sent.rejected_reason or ""
            msg = sent.decision.message if reason in sent.decision.codes else None
            await conn.execute(
                text("update trade_cards set status = 'rejected' where id = :c"), {"c": card_id}
            )
            return PlaceResult(
                card_id,
                False,
                reason or "BLOCKED",
                msg or REJECT_SENTENCES.get(reason, _GENERIC_REJECT),
                None,
                None,
                None,
                False,
                0,
                None,
                sent.decision.results,
            )

        await engine.ingest_fills()
        await conn.execute(
            text(
                "update trade_cards set status = 'sent', approved_at = :t, approval_kind = :k, "
                "approval_ref = :ref where id = :c"
            ),
            {
                "t": self.now(),
                "c": card_id,
                "k": approval,
                "ref": run.mandate_id if run is not None and approval == "mandate" else None,
            },
        )
        assert sent.order_ids is not None
        entry = engine.orders[sent.order_ids.entry]
        bracket = engine.brackets.get(entry.bracket_id) if entry.bracket_id else None
        result = engine.results.get(spec.instrument_id)
        return PlaceResult(
            card_id,
            True,
            None,
            None,
            sent.order_ids.entry,
            sent.order_ids.stop,
            sent.order_ids.target,
            bool(bracket and bracket.status == "stop_confirmed"),
            entry.filled_contracts,
            bounded(result.avg_entry) if result and result.avg_entry else None,
            sent.decision.results,
        )

    # ------------------------------------------------------------------
    # a switched-on run's trades (ADR 0015)
    # ------------------------------------------------------------------
    @asynccontextmanager
    async def trader(self, conn: AsyncConnection, user_id: UUID) -> AsyncIterator[RunDesk]:
        """One trader's session, locked and ready to mint, for the strategy runner."""
        await self._lock_trader(conn, user_id)
        await self.host.sequencer.prime(conn, _id_day(self.now()))
        account = await self._account(conn, user_id)
        specs = await self._specs(conn)
        session = await self._session(conn, user_id, specs)
        async with session.lock:
            yield RunDesk(self, conn, user_id, account, session, specs)

    async def spec_of(self, conn: AsyncConnection, instrument_id: UUID) -> InstrumentSpec | None:
        return (await load_specs(conn, env=self.env)).specs.get(instrument_id)

    async def _run_for_card(
        self, conn: AsyncConnection, user_id: UUID, run_id: UUID, card_id: UUID
    ) -> tuple[RunOwner, UUID]:
        """The run behind a card he is approving, and the signal that asked for it."""
        now = self.now()
        run = await load_run(conn, user_id=user_id, run_id=run_id, now=now)
        if run is None or not run.may_enter(now):
            raise TradeRefusal(409, "RUN_NOT_RUNNING", _RUN_NOT_RUNNING)
        signal = (
            await conn.execute(
                text(
                    "select id from strategy_signals where trade_card_id = :c and run_id = :r "
                    "and status = 'waiting' for update"
                ),
                {"c": card_id, "r": run_id},
            )
        ).first()
        if signal is None:
            raise TradeRefusal(409, "SIGNAL_GONE", _SIGNAL_GONE)
        # His slide authorises this one, not the mandate, so it is not judged by it.
        return replace(run, mandate=None), UUID(str(signal.id))

    async def review_signal(self, user_id: UUID, signal_id: UUID) -> CardResult:
        """Open a trade a strategy or rule is asking about: a card at the live price now.

        Opening it again builds a fresh card and withdraws the last one, so the
        signal can only ever be approved once. The slide is :meth:`place_order`.
        """
        now = self.now()
        async with self.db.writer() as conn, self.trader(conn, user_id) as desk:
            signal = (
                await conn.execute(
                    text(
                        "select * from strategy_signals where id = :id and user_id = :u "
                        "and kind = 'entry' for update"
                    ),
                    {"id": signal_id, "u": user_id},
                )
            ).first()
            if signal is None:
                raise TradeRefusal(404, "UNKNOWN_SIGNAL", "We could not find that trade.")
            if signal.status != "waiting" or now >= signal.wait_until:
                raise TradeRefusal(409, "SIGNAL_GONE", _SIGNAL_GONE)
            run = await load_run(conn, user_id=user_id, run_id=UUID(str(signal.run_id)), now=now)
            if run is None or not run.may_enter(now):
                raise TradeRefusal(409, "RUN_NOT_RUNNING", _RUN_NOT_RUNNING)
            if signal.trade_card_id is not None:
                # Skip locked: a slide on that card is in flight. It will find the
                # signal has moved to the new card and refuse, rather than deadlock.
                await conn.execute(
                    text(
                        "update trade_cards set status = 'cancelled' where id in ("
                        "select id from trade_cards where id = :c "
                        "and status = 'awaiting_approval' for update skip locked)"
                    ),
                    {"c": signal.trade_card_id},
                )
            built = await desk.build_for_run(signal, replace(run, mandate=None))
            await settle_signal(conn, signal_id, "waiting", now=now, card_id=built.card_id)
            return built.card

    # ------------------------------------------------------------------
    # GET /account, and the practice account's reset
    # ------------------------------------------------------------------
    async def account(self, user_id: UUID) -> AccountView:
        """Balance, equity and locked margin, from the venue's own wallet.

        Equity is the cash ledger (deposits, realised results, fees, GST and
        funding) plus what open positions are worth now, so closed trades count.
        A trader who has not traded has nothing on the ledger yet: balance and
        equity are the starting money and nothing is locked.

        A read, so it advances nothing and calls no venue (system review, 27
        Nov, finding 4). The balance pill polls it every 30 s; it used to take
        the trader's lock and could read the live book with a 3 s timeout while
        holding a database connection. The stop watcher advances every exposed
        trader every 2 s, so the session it reads is at most one beat old. A
        trader with nothing open is answered from the ledger alone.
        """
        async with self.db.writer() as conn:
            account = await self._account(conn, user_id)
            start = account.starting_paise
            row = (
                await conn.execute(
                    text(
                        "select count(*) as n, coalesce(sum(amount_paise), 0) as total "
                        "from paper_ledger where user_id = :u"
                    ),
                    {"u": user_id},
                )
            ).one()
            if not int(row.n):
                return AccountView(start, start, 0, start, 0, start, 0)
            session = self.host.sessions.get(user_id)
            if session is not None and len(session.venue.ledger()) != int(row.n):
                session = None  # moved on elsewhere: not to be read as it stands
            if session is None:
                if not await self._has_exposure(conn, user_id):
                    balance = int(row.total)
                    return AccountView(start, balance, 0, balance, 0, balance, 0)
                # Exposure and no session in memory (just after a restart, before
                # the watcher's first pass): build it - from the database, no
                # venue call - and read it.
                specs = await self._specs(conn)
                session = await self._session(conn, user_id, specs)
            wallet = await session.venue.wallet()
            return AccountView(
                starting_paise=start,
                balance_paise=int(wallet.balance_paise),
                unrealised_paise=int(wallet.equity_paise) - int(wallet.balance_paise),
                equity_paise=int(wallet.equity_paise),
                locked_margin_paise=int(wallet.locked_margin_paise),
                free_paise=int(wallet.free_paise),
                open_positions=len(await session.venue.positions()),
            )

    async def _has_exposure(self, conn: AsyncConnection, user_id: UUID) -> bool:
        """An open paper position or a live entry in the database for this trader."""
        return bool(
            (
                await conn.execute(
                    text(
                        "select exists (select 1 from positions where user_id = :u "
                        "and env = 'paper' and closed_at is null and size_contracts <> 0) "
                        "or exists (select 1 from orders where user_id = :u and env = 'paper' "
                        "and role = 'entry' and state in ('approved', 'sent', 'partly_filled'))"
                    ),
                    {"u": user_id},
                )
            ).scalar()
        )

    async def _reset_blocker(
        self, conn: AsyncConnection, user_id: UUID, ages: list[int | None]
    ) -> ResetBlocked | None:
        """What stops a reset right now: the kill switch, or a price too old to close at."""
        stopped = bool(
            (
                await conn.execute(
                    text(
                        "select exists (select 1 from kill_switches where engaged and "
                        "(scope = 'global' or (scope = 'user' and user_id = :u)))"
                    ),
                    {"u": user_id},
                )
            ).scalar()
        )
        if stopped:
            return ResetBlocked("kill_switch")
        known = [a for a in ages if a is not None]
        if len(known) < len(ages) or any(a >= PRICE_BLOCK_SECONDS for a in known):
            return ResetBlocked("stale_price", max(known) if known else None)
        return None

    async def preview_reset(self, user_id: UUID) -> ResetPreviewView:
        """What a reset would close, and for how much, without closing anything."""
        positions = await self.positions(user_id)
        async with self.db.reader(user_id) as conn:
            blocker = await self._reset_blocker(
                conn, user_id, [p.mark_age_seconds for p in positions]
            )
        return ResetPreviewView(
            positions=tuple((p.display_name, p.unrealised_paise or 0) for p in positions),
            blocked=blocker.reason if blocker else None,
            price_age_seconds=blocker.price_age_seconds if blocker else None,
        )

    async def reset_account(self, user_id: UUID, starting_paise: int) -> ResetOutcome:
        """Close every position, cancel every order, and re-base the cash ledger.

        Each position is closed by an engine order (see
        :meth:`OrderEngine.close_position`) so its fills, fees and result are
        journalled like any other close, and its stop and target go with it. The
        ledger is append-only: the re-base is one ``reset`` row for the
        difference, never an edit. Raises :class:`ResetBlocked` rather than
        closing at a price that is too old to mean anything.
        """
        async with self.db.writer() as conn:
            specs = await self._specs(conn)
            await self.host.sequencer.prime(conn, _id_day(self.now()))
            session = await self._session(conn, user_id, specs)
            async with session.lock:
                await self._advance(session)
                held = await session.venue.positions()
                now = self.now()
                ages = []
                for p in held:
                    mark = session.feed.mark(p.instrument_id)
                    ages.append(_age(now, mark[1]) if mark else None)
                blocker = await self._reset_blocker(conn, user_id, ages)
                if blocker is not None:
                    raise blocker
                if not session.wallet_opened:
                    return ResetOutcome(0, 0)  # never traded: nothing on the ledger
                before = int(session.venue.ledger_sum())
                closed = 0
                for p in held:
                    spec = session.engine.specs.get(p.instrument_id)
                    if spec is not None:
                        await self._read_live_book(session, spec)
                    if await session.engine.close_position(p.instrument_id):
                        closed += 1
                await session.engine.cancel_open_entries()
                # Let the engine see the stop and target go with the position, and
                # record the closing fills, before the ledger is re-based.
                await self._advance(session)
                result = int(session.venue.ledger_sum()) - before
                session.venue.reset_account(Paise(starting_paise))
                await session.engine.ingest_fills()  # writes the reset row
                return ResetOutcome(positions_closed=closed, result_paise=result)

    # ------------------------------------------------------------------
    # STOP, resume, and the two-step close-all (K5)
    # ------------------------------------------------------------------
    #
    # Why this lives here and not on ``fortitude_engine.stop.StopHandler``:
    # that handler keeps its switches, its receipt and its close-all token in
    # instance attributes, which is right for the long-running engine process
    # it was written for and wrong for the api, where every request builds a
    # new object. The spec's acceptance test 4 - "restart while STOP is engaged
    # keeps it engaged" - is the same statement from the other side. So the
    # durable facts are rows: ``kill_switches`` says whether trading is halted
    # (and ``_context`` already refuses a card build on it), ``stop_receipts``
    # says what the tap did, and ``close_all_tokens`` holds the figure the
    # trader was shown between the two halves of a close-all.

    async def _live_receipt(self, conn: AsyncConnection, user_id: UUID) -> StopReceiptView | None:
        """The halt in force for this trader, if there is one."""
        row = (
            await conn.execute(
                text(
                    "select engaged_at, halted, cancelled_entries, cancelled_cards, "
                    "kept_stops, elapsed_ms from stop_receipts "
                    "where user_id = :u and released_at is null"
                ),
                {"u": user_id},
            )
        ).first()
        if row is None:
            return None
        return StopReceiptView(
            engaged_at=row.engaged_at,
            halted=tuple(
                HaltedOwner(kind=h["kind"], owner_id=UUID(h["id"]), was=h["was"])
                for h in _rows(row.halted)
            ),
            cancelled_entries=tuple(str(s) for s in _rows(row.cancelled_entries)),
            cancelled_cards=tuple(str(s) for s in _rows(row.cancelled_cards)),
            kept_stops=tuple(str(s) for s in _rows(row.kept_stops)),
            positions_kept=await self._open_position_count(conn, user_id),
            elapsed_ms=int(row.elapsed_ms),
        )

    async def _open_position_count(self, conn: AsyncConnection, user_id: UUID) -> int:
        return int(
            (
                await conn.execute(
                    text(
                        "select count(*) from positions where user_id = :u "
                        "and closed_at is null and size_contracts <> 0"
                    ),
                    {"u": user_id},
                )
            ).scalar()
            or 0
        )

    async def stop_state(self, user_id: UUID) -> StopStateView:
        """Whether this trader is halted, and whether it was his tap or ours."""
        async with self.db.reader(user_id) as conn:
            scopes = {
                str(r.scope)
                for r in (
                    await conn.execute(
                        text(
                            "select scope from kill_switches where engaged and "
                            "(scope = 'global' or (scope = 'user' and user_id = :u))"
                        ),
                        {"u": user_id},
                    )
                ).all()
            }
            receipt = await self._live_receipt(conn, user_id)
        return StopStateView(stopped=bool(scopes), by_platform="global" in scopes, receipt=receipt)

    async def stop_everything(
        self, user_id: UUID, *, reason: str = "user_pressed_stop"
    ) -> StopReceiptView:
        """Halt everything that could open a position. Stops and targets stay.

        The order of the steps is the point. The kill switch goes in first, so
        a card build racing this request is refused rather than placed while we
        are still cancelling. The cancels follow. The venue is advanced after
        them, so an entry that filled in the moment before its cancel landed is
        recorded as a position that keeps its stop - the spec's edge table -
        instead of disappearing with the order.
        """
        started = self.now()
        async with self.db.writer() as conn:
            await self._lock_trader(conn, user_id)
            live = await self._live_receipt(conn, user_id)
            if live is not None:
                # A second tap. The one certain thing about a panic button is
                # that it gets pressed twice, so this returns the receipt of
                # the halt already in force and changes nothing.
                return replace(live, repeat=True)

            await conn.execute(
                text(
                    "insert into kill_switches "
                    "    (scope, user_id, engaged, reason, engaged_by, engaged_at) "
                    "values ('user', :u, true, :r, 'trader', :now) "
                    "on conflict (user_id) where scope = 'user' "
                    "do update set engaged = true, reason = :r, engaged_by = 'trader', "
                    "              engaged_at = :now, released_at = null, released_by = null"
                ),
                {"u": user_id, "r": reason, "now": started},
            )

            halted = await self._halt_owners(conn, user_id, reason=reason)

            specs = await self._specs(conn)
            await self.host.sequencer.prime(conn, _id_day(started))
            session = await self._session(conn, user_id, specs)
            async with session.lock:
                cancelled = [r.client_order_id for r in session.engine.open_entries()]
                await session.engine.cancel_open_entries()
                await self._advance(session)
                kept = [
                    order.client_order_id
                    for order in await session.venue.open_orders()
                    if order.role in ("stop", "target", "protective_stop")
                ]

            # A card past its expiry is waiting for nobody: every ticket preview
            # builds one that lives ten minutes, and they used to be counted
            # here for ever ("Withdrawn: 22 cards waiting for you" with none).
            # Mark those expired first; withdraw and count only the live ones.
            await conn.execute(
                text(
                    "update trade_cards set status = 'expired' "
                    "where user_id = :u and status in "
                    "('proposed', 'checked', 'awaiting_approval') and expires_at <= :now"
                ),
                {"u": user_id, "now": self.now()},
            )
            # Every live card is withdrawn, so none can be placed after STOP. But
            # only a proposal somebody else made for him (a strategy, a rule, the
            # agent, a news or link card) is *counted* on the receipt. A card he
            # started himself ('manual' or 'chart') is indistinguishable in the
            # data from a ticket preview (both are `awaiting_approval`, built by
            # the same call), and counting previews told a trader who placed
            # nothing that 22 cards were cleared. So his own are withdrawn
            # silently: the receipt never claims a number we cannot stand behind.
            withdrawn = (
                await conn.execute(
                    text(
                        "update trade_cards set status = 'cancelled' "
                        "where user_id = :u and status in "
                        "('proposed', 'checked', 'awaiting_approval') "
                        "returning id, source_kind"
                    ),
                    {"u": user_id},
                )
            ).all()
            # What a strategy or rule was asking goes with it. A pending exit stays:
            # STOP never keeps a trade open (rule 11).
            await conn.execute(
                text(
                    "update strategy_signals set status = 'withdrawn', reason_code = 'STOPPED', "
                    "note = 'Withdrawn: you pressed STOP.', settled_at = :now "
                    "where user_id = :u and kind = 'entry' and status in ('pending', 'waiting')"
                ),
                {"u": user_id, "now": self.now()},
            )
            cancelled_cards = [
                str(r.id) for r in withdrawn if r.source_kind not in _HAND_STARTED_CARDS
            ]

            positions_kept = await self._open_position_count(conn, user_id)
            elapsed_ms = int((self.now() - started).total_seconds() * 1000)
            halted_json = [{"kind": o.kind, "id": str(o.owner_id), "was": o.was} for o in halted]
            await conn.execute(
                text(
                    "insert into stop_receipts "
                    "    (user_id, engaged_at, reason, halted, cancelled_entries, "
                    "     cancelled_cards, kept_stops, elapsed_ms) "
                    "values (:u, :at, :r, cast(:h as jsonb), cast(:e as jsonb), "
                    "        cast(:c as jsonb), cast(:k as jsonb), :ms)"
                ),
                {
                    "u": user_id,
                    "at": started,
                    "r": reason,
                    "h": json.dumps(halted_json),
                    "e": json.dumps(cancelled),
                    "c": json.dumps(cancelled_cards),
                    "k": json.dumps(kept),
                    "ms": elapsed_ms,
                },
            )
            await write_audit(
                conn,
                user_id=user_id,
                actor=Actor(kind="user", id=str(user_id)),
                action="kill.engaged",
                subject=Subject(kind="user", id=str(user_id)),
                inputs={
                    "reason": reason,
                    "halted": halted_json,
                    "cancelled_entries": cancelled,
                    "cancelled_cards": cancelled_cards,
                    "elapsed_ms": elapsed_ms,
                },
                payload={"kept_stops": kept, "positions_kept": positions_kept},
            )
            return StopReceiptView(
                engaged_at=started,
                halted=tuple(halted),
                cancelled_entries=tuple(cancelled),
                cancelled_cards=tuple(cancelled_cards),
                kept_stops=tuple(kept),
                positions_kept=positions_kept,
                elapsed_ms=elapsed_ms,
            )

    async def _halt_owners(
        self, conn: AsyncConnection, user_id: UUID, *, reason: str
    ) -> list[HaltedOwner]:
        """Pause every running strategy run and every live agent.

        Each one's PREVIOUS status comes back, because that is the only moment
        it still exists: ``app.pause_agent`` overwrites it and records nothing,
        and nothing in the repo un-pauses an agent. Resume restores exactly
        what is returned here rather than guessing, which could promote a paper
        agent to live or demote a live one.

        ``update ... from (select ...) old`` is what makes that possible -
        ``returning`` alone would hand back the status this statement just
        wrote. ``app.pause_agent`` itself is not called because it reads
        ``app.current_user_id()`` and this transaction is the system role,
        which sets no user; the scoping it would do is written out by hand
        below, including leaving a stopped agent alone.
        """
        halted: list[HaltedOwner] = []
        runs = (
            await conn.execute(
                text(
                    "update strategy_runs r set status = 'paused', pause_reason = :r "
                    "from (select id, status from strategy_runs "
                    "      where user_id = :u and status = 'running') old "
                    "where r.id = old.id returning old.id as id, old.status as was"
                ),
                {"u": user_id, "r": reason},
            )
        ).all()
        halted += [
            HaltedOwner(kind="strategy_run", owner_id=UUID(str(r.id)), was=str(r.was)) for r in runs
        ]
        agents = (
            await conn.execute(
                text(
                    "update agents a set status = 'paused', paused_until = null, "
                    "pause_reason = :r "
                    "from (select id, status from agents where user_id = :u and status in "
                    "      ('paper', 'live_confirm', 'live_auto')) old "
                    "where a.id = old.id returning old.id as id, old.status as was"
                ),
                {"u": user_id, "r": reason},
            )
        ).all()
        halted += [
            HaltedOwner(kind="agent", owner_id=UUID(str(r.id)), was=str(r.was)) for r in agents
        ]
        return halted

    async def resume(self, user_id: UUID, owner_id: UUID | None = None) -> ResumedView:
        """Lift the halt, one owner at a time (K5 step 4).

        With no owner this releases the trader's own switch, which is the one
        that stops a manual entry. With an owner it puts that single strategy
        run or agent back exactly as it was and leaves the rest halted, so
        resuming one is never resuming all. Limits are deliberately not re-read
        here: the next card build reads them, which is the only moment they can
        be checked against a price.
        """
        async with self.db.writer() as conn:
            await self._lock_trader(conn, user_id)
            receipt = await self._live_receipt(conn, user_id)
            now = self.now()
            if owner_id is None:
                await conn.execute(
                    text(
                        "update kill_switches set engaged = false, released_at = :now, "
                        "released_by = 'trader' "
                        "where scope = 'user' and user_id = :u and engaged"
                    ),
                    {"u": user_id, "now": now},
                )
                await conn.execute(
                    text(
                        "update stop_receipts set released_at = :now "
                        "where user_id = :u and released_at is null"
                    ),
                    {"u": user_id, "now": now},
                )
                await write_audit(
                    conn,
                    user_id=user_id,
                    actor=Actor(kind="user", id=str(user_id)),
                    action="kill.released",
                    subject=Subject(kind="user", id=str(user_id)),
                    inputs={"owner": None},
                    payload={"scope": "user"},
                )
                return ResumedView(
                    resumed="user",
                    owner_id=None,
                    still_halted=len(receipt.halted) if receipt else 0,
                )

            held = receipt.halted if receipt else ()
            owner = next((o for o in held if o.owner_id == owner_id), None)
            if owner is None:
                raise TradeRefusal(
                    404, "NOT_HALTED", "That is not one of the things this STOP paused."
                )
            # Written out per table rather than built as one string with the
            # table name interpolated. The two statements are not the same -
            # only an agent has `paused_until` to clear - and a query this
            # close to a status change is worth reading literally.
            if owner.kind == "strategy_run":
                back = await conn.execute(
                    text(
                        "update strategy_runs set status = :was, pause_reason = null "
                        "where id = :i and user_id = :u and status = 'paused'"
                    ),
                    {"i": owner_id, "u": user_id, "was": owner.was},
                )
                if back.rowcount == 0:
                    # He switched it off after STOP paused it. Off stays off.
                    raise TradeRefusal(
                        409, "SWITCHED_OFF", "You switched that off, so it was not started again."
                    )
            else:
                await conn.execute(
                    text(
                        "update agents set status = :was, pause_reason = null, "
                        "paused_until = null where id = :i and user_id = :u"
                    ),
                    {"i": owner_id, "u": user_id, "was": owner.was},
                )
            remaining = [
                {"kind": o.kind, "id": str(o.owner_id), "was": o.was}
                for o in held
                if o.owner_id != owner_id
            ]
            await conn.execute(
                text(
                    "update stop_receipts set halted = cast(:h as jsonb) "
                    "where user_id = :u and released_at is null"
                ),
                {"u": user_id, "h": json.dumps(remaining)},
            )
            await write_audit(
                conn,
                user_id=user_id,
                actor=Actor(kind="user", id=str(user_id)),
                action="kill.released",
                subject=Subject(kind=owner.kind, id=str(owner_id)),
                inputs={"owner": str(owner_id), "restored_to": owner.was},
                payload={"scope": owner.kind},
            )
            return ResumedView(resumed=owner.kind, owner_id=owner_id, still_halted=len(remaining))

    # ------------------------------------------------------------------
    # close all: priced first, then confirmed (K5 step 5)
    # ------------------------------------------------------------------

    async def close_all_preview(self, user_id: UUID) -> ClosePreviewView:
        """What closing everything at the current book would give, closing nothing.

        Priced by walking the book for the exit side, not at the mark: the mark
        is a number in the middle, and what he would actually get is what the
        depth on his side of the book pays. The kill switch is deliberately NOT
        a blocker here - closing is a reduce-only exit, which rule 11 says
        nothing may block, and close-all is the thing a trader reaches for
        straight after STOP.
        """
        now = self.now()
        expires = now + timedelta(seconds=CLOSE_ALL_TOKEN_SECONDS)

        def unpriced(blocked: Literal["stale_price", "no_book"] | None) -> ClosePreviewView:
            """A preview with nothing to confirm, so it carries no usable token."""
            return ClosePreviewView(
                token=_NO_TOKEN,
                issued_at=now,
                expires_at=expires,
                result_paise=0,
                per_position=(),
                blocked=blocked,
            )

        async with self.db.writer() as conn:
            specs = await self._specs(conn)
            await self.host.sequencer.prime(conn, _id_day(now))
            session = await self._session(conn, user_id, specs)
            async with session.lock:
                await self._advance(session)
                held = [
                    (p, spec)
                    for p in await session.venue.positions()
                    if (spec := session.engine.specs.get(p.instrument_id)) is not None
                ]
                if not held:
                    return unpriced(None)

                # Staleness first, before anything is priced: a figure walked
                # off a book we cannot date is not a figure to show him. The
                # rule is `_reset_blocker`'s - an age we do not know counts
                # as too old.
                ages = [
                    _age(now, mark[1]) if (mark := session.feed.mark(p.instrument_id)) else None
                    for p, _ in held
                ]
                known = [a for a in ages if a is not None]
                if len(known) < len(ages) or any(a >= PRICE_BLOCK_SECONDS for a in known):
                    return unpriced("stale_price")

                fx = session.feed.usd_inr()
                if fx is None:
                    return unpriced("no_book")

                total = 0
                rows: list[tuple[str, int]] = []
                prices: list[dict[str, str]] = []
                for position, spec in held:
                    # The book the close will fill on, read now - as closing
                    # one position does. Pricing only the stored snapshot
                    # refused close-all as `no_book` whenever none had been
                    # written lately, though each close on its own worked.
                    await self._read_live_book(session, spec)
                    book = session.feed.order_book(position.instrument_id)
                    if book is None:
                        return unpriced("no_book")
                    long = position.size_contracts > 0
                    n = abs(int(position.size_contracts))
                    # The exit takes the other side: a long sells into the
                    # bids, a short buys the asks.
                    exit_side: Literal["long", "short"] = "short" if long else "long"
                    walked = walk(book, side=exit_side, size=n)
                    average = OrderBookSnapshot.average(walked)
                    if average is None:
                        # Nothing at all on his side of the book.
                        return unpriced("no_book")
                    # The trade's net, as the close will record it: the
                    # same arithmetic as closing one position.
                    row = self._projected_close_paise(session, spec, position, walked, fx, now)
                    rows.append((spec.display_name, row))
                    prices.append(
                        {"instrument_id": str(position.instrument_id), "price": str(average)}
                    )
                    total += row

            token = uuid4()
            await conn.execute(
                text(
                    "insert into close_all_tokens "
                    "    (id, user_id, issued_at, result_paise, prices) "
                    "values (:t, :u, :at, :r, cast(:p as jsonb))"
                ),
                {"t": token, "u": user_id, "at": now, "r": total, "p": json.dumps(prices)},
            )
            return ClosePreviewView(
                token=token,
                issued_at=now,
                expires_at=expires,
                result_paise=total,
                per_position=tuple(rows),
            )

    async def close_all_execute(self, user_id: UUID, token: UUID) -> CloseAllOutcome:
        """Close every position, but only against the figure he was just shown.

        The token is spent here whatever happens next, so a confirmation cannot
        be replayed. An unknown, spent or expired token closes nothing and says
        the prices moved, which is the honest reading: the figure on his screen
        is no longer one we will stand behind.
        """
        now = self.now()
        async with self.db.writer() as conn:
            await self._lock_trader(conn, user_id)
            row = (
                await conn.execute(
                    text(
                        "update close_all_tokens set used_at = :now "
                        "where id = :t and user_id = :u and used_at is null "
                        "returning issued_at, result_paise"
                    ),
                    {"t": token, "u": user_id, "now": now},
                )
            ).first()
            if row is None:
                raise TradeRefusal(409, "CLOSE_ALL_STALE", _CLOSE_ALL_MOVED)
            if now - row.issued_at > timedelta(seconds=CLOSE_ALL_TOKEN_SECONDS):
                raise TradeRefusal(409, "CLOSE_ALL_STALE", _CLOSE_ALL_MOVED)

            specs = await self._specs(conn)
            await self.host.sequencer.prime(conn, _id_day(now))
            session = await self._session(conn, user_id, specs)
            async with session.lock:
                await self._advance(session)
                held = await session.venue.positions()
                before = int(session.venue.ledger_sum())
                closed = 0
                for position in held:
                    spec = session.engine.specs.get(position.instrument_id)
                    if spec is not None:
                        await self._read_live_book(session, spec)
                    if await session.engine.close_position(
                        position.instrument_id, cause="stop_all"
                    ):
                        closed += 1
                # So the closing fills, and the stops that went with the
                # positions, are recorded before the result is read.
                await self._advance(session)
                delta = int(session.venue.ledger_sum()) - before
                finals = [session.engine.results.get(p.instrument_id) for p in held]
                if finals and all(
                    r is not None and not r.is_open and r.closed_at is not None for r in finals
                ):
                    # Each trade's recorded net, as the preview priced it.
                    result = sum(int(r.net_paise) for r in finals if r is not None)
                else:
                    result = delta
            await write_audit(
                conn,
                user_id=user_id,
                actor=Actor(kind="user", id=str(user_id)),
                action="position.closed",
                # The close-all itself is the subject, which is also how the
                # token reaches the trail at all: `write_audit` refuses any
                # field whose name looks like a secret, and "token" is one of
                # them. That rule is right and shared, so the id goes where it
                # is an identifier rather than an input.
                subject=Subject(kind="close_all", id=str(token)),
                inputs={"reason": "close_all", "closed": closed},
                payload={"result_paise": result, "shown_paise": int(row.result_paise)},
            )
            return CloseAllOutcome(positions_closed=closed, result_paise=result)

    # ------------------------------------------------------------------
    # one position's exits: close it, move its stop, cancel an entry (S25)
    # ------------------------------------------------------------------
    #
    # Three things hold for all four methods below, and each is a rule:
    #
    # - Nothing here reads a price age, the kill switch or the onboarding gate
    #   to decide whether to act. Each is an exit or a cancel, and rule 11 says
    #   nothing blocks one. A stale price is reported, never obeyed.
    # - Each goes through the session's `OrderEngine` and the paper venue, on
    #   this request's transaction, so the order rows, the transitions and the
    #   audit rows commit with the change or not at all (rule 6).
    # - The risk engine runs on the close and on the stop move, at both phases
    #   (rule 5). An exit always passes it - `check` returns before any limit
    #   for `is_exit` - but it runs, and its rows are stored against the card
    #   that opened the trade, so S28 shows the exit was checked.

    async def _held(
        self, session: _Session, user_id: UUID, symbol: str
    ) -> tuple[InstrumentSpec, VenuePosition]:
        """The open position on this market, from the venue session (held specs included)."""
        spec = next(
            (s for s in session.engine.specs.values() if s.symbol.lower() == symbol.lower()),
            None,
        )
        if spec is not None:
            for position in await session.venue.positions():
                if position.instrument_id == spec.instrument_id and position.size_contracts:
                    return spec, position
        raise TradeRefusal(404, "NO_POSITION", "You have no open trade on that market.")

    async def _check_exit(
        self,
        session: _Session,
        user_id: UUID,
        spec: InstrumentSpec,
        position: VenuePosition,
        *,
        stop: Decimal | None,
        signal: str,
    ) -> None:
        """Rule 5 for an exit: both phases, stored against the trade's own card."""
        card_id: UUID | None = None
        held = session.engine.live_stop(spec.instrument_id)
        if held is not None:
            entry = session.engine.orders.get(held[0].entry_client_order_id)
            card_id = entry.trade_card_id if entry else None
        long = position.size_contracts > 0
        mark = session.feed.mark(spec.instrument_id)
        draft = IntentDraft(
            user_id=user_id,
            instrument_id=spec.instrument_id,
            side="short" if long else "long",
            order_type="market",
            entry=mark[0] if mark else position.avg_entry,
            stop=stop,
            size_contracts=abs(int(position.size_contracts)),
            leverage=position.leverage,
            max_loss_paise=Paise(0),
            signal_key=signal,
            is_exit=True,
            trade_card_id=card_id,
            margin_mode=position.margin_mode,
        )
        phases: tuple[Phase, ...] = ("card_build", "pre_send")
        for phase in phases:
            decision = check(draft, None, phase)
            if session.engine.journal is not None and card_id is not None:
                await session.engine.journal.record_risk_checks(
                    trade_card_id=card_id, decision=decision
                )
            if not decision.passed:  # pragma: no cover - an exit always passes
                raise TradeRefusal(409, "BLOCKED", decision.message or _GENERIC_REJECT)

    def _stop_result(
        self,
        spec: InstrumentSpec,
        position: VenuePosition,
        stop: Decimal | None,
        fx: Decimal | None,
    ) -> int | None:
        """What the trade gives if the stop fills at its price, less the exit fee and GST."""
        if stop is None or fx is None:
            return None
        long = position.size_contracts > 0
        n = abs(int(position.size_contracts))
        gross = _pnl_paise(
            "long" if long else "short", n, position.avg_entry, stop, spec.contract_value, fx
        )
        return gross - _exit_fee_paise(spec, n, stop, fx)

    def _projected_close_paise(
        self,
        session: _Session,
        spec: InstrumentSpec,
        position: VenuePosition,
        walked: Sequence[BookFill],
        fx: Decimal,
        now: datetime,
    ) -> int:
        """The trade's result if it closed on ``walked`` now: the record's own arithmetic.

        A copy of the position's running :class:`TradeResult` (its entry fee,
        GST and funding already in) takes the walked levels as taker fills,
        priced and fee'd exactly as the paper venue fills them, and its
        ``net_paise`` is the answer - so the preview is the figure the close
        will record, and not a second formula that left the entry fee out.
        """
        held = session.engine.results.get(spec.instrument_id)
        if held is not None and held.is_open:
            tally = replace(held, seen_fills=set(held.seen_fills))
        else:  # pragma: no cover - a held position always has its result
            tally = TradeResult(
                user_id=session.engine.user_id,
                instrument_id=spec.instrument_id,
                size_contracts=int(position.size_contracts),
                avg_entry=position.avg_entry,
            )
        exit_side: Literal["long", "short"] = "short" if position.size_contracts > 0 else "long"
        for i, level in enumerate(walked):
            notional = notional_usd(
                price=level.price, contract_value=spec.contract_value, contracts=level.size
            )
            fee = fee_usd(notional=notional, rate=spec.fee_rate("taker"))
            tally.apply_fill(
                VenueFill(
                    venue_fill_id=f"preview-{i}",
                    client_order_id="preview",
                    instrument_id=spec.instrument_id,
                    price=level.price,
                    size_contracts=level.size,
                    fee_usd=fee,
                    fee_paise=usd_to_paise(fee, fx_rate=fx),
                    gst_paise=usd_to_paise(gst_usd(fee), fx_rate=fx),
                    liquidity="taker",
                    fx_rate=fx,
                    ts=now,
                ),
                side=exit_side,
                role="close",
                cause="tap",
                contract_value=spec.contract_value,
            )
        return int(tally.net_paise)

    def _recorded_result_paise(
        self, session: _Session, instrument_id: UUID, ledger_delta: int
    ) -> int:
        """What a close recorded: the closed position's net, else the cash it moved.

        A full close has a closed :class:`TradeResult` whose ``net_paise`` is
        what the why page and the trades export show. A part close has no final
        result yet, so it says what the close itself moved on the ledger.
        """
        held = session.engine.results.get(instrument_id)
        if held is not None and not held.is_open and held.closed_at is not None:
            return int(held.net_paise)
        return ledger_delta

    async def close_position_preview(self, user_id: UUID, symbol: str) -> ClosePositionPreview:
        """The rupee result of closing one position now, before anything closes (rule 1).

        Walked off the book on his exit side, as the close will be filled, with
        the exit fee and its GST taken off. A price older than the entry limit
        is shown with its age and does not withhold the figure: the close it
        describes is allowed regardless (rule 11).
        """
        now = self.now()
        async with self.db.writer() as conn:
            specs = await self._specs(conn)
            await self.host.sequencer.prime(conn, _id_day(now))
            session = await self._session(conn, user_id, specs)
            async with session.lock:
                await self._advance(session)
                spec, position = await self._held(session, user_id, symbol)
                await self._read_live_book(session, spec)
                long = position.size_contracts > 0
                n = abs(int(position.size_contracts))
                mark = session.feed.mark(spec.instrument_id)
                age = _age(now, mark[1]) if mark else None
                fx = session.feed.usd_inr()
                book = session.feed.order_book(spec.instrument_id)
                walked = (
                    walk(book, side="short" if long else "long", size=n) if book is not None else []
                )
                average = OrderBookSnapshot.average(walked)
                result = (
                    self._projected_close_paise(session, spec, position, walked, fx, now)
                    if average is not None and fx is not None
                    else None
                )
        return ClosePositionPreview(
            symbol=spec.symbol,
            display_name=spec.display_name,
            side="long" if long else "short",
            contracts=n,
            price=bounded(average) if average is not None else None,
            result_paise=result,
            price_age_seconds=age,
            stale=age is None or age >= PRICE_BLOCK_SECONDS,
        )

    async def close_position(self, user_id: UUID, symbol: str) -> PositionClosed:
        """Close one position with a reduce-only market order (O6, spec 02).

        The order is the engine's own (:meth:`OrderEngine.close_position`):
        minted id ending ``-C``, state machine, audit rows, and its stop and
        target cancelled once the position is flat. Never refused for an old
        price, the kill switch or an unfinished onboarding (rule 11) - the venue
        fills an exit against the last book it has.
        """
        async with self.db.writer() as conn:
            await self.host.sequencer.prime(conn, _id_day(self.now()))
            specs = await self._specs(conn)
            session = await self._session(conn, user_id, specs)
            async with session.lock:
                await self._advance(session)
                return await self._close_held(conn, user_id, session, symbol, run=None)

    async def _close_held(
        self,
        conn: AsyncConnection,
        user_id: UUID,
        session: _Session,
        symbol: str,
        *,
        run: RunOwner | None,
    ) -> PositionClosed:
        """The close itself, by the trader's tap or by a run's own exit rule (``run``).

        The caller holds the mint lock and ``session.lock``, and has advanced it.
        """
        cause: Literal["tap", "rule"] = "tap" if run is None else "rule"
        spec, position = await self._held(session, user_id, symbol)
        await self._check_exit(
            session, user_id, spec, position, stop=None, signal=f"close:{spec.symbol}"
        )
        await self._read_live_book(session, spec)
        before = int(session.venue.ledger_sum())
        cid = await session.engine.close_position(spec.instrument_id, cause=cause)
        if cid is None:
            raise TradeRefusal(409, "CLOSE_REFUSED", _CLOSE_REFUSED)
        await self._advance(session)
        result = self._recorded_result_paise(
            session, spec.instrument_id, int(session.venue.ledger_sum()) - before
        )
        left = next(
            (
                abs(int(p.size_contracts))
                for p in await session.venue.positions()
                if p.instrument_id == spec.instrument_id
            ),
            0,
        )
        await write_audit(
            conn,
            user_id=user_id,
            actor=Actor(kind="user", id=str(user_id))
            if run is None
            else Actor(kind="system", id="engine"),
            action="position.closed",
            subject=Subject(kind="order", id=cid),
            inputs={
                "reason": cause,
                "symbol": spec.symbol,
                "still_open": left,
                **({} if run is None else {"run_id": str(run.run_id)}),
            },
            payload={"result_paise": result},
        )
        return PositionClosed(
            symbol=spec.symbol,
            display_name=spec.display_name,
            client_order_id=cid,
            result_paise=result,
            still_open=left,
        )

    async def move_stop(self, user_id: UUID, symbol: str, stop: Decimal) -> StopMoved:
        """Move the stop on one open position, in place (rules 2, 5 and 6).

        There is no way to remove a stop through here: the price is required,
        and the move is an amendment of the resting stop, never a cancel and a
        new one. Anything that refuses the move - a price on the wrong side of
        the mark, past the forced close, off tick, or a widening the risk
        engine blocks - leaves the old stop exactly where it was, and the
        sentence says so.

        Rule 5: the risk engine runs on the move at both phases
        (:func:`fortitude_engine.risk.check_stop_move`). Closer to the price
        always passes (rule 11). Further from it must fit the per-trade limit
        and the day's budgets on the rupees code computes at the new stop -
        the Positions screen's own figure.

        Rule 6: a move writes ``stop.moved`` and a refused move writes
        ``stop.move_refused``, each with both stops, both rupee figures and the
        verdict, in this request's transaction. A refusal is raised only after
        that transaction commits, so the row is not rolled back with it.
        """
        now = self.now()
        refusal: TradeRefusal | None = None
        async with self.db.writer() as conn:
            specs = await self._specs(conn)
            await self.host.sequencer.prime(conn, _id_day(now))
            session = await self._session(conn, user_id, specs)
            async with session.lock:
                await self._advance(session)
                spec, position = await self._held(session, user_id, symbol)
                long = position.size_contracts > 0
                side: Literal["long", "short"] = "long" if long else "short"
                new = round_to_tick(stop, tick=spec.tick_size, side=side)
                held = session.engine.live_stop(spec.instrument_id)
                if held is None:
                    raise TradeRefusal(409, "NO_LIVE_STOP", _STOP_BEING_RESTORED)
                previous = held[1].stop_price
                fx = session.feed.usd_inr()
                entry = session.engine.orders.get(held[0].entry_client_order_id)
                card_id = entry.trade_card_id if entry else None
                hold_days = await self._card_hold_days(conn, card_id)
                risk_before = self._at_risk(session, spec, position, previous, fx, hold_days)
                risk_after = self._at_risk(session, spec, position, new, fx, hold_days)
                if previous is not None and new == previous:
                    return StopMoved(
                        symbol=spec.symbol,
                        display_name=spec.display_name,
                        stop_client_order_id=held[1].client_order_id,
                        stop_price=bounded(new),
                        previous_stop_price=bounded(previous),
                        direction="unchanged",
                        loss_at_stop_paise=self._stop_result(spec, position, new, fx),
                        previous_loss_at_stop_paise=self._stop_result(spec, position, previous, fx),
                        at_risk_paise=risk_after,
                        previous_at_risk_paise=risk_before,
                    )
                move = StopMoveDraft(
                    user_id=user_id,
                    instrument_id=spec.instrument_id,
                    side=side,
                    previous_stop=previous,
                    new_stop=new,
                    previous_loss_paise=Paise(risk_before) if risk_before is not None else None,
                    new_loss_paise=Paise(risk_after) if risk_after is not None else None,
                    trade_card_id=card_id,
                )
                detail: dict[str, object] = {
                    "symbol": spec.symbol,
                    "direction": "widened" if move.widens else "tightened",
                    "previous_at_risk_paise": risk_before,
                    "at_risk_paise": risk_after,
                }
                liq = position.liquidation_price
                if liq is not None and (new <= liq if long else new >= liq):
                    refusal = TradeRefusal(422, "STOP_PAST_FORCED_CLOSE", _STOP_PAST_FORCED)
                else:
                    refusal = await self._check_stop_move(conn, user_id, spec, session, move)
                if refusal is None:
                    moved = await session.engine.move_stop(
                        spec.instrument_id,
                        new,
                        cause="tap",
                        detail={**detail, "verdict": "passed"},
                    )
                    if not moved.moved:
                        refusal = TradeRefusal(
                            422,
                            moved.reason or "STOP_NOT_MOVED",
                            _stop_refusal(moved.reason, long),
                        )
                    else:
                        await self._advance(session)
                if refusal is not None:
                    log.info(
                        "stop.move_refused",
                        user_id=str(user_id),
                        symbol=spec.symbol,
                        reason=refusal.code,
                    )
                    await write_audit(
                        conn,
                        user_id=user_id,
                        actor=Actor(kind="user", id=str(user_id)),
                        action="stop.move_refused",
                        subject=Subject(kind="order", id=held[1].client_order_id),
                        inputs={
                            **detail,
                            "from": str(previous) if previous is not None else None,
                            "to": str(new),
                            "cause": "tap",
                            "verdict": "refused",
                            "reason_code": refusal.code,
                        },
                        payload={"message": refusal.message},
                    )
        if refusal is not None:
            raise refusal
        return StopMoved(
            symbol=spec.symbol,
            display_name=spec.display_name,
            stop_client_order_id=moved.stop_client_order_id or held[1].client_order_id,
            stop_price=bounded(new),
            previous_stop_price=bounded(previous) if previous is not None else None,
            direction="widened" if move.widens else "tightened",
            loss_at_stop_paise=self._stop_result(spec, position, new, fx),
            previous_loss_at_stop_paise=self._stop_result(spec, position, previous, fx),
            at_risk_paise=risk_after,
            previous_at_risk_paise=risk_before,
        )

    async def stop_preview(self, user_id: UUID, symbol: str, stop: Decimal) -> StopPreview:
        """What moving the stop to ``stop`` would cost, and whether it would be allowed.

        Read-only: nothing is moved, no risk check is stored and no audit row is
        written - a preview is not a request, and it runs on every keystroke.
        The figures are :meth:`move_stop`'s own (``_stop_result`` and
        ``_at_risk``) and the verdict is the same three refusals in the same
        order: on the wrong side of the price, past the forced close, then
        :func:`fortitude_engine.risk.check_stop_move` on both phases. The venue
        is not asked, so a price that is off its tick is rounded to it here as
        the move would round it.
        """
        async with self.db.writer() as conn:
            specs = await self._specs(conn)
            session = await self._session(conn, user_id, specs)
            async with session.lock:
                spec, position = await self._held(session, user_id, symbol)
                long = position.size_contracts > 0
                side: Literal["long", "short"] = "long" if long else "short"
                new = round_to_tick(stop, tick=spec.tick_size, side=side)
                held = session.engine.live_stop(spec.instrument_id)
                if held is None:
                    raise TradeRefusal(409, "NO_LIVE_STOP", _STOP_BEING_RESTORED)
                previous = held[1].stop_price
                fx = session.feed.usd_inr()
                entry = session.engine.orders.get(held[0].entry_client_order_id)
                card_id = entry.trade_card_id if entry else None
                hold_days = await self._card_hold_days(conn, card_id)
                risk_before = self._at_risk(session, spec, position, previous, fx, hold_days)
                risk_after = self._at_risk(session, spec, position, new, fx, hold_days)
                move = StopMoveDraft(
                    user_id=user_id,
                    instrument_id=spec.instrument_id,
                    side=side,
                    previous_stop=previous,
                    new_stop=new,
                    previous_loss_paise=Paise(risk_before) if risk_before is not None else None,
                    new_loss_paise=Paise(risk_after) if risk_after is not None else None,
                    trade_card_id=card_id,
                )
                unchanged = previous is not None and new == previous
                refusal: TradeRefusal | None = None
                if not unchanged:
                    mark = session.feed.mark(spec.instrument_id)
                    liq = position.liquidation_price
                    if mark is not None and (new >= mark[0] if long else new <= mark[0]):
                        refusal = TradeRefusal(
                            422, "STOP_ON_WRONG_SIDE", _stop_refusal("STOP_ON_WRONG_SIDE", long)
                        )
                    elif liq is not None and (new <= liq if long else new >= liq):
                        refusal = TradeRefusal(422, "STOP_PAST_FORCED_CLOSE", _STOP_PAST_FORCED)
                    else:
                        refusal = await self._check_stop_move(
                            conn, user_id, spec, session, move, record=False
                        )
        return StopPreview(
            symbol=spec.symbol,
            display_name=spec.display_name,
            stop_price=bounded(new),
            previous_stop_price=bounded(previous) if previous is not None else None,
            direction="unchanged" if unchanged else "widened" if move.widens else "tightened",
            loss_at_stop_paise=self._stop_result(spec, position, new, fx),
            at_risk_paise=risk_after,
            previous_at_risk_paise=risk_before,
            allowed=refusal is None,
            refusal_code=refusal.code if refusal else None,
            refusal=refusal.message if refusal else None,
        )

    async def _card_hold_days(self, conn: AsyncConnection, card_id: UUID | None) -> Decimal:
        """The hold the trade's card counted funding over, as the Positions screen reads it."""
        if card_id is None:
            return _hold_days(None)
        stored = (
            await conn.execute(
                text("select body ->> 'hold_days' from trade_cards where id = :c"), {"c": card_id}
            )
        ).scalar()
        return _hold_days(stored)

    def _at_risk(
        self,
        session: _Session,
        spec: InstrumentSpec,
        position: VenuePosition,
        stop: Decimal | None,
        fx: Decimal | None,
        hold_days: Decimal,
    ) -> int | None:
        """Rupees at risk at ``stop`` on what is held: the Positions screen's figure."""
        if stop is None or fx is None:
            return None
        return int(
            loss_at_stop_paise(
                side="long" if position.size_contracts > 0 else "short",
                contracts=abs(int(position.size_contracts)),
                entry=position.avg_entry,
                stop=stop,
                spec=spec,
                hold_days=hold_days,
                funding_rate=session.feed.funding_rate(spec.instrument_id) or Decimal(0),
                fx_rate=fx,
            )
        )

    async def _check_stop_move(
        self,
        conn: AsyncConnection,
        user_id: UUID,
        spec: InstrumentSpec,
        session: _Session,
        move: StopMoveDraft,
        *,
        record: bool = True,
    ) -> TradeRefusal | None:
        """Rule 5 on a stop move: both phases, stored against the trade's own card.

        ``record=False`` is the preview: the same verdict, nothing stored.

        The context is the one an entry gets, with one change: this position's
        own open loss is left out of the unrealised total, because its loss at
        the new stop already counts it. A tightened stop never reads the
        context at all (rule 11), so an unreadable limit row cannot hold it up.
        """
        ctx: RiskContext | None = None
        if move.widens:
            try:
                account = await self._account(conn, user_id)
                ctx = await self._context(conn, user_id, spec, session, account)
            except TradeRefusal:
                ctx = None
            if ctx is not None:
                others = sum(
                    int(p.unrealised_paise)
                    for p in await session.venue.positions()
                    if p.instrument_id != spec.instrument_id
                )
                ctx = replace(ctx, unrealised_loss_paise=Paise(max(0, -others)))
        phases: tuple[Phase, ...] = ("card_build", "pre_send")
        refusal: TradeRefusal | None = None
        for phase in phases:
            # Both phases run and are stored even when the first blocks, so the
            # trade's record shows the move was checked twice, as an order is.
            decision = check_stop_move(move, ctx, phase)
            if record and session.engine.journal is not None and move.trade_card_id is not None:
                await session.engine.journal.record_risk_checks(
                    trade_card_id=move.trade_card_id, decision=decision
                )
            if not decision.passed and refusal is None:
                refusal = TradeRefusal(
                    422, "STOP_MOVE_BLOCKED", decision.message or _STOP_MOVE_BLOCKED
                )
        return refusal

    async def cancel_entry(self, user_id: UUID, client_order_id: str) -> EntryCancelled:
        """Cancel an entry that has not filled, or the rest of one that part-filled.

        Never refused for an old price or the kill switch (rule 11). If the
        entry filled in the moment before the cancel, it is a position now,
        protected by its stop, and he is told so rather than shown a cancel
        that did not happen.
        """
        now = self.now()
        async with self.db.writer() as conn:
            specs = await self._specs(conn)
            await self.host.sequencer.prime(conn, _id_day(now))
            session = await self._session(conn, user_id, specs)
            async with session.lock:
                await self._advance(session)
                record = session.engine.orders.get(client_order_id)
                if record is None or record.role != "entry":
                    raise TradeRefusal(404, "UNKNOWN_ORDER", "We could not find that order.")
                if record not in session.engine.open_entries():
                    if record.filled_contracts:
                        raise TradeRefusal(409, "ALREADY_FILLED", _ENTRY_ALREADY_FILLED)
                    raise TradeRefusal(409, "NOT_OPEN", "That order is no longer waiting.")
                done = await session.engine.cancel_entry(client_order_id, cause="tap")
                await self._advance(session)
                spec = session.engine.specs.get(done.instrument_id)
        return EntryCancelled(
            client_order_id=done.client_order_id,
            display_name=spec.display_name if spec else "",
            filled_contracts=done.filled_contracts,
            size_contracts=done.size_contracts,
        )

    # ------------------------------------------------------------------
    # GET /positions, GET /orders
    # ------------------------------------------------------------------
    async def positions(self, user_id: UUID) -> list[PositionView]:
        now = self.now()
        async with self.db.writer() as conn:
            # A read: it advances nothing and calls no venue (system review, 27
            # Nov, finding 4). The stop watcher advances every exposed trader
            # every 2 s; this used to do it again, under his lock, with a live
            # book read, on every Positions and chart open.
            live_liq: dict[UUID, Decimal | None] = {}
            session = self.host.sessions.get(user_id)
            if session is not None:
                # A cross position's forced close depends on the account's
                # balance, which only the venue session holds right now.
                live_liq = {
                    p.instrument_id: p.liquidation_price
                    for p in await session.venue.positions()
                    if p.margin_mode == "cross"
                }
            feed = DbFeed()
            # A market can be unlisted while he holds it; his trade is still shown.
            specs = await self._specs_with_exposure(conn, user_id, await self._specs(conn))
            await feed.refresh(conn, [(i, s.symbol) for i, s in specs.items()], now=now)
            rows = (
                await conn.execute(
                    text(
                        "select p.instrument_id, p.size_contracts, p.avg_entry, p.protected, "
                        "p.realised_paise, p.opened_at, p.margin_mode, "
                        "(select o.leverage from brackets b join orders o "
                        "   on o.id = b.entry_order_id "
                        "  where b.id = p.protecting_bracket_id) as leverage, "
                        "(select o.stop_price from brackets b join orders o "
                        "   on o.id = b.stop_order_id "
                        "  where b.id = p.protecting_bracket_id) as stop_price, "
                        "(select o.limit_price from brackets b join orders o "
                        "   on o.id = b.target_order_id "
                        "  where b.id = p.protecting_bracket_id) as target_price, "
                        # The card's expected hold, so the loss at the stop
                        # carries the funding the card itself counted.
                        "(select c.body ->> 'hold_days' from brackets b join orders o "
                        "   on o.id = b.entry_order_id join trade_cards c "
                        "   on c.id = o.trade_card_id "
                        "  where b.id = p.protecting_bracket_id) as hold_days "
                        "from positions p where p.user_id = :u and p.closed_at is null "
                        "and p.size_contracts <> 0 order by p.opened_at"
                    ),
                    {"u": user_id},
                )
            ).all()
        fx = feed.usd_inr()
        out: list[PositionView] = []
        for r in rows:
            spec = specs.get(UUID(str(r.instrument_id)))
            if spec is None:
                continue
            side: Literal["long", "short"] = "long" if r.size_contracts > 0 else "short"
            n = abs(int(r.size_contracts))
            mark = feed.mark(spec.instrument_id)
            unreal = (
                _pnl_paise(side, n, r.avg_entry, mark[0], spec.contract_value, fx)
                if mark and fx
                else None
            )
            lev = r.leverage
            mode: MarginMode = "cross" if r.margin_mode == "cross" else "isolated"
            if mode == "cross":
                # Never show an isolated price for a cross trade: with no live
                # session to ask, the honest answer is "not known right now".
                shown = live_liq.get(spec.instrument_id)
                liq = bounded(shown) if shown is not None else None
            else:
                liq = (
                    bounded(
                        liquidation_price(
                            entry=r.avg_entry,
                            leverage=lev,
                            maintenance_margin_fraction=spec.maintenance_margin_fraction,
                            side=side,
                        )
                    )
                    if lev
                    else None
                )
            margin = (
                _ceil_margin(n, r.avg_entry, spec.contract_value, lev, fx) if lev and fx else None
            )
            stop = _opt(r.stop_price)
            # The card's own arithmetic on what is actually held (rule 1: rupees
            # first). The margin mode is not an input: ADR 0007.
            at_stop = (
                int(
                    loss_at_stop_paise(
                        side=side,
                        contracts=n,
                        entry=r.avg_entry,
                        stop=stop,
                        spec=spec,
                        hold_days=_hold_days(r.hold_days),
                        funding_rate=feed.funding_rate(spec.instrument_id) or Decimal(0),
                        fx_rate=fx,
                    )
                )
                if stop is not None and fx
                else None
            )
            target = _opt(r.target_price)
            # "Could make": the same function at the target's price, so both
            # fees, GST and the card's funding come off exactly as they do at
            # the stop. A target is past the entry, so the "loss" is negative.
            at_target = (
                -int(
                    loss_at_stop_paise(
                        side=side,
                        contracts=n,
                        entry=r.avg_entry,
                        stop=target,
                        spec=spec,
                        hold_days=_hold_days(r.hold_days),
                        funding_rate=feed.funding_rate(spec.instrument_id) or Decimal(0),
                        fx_rate=fx,
                    )
                )
                if target is not None and fx
                else None
            )
            to_stop = (
                int(
                    distance_to_stop_paise(
                        side=side, contracts=n, mark=mark[0], stop=stop, spec=spec, fx_rate=fx
                    )
                )
                if stop is not None and mark and fx
                else None
            )
            out.append(
                PositionView(
                    symbol=spec.symbol,
                    display_name=spec.display_name,
                    side=side,
                    contracts=n,
                    average_entry=bounded(r.avg_entry),
                    mark=bounded(mark[0]) if mark else None,
                    mark_age_seconds=_age(now, mark[1]) if mark else None,
                    unrealised_paise=unreal,
                    realised_paise=int(r.realised_paise),
                    leverage=bounded(lev) if lev else None,
                    margin_paise=margin,
                    liquidation_price=liq,
                    margin_mode=mode,
                    stop_price=stop,
                    target_price=target,
                    protected=bool(r.protected),
                    opened_at=r.opened_at,
                    loss_at_stop_paise=at_stop,
                    distance_to_stop_paise=to_stop,
                    gain_at_target_paise=at_target,
                )
            )
        return out

    async def orders(self, user_id: UUID, limit: int) -> list[OrderView]:
        async with self.db.reader(user_id) as conn:
            # Every market, listed or not: an old order still has a name.
            specs = (await load_specs(conn, env=self.env)).specs
            rows = (
                await conn.execute(
                    text(
                        "select client_order_id, instrument_id, role, side, order_type, "
                        "size_contracts, filled_contracts, limit_price, stop_price, state, "
                        "state_reason, created_at from orders where user_id = :u "
                        "order by created_at desc, client_order_id desc limit :n"
                    ),
                    {"u": user_id, "n": limit},
                )
            ).all()
        out: list[OrderView] = []
        for r in rows:
            spec = specs.get(UUID(str(r.instrument_id)))
            out.append(
                OrderView(
                    client_order_id=r.client_order_id,
                    symbol=spec.symbol if spec else "",
                    display_name=spec.display_name if spec else "",
                    role=r.role,
                    side=r.side,
                    order_type=r.order_type,
                    size_contracts=r.size_contracts,
                    filled_contracts=r.filled_contracts,
                    limit_price=_opt(r.limit_price),
                    stop_price=_opt(r.stop_price),
                    state=r.state,
                    state_reason=r.state_reason,
                    created_at=r.created_at,
                )
            )
        return out


# ----------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------
def loss(signed: int) -> Paise:
    return Paise(max(0, -signed))


async def _holidays(conn: AsyncConnection) -> MarketHolidays:
    return await load_holidays(conn)


def _per_trade_paise(limits: Limits) -> int:
    return int(limits.budget_paise) * limits.per_trade_loss_bps // 10_000


def _run_limits(run: RunOwner, account: _Account) -> Limits:
    """The run's signed limits, with leverage never above the account's own cap."""
    return replace(
        run.limits, max_leverage=min(run.limits.max_leverage, account.limits.max_leverage)
    )


def _owner_of(session: _Session, instrument_id: UUID) -> UUID | None:
    result = session.engine.results.get(instrument_id)
    return result.owner_id if result is not None and result.is_open else None


def _age(now: datetime, ts: datetime) -> int:
    return max(0, int((now - ts).total_seconds()))


def _opt(value: Decimal | None) -> Decimal | None:
    return bounded(value) if value is not None else None


def _hold_days(stored: object) -> Decimal:
    """The card's expected hold, or the manual card's default when there is no card."""
    if stored is None:
        return DEFAULT_HOLD_DAYS
    days = Decimal(str(stored))
    return days if days.is_finite() and days >= 0 else DEFAULT_HOLD_DAYS


def _id_day(now: datetime) -> date:
    from fortitude_engine.orders.ids import id_day

    return id_day(now)


def _safe_default_target(entry: Decimal, stop: Decimal, side: str, tick: Decimal) -> Decimal | None:
    if (side == "long" and stop >= entry) or (side == "short" and stop <= entry):
        return None  # build_card will refuse with the wrong-side sentence
    return default_target(entry, stop, side, tick)  # type: ignore[arg-type]


def _body(draft: IntentDraft, figures: Any, ctx: RiskContext, now: datetime) -> dict[str, Any]:
    """The card as stored: every figure a string, bounded (RECONCILE 1c)."""
    return {
        "version": "trade_card.v1",
        "entry": str(figures.entry),
        "stop": str(figures.stop),
        "target": str(figures.target) if figures.target is not None else None,
        "contracts": figures.contracts,
        "leverage": str(figures.leverage),
        "asked_loss_paise": int(draft.max_loss_paise),
        "hold_days": str(draft.hold_days),
        "margin_mode": draft.margin_mode,
        "price_at_build": str(bounded(ctx.mark)) if ctx.mark is not None else None,
        "built_at": now.isoformat(),
        "order_type": draft.order_type,
        "set_price": draft.set_price,
        "marketable": draft.marketable,
    }


def _draft_from_body(
    body: Any, user_id: UUID, spec: InstrumentSpec, side: Literal["long", "short"], card_id: UUID
) -> tuple[IntentDraft, Decimal]:
    data = body if isinstance(body, dict) else json.loads(body)
    draft = IntentDraft(
        user_id=user_id,
        instrument_id=spec.instrument_id,
        side=side,
        # Cards stored before set-price entries carry no key and were market.
        order_type="limit" if data.get("set_price") is True else "market",
        set_price=data.get("set_price") is True,
        entry=Decimal(data["entry"]),
        stop=Decimal(data["stop"]),
        size_contracts=int(data["contracts"]),
        leverage=Decimal(data["leverage"]),
        max_loss_paise=Paise(int(data["asked_loss_paise"])),
        signal_key=f"card:{card_id}",
        trade_card_id=card_id,
        target=Decimal(data["target"]) if data.get("target") else None,
        hold_days=Decimal(data["hold_days"]),
        # Cards stored before margin modes carry no key and were isolated.
        margin_mode="cross" if data.get("margin_mode") == "cross" else "isolated",
    )
    return draft, Decimal(data["price_at_build"])


def _first_code(decision: RiskDecision) -> str | None:
    return decision.codes[0] if decision.codes else None


async def _blocked(
    conn: AsyncConnection, card_id: UUID, decision: Any, reason: str | None
) -> PlaceResult:
    await conn.execute(
        text("update trade_cards set status = 'rejected' where id = :c"), {"c": card_id}
    )
    return PlaceResult(
        card_id,
        False,
        reason or "BLOCKED",
        decision.message or _GENERIC_REJECT,
        None,
        None,
        None,
        False,
        0,
        None,
        decision.results,
    )


#: Shown when a close-all confirmation arrives too late, or twice. The
#: figure on his screen is one we will no longer stand behind, which is
#: exactly what "prices moved" means to him.
_CLOSE_ALL_MOVED: Final = "Prices moved. Check the new result."

#: A preview that priced nothing hands this back instead of a real
#: token, so a blocked result can never look confirmable.
_NO_TOKEN: Final = UUID(int=0)

#: K5: the second half of a close-all must arrive inside this.
CLOSE_ALL_TOKEN_SECONDS: Final = 60


def _rows(value: object) -> list[Any]:
    """A jsonb column that psycopg may hand back as text or as a parsed list."""
    if isinstance(value, str):
        parsed = json.loads(value)
        return list(parsed) if isinstance(parsed, list) else []
    return list(value) if isinstance(value, list) else []


def _pnl_paise(side: str, n: int, entry: Decimal, mark: Decimal, cv: Decimal, fx: Decimal) -> int:
    """Open profit or loss in paise: a loss rounds up in size, a gain rounds down."""
    return int(
        price_move_paise(
            side="long" if side == "long" else "short",
            contracts=n,
            entry=entry,
            mark=mark,
            contract_value=cv,
            fx_rate=fx,
        )
    )


def _ceil_margin(n: int, entry: Decimal, cv: Decimal, lev: Decimal, fx: Decimal) -> int:
    notional = MONEY_CONTEXT.multiply(MONEY_CONTEXT.multiply(entry, cv), Decimal(n))
    usd = MONEY_CONTEXT.divide(notional, lev)
    paise = MONEY_CONTEXT.multiply(MONEY_CONTEXT.multiply(usd, fx), Decimal(PAISE_PER_RUPEE))
    return int(paise.to_integral_value(rounding=ROUND_CEILING))


def _aggregate(bars: list[CandleBar], width: timedelta, count: int) -> list[CandleBar]:
    """Complete buckets only. A partial bucket is dropped, never scaled or padded."""
    secs = int(width.total_seconds())
    buckets: dict[int, list[CandleBar]] = {}
    for b in bars:
        buckets.setdefault(int(b.ts.timestamp()) // secs, []).append(b)
    out: list[CandleBar] = []
    for key in sorted(buckets):
        group = sorted(buckets[key], key=lambda b: b.ts)
        if len(group) != count:
            continue
        out.append(
            CandleBar(
                datetime.fromtimestamp(key * secs, tz=group[0].ts.tzinfo),
                group[0].open,
                max(b.high for b in group),
                min(b.low for b in group),
                group[-1].close,
                sum((b.volume for b in group), Decimal(0)),
            )
        )
    return out


# ----------------------------------------------------------------------
# one position's exits: sentences and the exit fee (S25)
# ----------------------------------------------------------------------
#
# Rule 9: no venue is named. Every refusal of a stop move says the old stop is
# still in place, because that is the thing he needs to know first.

_CLOSE_REFUSED: Final = "The close did not go through. Your stop is still in place."
_STOP_BEING_RESTORED: Final = (
    "Your stop is being put back right now, so it cannot be moved for a moment. Try again shortly."
)
_STOP_MOVE_BLOCKED: Final = "That stop is outside your limits, so it was not moved."
_STOP_PAST_FORCED: Final = (
    "That stop is past the forced close, so it would never be reached. Your stop was not moved."
)
_ENTRY_ALREADY_FILLED: Final = (
    "That order has already filled. It is an open trade now, protected by its stop."
)
_STOP_NOT_MOVED: Final = "That stop price cannot be used. Your stop was not moved."


def _stop_refusal(reason: str | None, long: bool) -> str:
    """The venue's refusal of a stop move, in his words."""
    if reason == "STOP_ON_WRONG_SIDE":
        return (
            "A stop for a buy must be below the price. Your stop was not moved."
            if long
            else "A stop for a sell must be above the price. Your stop was not moved."
        )
    if reason == "NO_MARK":
        return "There is no price right now to check the stop against. Your stop was not moved."
    return _STOP_NOT_MOVED


def _exit_fee_paise(spec: InstrumentSpec, n: int, price: Decimal, fx: Decimal) -> int:
    """The taker fee and its GST on an exit at ``price``, in paise, rounded up."""
    notional = notional_usd(price=price, contract_value=spec.contract_value, contracts=n)
    fee = fee_usd(notional=notional, rate=spec.taker_fee_rate)
    usd = fee + gst_usd(fee)
    paise = MONEY_CONTEXT.multiply(MONEY_CONTEXT.multiply(usd, fx), Decimal(PAISE_PER_RUPEE))
    return int(paise.to_integral_value(rounding=ROUND_CEILING))


_RUN_NOT_RUNNING: Final = "It is paused or switched off, so this trade cannot be placed."
_SIGNAL_GONE: Final = "This trade is no longer on offer. The next signal will show up here."


@dataclass(frozen=True, slots=True)
class RunCard:
    """A card built for a run, with the verdict its route is decided on."""

    card: CardResult
    decision: RiskDecision

    @property
    def card_id(self) -> UUID | None:
        return self.card.card_id


@dataclass
class RunDesk:
    """What the strategy runner may do in one trader's session, and nothing more.

    Every method is the trade service's own build, place or close with the run
    named on it. There is no second way to an order here.
    """

    trades: TradeService
    conn: AsyncConnection
    user_id: UUID
    account: _Account
    session: _Session
    specs: dict[UUID, InstrumentSpec]

    async def price_is_live(self, instrument_id: UUID) -> bool:
        """Can an entry be filled right now? Asked first, so a pause in prices is waited
        out instead of using the signal up on a trade that would be refused (rule 11)."""
        spec = self.specs.get(instrument_id)
        feed = self.session.feed
        mark = feed.mark(instrument_id)
        if (
            spec is None
            or mark is None
            or _age(self.trades.now(), mark[1]) >= PRICE_BLOCK_SECONDS
            or feed.feed_state(spec.symbol) != "live"
        ):
            return False
        await self.trades._read_live_book(self.session, spec)
        book = feed.order_book(instrument_id)
        return book is not None and book.age_seconds(self.trades.now()) <= BOOK_MAX_AGE_SECONDS

    async def build_for_run(self, signal: Any, run: RunOwner) -> RunCard:
        """The card for one signal, at the live price, for the smallest of the limits."""
        spec = self.specs.get(run.instrument_id)
        if spec is None:
            raise TradeRefusal(
                409, "NOT_LISTED", "That market is not available for trading right now."
            )
        risk = min(
            _per_trade_paise(run.limits),
            _per_trade_paise(self.account.limits),
            *([int(signal.risk_paise)] if signal.risk_paise is not None else []),
        )
        card, decision = await self.trades._build(
            self.conn,
            self.user_id,
            spec,
            self.session,
            self.account,
            side=signal.side,
            stop=None,
            risk_paise=risk,
            leverage=None,
            run=run,
            signal_id=UUID(str(signal.id)),
            stop_pct=signal.stop_pct,
            target_pct=signal.target_pct,
        )
        return RunCard(card, decision)

    async def place_for_run(self, card_id: UUID, run: RunOwner) -> PlaceResult:
        """Place a card this run just built, on the mandate he signed."""
        row = (
            await self.conn.execute(
                text(
                    "select side, body, expires_at from trade_cards where id = :c "
                    "and user_id = :u and owner_id = :r and status = 'awaiting_approval' for update"
                ),
                {"c": card_id, "u": self.user_id, "r": run.run_id},
            )
        ).one()
        spec = self.specs[run.instrument_id]
        draft, price_at_build = _draft_from_body(row.body, self.user_id, spec, row.side, card_id)
        return await self.trades._place(
            self.conn,
            self.user_id,
            spec,
            self.session,
            self.account,
            card_id,
            replace(draft, owner_kind="strategy_run", owner_id=run.run_id),
            price_at_build,
            row.expires_at,
            run=run,
            approval="mandate",
        )

    async def close_for_run(self, run: RunOwner) -> int | None:
        """Close this run's own trade, and cancel whatever of its entry still waits.

        Returns the contracts still open (0 when flat), or None when the run has
        no trade here: its stop got there first, or the trader closed it.
        """
        engine = self.session.engine
        await self.trades._advance(self.session)
        for order in engine.open_entries():
            card = engine.cards.get(order.trade_card_id) if order.trade_card_id else None
            if card is not None and card.draft.owner_id == run.run_id:
                await engine.cancel_entry(order.client_order_id, cause="rule")
        await self.trades._advance(self.session)
        if _owner_of(self.session, run.instrument_id) != run.run_id:
            return None
        symbol = engine.specs[run.instrument_id].symbol
        closed = await self.trades._close_held(
            self.conn, self.user_id, self.session, symbol, run=run
        )
        return closed.still_open
