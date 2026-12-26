"""The paper venue: a near-perfect replica, and the only order-side venue.

It fills against the recorded live order book with the venue's own fees, GST,
funding, margin and forced closes. It never reaches the network — there is no
key, no signer and no live venue in this beta (CLAUDE.md, "What Fortitude is").

Three things make it worth trusting rather than merely convenient:

**It never prices a fill at the mid.** A buy takes asks and a sell takes bids,
level by level, at each level's own price, and stops when the depth runs out.

**It is pessimistic where it is unsure.** A resting order fills only when the
opposite best price crosses it, the stop wins a same-tick race with the target,
and the remainder of a market order that ran out of depth is cancelled rather
than quietly carried.

**Every rule has a name and a source.** :mod:`fortitude_engine.paper.behaviour`
holds them, and the ones not checked against a published venue page carry
``confirm=True`` and appear in the fidelity report.

Margin is a derived reservation rather than a pair of ledger rows. The spec's
``paper_ledger`` sketch has ``margin_lock`` and ``margin_release`` kinds, but a
ledger that mixes cash with reservations cannot also satisfy "balance is the sum
of the ledger". Here the ledger is cash only — deposit, fee, gst, pnl, funding,
reset — and :meth:`PaperVenue.wallet` derives locked margin from the open
positions and the live orders. See ``docs/schema-requests/module-2.md``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import ROUND_CEILING, ROUND_DOWN, Decimal
from typing import ClassVar, Final, Literal
from uuid import UUID

from fortitude_core.money import MONEY_CONTEXT, PAISE_PER_RUPEE, Paise, add
from fortitude_engine.contracts import (
    CROSS_RESERVE_BPS,
    DEFAULT_MARGIN_MODE,
    InstrumentSpec,
    MarginMode,
    backing_ratio,
    cross_backing_paise,
    fee_usd,
    gst_usd,
    initial_margin_usd,
    is_on_tick,
    liquidation_price,
    notional_usd,
    round_to_tick,
    usd_to_paise,
)
from fortitude_engine.paper.behaviour import (
    BOOK_MAX_AGE_SECONDS,
    EXIT_BOOK_MAX_AGE_SECONDS,
    EXIT_FALLBACK_SLIPPAGE_BPS,
    FILL_LATENCY_MS,
    MAX_LEVERAGE,
)
from fortitude_engine.paper.book import BookFill, OrderBookSnapshot, walk
from fortitude_engine.venues import (
    AccountEvent,
    BracketRequest,
    CancelAck,
    EditBracketRequest,
    Liquidity,
    OrderRequest,
    RejectCode,
    Side,
    VenueFill,
    VenueName,
    VenueOrder,
    VenueOrderAck,
    VenueOrderState,
    VenuePosition,
    WalletSnapshot,
)

__all__ = ["FundingCharge", "LedgerRow", "PaperVenue", "open_account"]

_ZERO: Final = Decimal(0)

LedgerKind = Literal["deposit", "fee", "gst", "pnl", "funding", "reset"]


@dataclass(frozen=True, slots=True)
class LedgerRow:
    """One signed paise movement with a reason. Balance is the sum of these."""

    kind: LedgerKind
    amount_paise: Paise
    at: datetime
    client_order_id: str | None = None
    venue_fill_id: str | None = None


@dataclass(frozen=True, slots=True)
class FundingCharge:
    """One settlement. Negative means he paid."""

    instrument_id: UUID
    interval_end: datetime
    rate: Decimal
    notional_usd: Decimal
    amount_paise: Paise


@dataclass
class _Order:
    """The venue's own mutable order record."""

    req: OrderRequest
    venue_order_id: str
    state: VenueOrderState
    size_contracts: int
    filled_contracts: int = 0
    reason: RejectCode | None = None
    limit_price: Decimal | None = None
    triggered: bool = False
    created_at: datetime = datetime(1970, 1, 1, tzinfo=UTC)

    def to_public(self) -> VenueOrder:
        return VenueOrder(
            client_order_id=self.req.client_order_id,
            venue_order_id=self.venue_order_id,
            instrument_id=self.req.instrument_id,
            side=self.req.side,
            role=self.req.role,
            order_type=self.req.order_type,
            size_contracts=self.size_contracts,
            filled_contracts=self.filled_contracts,
            state=self.state,
            limit_price=self.limit_price,
            stop_price=self.req.stop_price,
            reduce_only=self.req.reduce_only,
            leverage=self.req.leverage,
            reason=self.reason,
            margin_mode=self.req.margin_mode,
        )


@dataclass
class _Position:
    instrument_id: UUID
    size_contracts: int  # signed; negative is short
    avg_entry: Decimal
    leverage: Decimal
    opened_at: datetime
    margin_mode: MarginMode = DEFAULT_MARGIN_MODE


@dataclass
class _Bracket:
    entry_cid: str
    stop: OrderRequest
    target: OrderRequest | None
    activated: bool = False


class PaperVenue:
    """One paper account at one venue. Bound to a user, like a connection.

    ``feed`` is Module 1's market data, narrowed to what the venue needs: the
    latest recorded book, the mark with its timestamp, the settled funding rate
    and the one FX figure. In tests it is
    :class:`fortitude_engine.testing.FakeFeed`; CI never calls the network.
    """

    #: RECONCILE item 2's last line, closed. This was ``ClassVar[str] = "paper"``
    #: because ``VenueName`` had only ``DELTA_INDIA``, so the one venue that
    #: actually fills an order could not name itself in the type the seam
    #: declares. ``VenueName`` is a ``StrEnum``, so this still compares equal to
    #: ``"paper"`` and every existing caller and `orders.env` value is unchanged.
    venue: ClassVar[VenueName] = VenueName.PAPER

    def __init__(
        self,
        *,
        user_id: UUID,
        feed: object,
        clock: object,
        specs: Mapping[UUID, InstrumentSpec],
        cross_reserve_bps: int = CROSS_RESERVE_BPS,
    ) -> None:
        self.user_id = user_id
        self._cross_reserve_bps = cross_reserve_bps
        self.feed = feed
        self.clock = clock
        self._specs = dict(specs)

        self._orders: dict[str, _Order] = {}
        self._positions: dict[UUID, _Position] = {}
        self._fills: list[VenueFill] = []
        self._ledger: list[LedgerRow] = []
        self._funding: list[FundingCharge] = []
        self._events: list[AccountEvent] = []
        self._oco: dict[str, set[str]] = {}
        self._brackets: dict[str, _Bracket] = {}
        self._leverage: dict[UUID, Decimal] = {}
        self._seq = 0
        self._last_fx: Decimal | None = None
        self._funding_cursor: datetime | None = None

    # ------------------------------------------------------------------
    # account
    # ------------------------------------------------------------------
    def open_account(self, amount_paise: Paise) -> None:
        """Module 3 calls this at sign-up (Rs 25,000 default)."""
        if int(amount_paise) < 0:
            raise ValueError(
                f"a paper account's opening balance cannot be negative: {amount_paise}"
            )
        now = self._now()
        self._ledger.append(LedgerRow(kind="deposit", amount_paise=amount_paise, at=now))
        self._funding_cursor = now

    def restore_ledger(self, rows: Sequence[LedgerRow]) -> None:
        """Rebuild the wallet from ``paper_ledger`` after a restart.

        Cash only: open positions and resting orders are **not** restored, so a
        caller must refuse new entries while the database shows exposure this
        venue does not know about. Funding settles from now on, not for the gap.
        """
        if self._ledger or self._positions or self._orders:
            raise ValueError("a venue that has already traded cannot be restored over")
        self._ledger = list(rows)
        self._funding_cursor = self._now()

    def restore_funding_cursor(self, settled_through: datetime) -> None:
        """Pick funding up from the last instant already charged, not from now.

        ``restore_ledger`` starts the cursor at "now", which silently forgives
        every funding boundary that passed while the engine was down. Boundaries
        are on a fixed UTC grid and a charge is stamped at its boundary, so
        resuming from the latest stamped time charges exactly the boundaries
        that were missed and none twice.
        """
        self._funding_cursor = settled_through

    def restore_sequence(self, floor: int) -> None:
        """Never hand out a venue id at or below one already stored."""
        self._seq = max(self._seq, floor)

    def restore_position(
        self,
        *,
        instrument_id: UUID,
        size_contracts: int,
        avg_entry: Decimal,
        leverage: Decimal,
        opened_at: datetime,
        margin_mode: MarginMode,
    ) -> None:
        """Put back a position the database says is open (restart recovery).

        Writes nothing to the ledger: the fees and the margin it cost were
        recorded when it opened. Signed size, like :class:`_Position`.
        """
        if size_contracts == 0:
            raise ValueError("a restored position cannot be flat")
        if instrument_id in self._positions:
            raise ValueError(f"{instrument_id} already has a position in this venue")
        self._positions[instrument_id] = _Position(
            instrument_id=instrument_id,
            size_contracts=size_contracts,
            avg_entry=avg_entry,
            leverage=leverage,
            opened_at=opened_at,
            margin_mode=margin_mode,
        )

    def restore_order(
        self,
        req: OrderRequest,
        *,
        venue_order_id: str,
        state: VenueOrderState,
        size_contracts: int,
        filled_contracts: int,
        created_at: datetime,
    ) -> None:
        """Put back an order exactly as stored, without validating or filling it.

        A stop that was resting stays resting; the next :meth:`poll` compares
        its trigger with the first fresh mark, which is how a stop that should
        have fired during the downtime fires on the gap (D7).
        """
        if req.client_order_id in self._orders:
            raise ValueError(f"{req.client_order_id} is already in this venue")
        self._orders[req.client_order_id] = _Order(
            req=req,
            venue_order_id=venue_order_id,
            state=state,
            size_contracts=size_contracts,
            filled_contracts=filled_contracts,
            limit_price=req.limit_price,
            created_at=created_at,
        )

    def restore_bracket(
        self, *, entry_cid: str, stop: OrderRequest, target: OrderRequest | None
    ) -> None:
        """Re-link an activated bracket: stop and target cancel each other (OCO)."""
        self._brackets[entry_cid] = _Bracket(
            entry_cid=entry_cid, stop=stop, target=target, activated=True
        )
        live = [
            cid
            for cid in (stop.client_order_id, target.client_order_id if target else None)
            if cid is not None
            and cid in self._orders
            and self._orders[cid].state in ("accepted", "resting", "partly_filled")
        ]
        for cid in live:
            self._oco[cid] = {other for other in live if other != cid}

    def reset_account(self, amount_paise: Paise) -> None:
        """Module 3's reset: close everything at mark, then a fresh balance."""
        for instrument_id in list(self._positions):
            self._close_at_mark(instrument_id)
        current = self.ledger_sum()
        self._ledger.append(
            LedgerRow(
                kind="reset", amount_paise=Paise(int(amount_paise) - int(current)), at=self._now()
            )
        )

    # ------------------------------------------------------------------
    # the Venue protocol
    # ------------------------------------------------------------------
    async def set_leverage(self, instrument_id: UUID, leverage: Decimal) -> None:
        """O1: leverage is set explicitly on every order, and 5x is the ceiling."""
        if leverage > MAX_LEVERAGE or leverage < 1:
            raise ValueError(
                f"leverage {leverage} is outside 1..{MAX_LEVERAGE} (R6); the venue "
                "refuses it as well as the database"
            )
        self._leverage[instrument_id] = leverage

    async def place_order(self, req: OrderRequest) -> VenueOrderAck:
        """Validate, accept or reject, and fill whatever the book gives now."""
        existing = self._orders.get(req.client_order_id)
        if existing is not None:
            # R12. Re-sending the same Fortitude id never creates a second order.
            return VenueOrderAck(
                client_order_id=req.client_order_id,
                accepted=False,
                venue_order_id=existing.venue_order_id,
                reason="DUPLICATE_CLIENT_ORDER_ID",
            )

        reject = self._validate(req)
        if reject is not None:
            self._emit("venue.order_rejected", order=req.client_order_id, code=reject)
            return VenueOrderAck(client_order_id=req.client_order_id, accepted=False, reason=reject)

        size = self._effective_size(req)
        order = _Order(
            req=req,
            venue_order_id=self._next_venue_id(),
            state="accepted",
            size_contracts=size,
            limit_price=req.limit_price,
            created_at=self._now(),
        )
        self._orders[req.client_order_id] = order
        self._emit("venue.order_accepted", order=req.client_order_id, size=size)

        self._activate(order)
        return VenueOrderAck(
            client_order_id=req.client_order_id,
            accepted=True,
            venue_order_id=order.venue_order_id,
        )

    async def place_bracket(self, req: BracketRequest) -> VenueOrderAck:
        """Entry, stop and target as one request.

        R5 and the PRD's flow step 5: the stop is validated **before** the entry
        is placed, so a stop that cannot be set means no entry ever rests. There
        is no code path from here to an unprotected position.
        """
        stop_reject = self._validate(req.stop, assume_position_side=req.entry.side)
        if stop_reject is not None:
            self._emit("venue.order_rejected", order=req.stop.client_order_id, code=stop_reject)
            return VenueOrderAck(
                client_order_id=req.entry.client_order_id,
                accepted=False,
                reason=stop_reject,
            )
        if req.target is not None:
            target_reject = self._validate(req.target, assume_position_side=req.entry.side)
            if target_reject is not None:
                self._emit(
                    "venue.order_rejected",
                    order=req.target.client_order_id,
                    code=target_reject,
                )
                return VenueOrderAck(
                    client_order_id=req.entry.client_order_id,
                    accepted=False,
                    reason=target_reject,
                )

        self._brackets[req.entry.client_order_id] = _Bracket(
            entry_cid=req.entry.client_order_id, stop=req.stop, target=req.target
        )
        ack = await self.place_order(req.entry)
        if not ack.accepted:
            self._brackets.pop(req.entry.client_order_id, None)
            return ack

        # The entry may already have filled inside place_order, which activates
        # the children; if it only rests, they wait.
        return ack

    async def edit_bracket(self, req: EditBracketRequest) -> VenueOrderAck:
        """Resize the children to the quantity the entry actually filled, or move the stop.

        A move amends the resting stop in place. It is validated exactly as a
        new stop would be (on tick, on the right side of the mark), and a
        refusal changes nothing, so the old stop keeps protecting the position.
        The mark's age is deliberately not a reason to refuse: moving a stop is
        an exit-side change, and rule 11 never blocks one.
        """
        bracket = self._brackets.get(req.entry_client_order_id)
        if req.stop_price is not None:
            return self._move_stop(req, bracket)
        if bracket is None:
            return VenueOrderAck(
                client_order_id=req.entry_client_order_id, accepted=False, reason="NOT_FOUND"
            )
        self._resize(bracket.stop.client_order_id, req.stop_size_contracts)
        if bracket.target is not None and req.target_size_contracts is not None:
            self._resize(bracket.target.client_order_id, req.target_size_contracts)
        return VenueOrderAck(client_order_id=req.entry_client_order_id, accepted=True)

    def _move_stop(self, req: EditBracketRequest, bracket: _Bracket | None) -> VenueOrderAck:
        assert req.stop_price is not None
        cid = req.stop_client_order_id or (bracket.stop.client_order_id if bracket else None)
        order = self._orders.get(cid) if cid else None
        if order is None or cid is None:
            return VenueOrderAck(
                client_order_id=req.entry_client_order_id, accepted=False, reason="NOT_FOUND"
            )
        if order.state not in ("accepted", "resting") or order.req.role not in (
            "stop",
            "protective_stop",
        ):
            return VenueOrderAck(client_order_id=cid, accepted=False, reason="ALREADY_TERMINAL")
        spec = self._specs.get(order.req.instrument_id)
        if spec is None:
            return VenueOrderAck(client_order_id=cid, accepted=False, reason="UNKNOWN_INSTRUMENT")
        if not is_on_tick(req.stop_price, tick=spec.tick_size):
            return VenueOrderAck(client_order_id=cid, accepted=False, reason="BAD_TICK")
        moved = replace(order.req, stop_price=req.stop_price)
        mark = self._mark(order.req.instrument_id)
        if mark is None:
            return VenueOrderAck(client_order_id=cid, accepted=False, reason="NO_MARK")
        if not self._stop_is_on_the_right_side(moved, mark[0]):
            return VenueOrderAck(client_order_id=cid, accepted=False, reason="STOP_ON_WRONG_SIDE")
        order.req = moved
        if bracket is not None and bracket.stop.client_order_id == cid:
            bracket.stop = moved
        self._emit("venue.order_amended", order=cid, stop_price=str(req.stop_price))
        return VenueOrderAck(
            client_order_id=cid, accepted=True, venue_order_id=order.venue_order_id
        )

    async def cancel_order(self, client_order_id: str) -> CancelAck:
        """R13: a cancel is never blocked, by anything."""
        order = self._orders.get(client_order_id)
        if order is None:
            return CancelAck(client_order_id=client_order_id, cancelled=False, reason="NOT_FOUND")
        if order.state in ("filled", "cancelled", "rejected"):
            return CancelAck(
                client_order_id=client_order_id, cancelled=False, reason="ALREADY_TERMINAL"
            )
        self._cancel(order, reason=None)
        return CancelAck(client_order_id=client_order_id, cancelled=True)

    async def get_order_by_client_id(self, client_order_id: str) -> VenueOrder | None:
        order = self._orders.get(client_order_id)
        return order.to_public() if order else None

    async def open_orders(self) -> list[VenueOrder]:
        return [o.to_public() for o in self._orders.values() if o.to_public().is_open]

    async def positions(self) -> list[VenuePosition]:
        return [self._public_position(p) for p in self._positions.values() if p.size_contracts]

    async def wallet(self) -> WalletSnapshot:
        balance = self.ledger_sum()
        locked = self._locked_margin_paise()
        unrealised = self._unrealised_paise()
        equity = add(balance, unrealised)
        return WalletSnapshot(
            balance_paise=balance,
            equity_paise=equity,
            locked_margin_paise=locked,
            free_paise=Paise(int(equity) - int(locked)),
        )

    async def fills_since(self, since: datetime) -> list[VenueFill]:
        return [fill for fill in self._fills if fill.ts >= since]

    async def events(self) -> AsyncIterator[AccountEvent]:
        """Drain the queued events.

        The real account stream is long-lived; this one ends when the queue is
        empty, which is what a virtual clock needs it to do.
        """
        for event in self.drain_events():
            yield event

    # ------------------------------------------------------------------
    # extras the engine, reconciler and tests use
    # ------------------------------------------------------------------
    def all_orders(self) -> list[VenueOrder]:
        return [order.to_public() for order in self._orders.values()]

    def ledger(self) -> list[LedgerRow]:
        return list(self._ledger)

    def ledger_sum(self) -> Paise:
        """Balance is the sum of the ledger, by construction."""
        return Paise(sum(int(row.amount_paise) for row in self._ledger))

    def funding_charges(self) -> list[FundingCharge]:
        return list(self._funding)

    def drain_events(self) -> list[AccountEvent]:
        out = list(self._events)
        self._events.clear()
        return out

    async def poll(self) -> None:
        """One venue tick: funding, stop triggers, liquidation, resting crosses.

        Called by the engine on every mark tick and by the reconciler every
        10 s. After downtime the first call compares every stop and liquidation
        price with the first fresh prices, which is exactly a gap (D7).
        """
        self._settle_funding()
        for instrument_id in list(self._specs):
            self._check_stops(instrument_id)
            self._check_liquidation(instrument_id)
            self._check_resting(instrument_id)

    # ------------------------------------------------------------------
    # validation
    # ------------------------------------------------------------------
    def _validate(
        self, req: OrderRequest, *, assume_position_side: Side | None = None
    ) -> RejectCode | None:
        spec = self._specs.get(req.instrument_id)
        if spec is None:
            return "UNKNOWN_INSTRUMENT"

        if req.leverage > MAX_LEVERAGE or req.leverage > spec.max_leverage_venue:
            return "LEVERAGE_ABOVE_CAP"
        if req.leverage < 1:
            return "LEVERAGE_ABOVE_CAP"

        if req.size_contracts < spec.min_size_contracts:
            return "BELOW_MIN_SIZE"
        if req.size_contracts % spec.min_size_contracts:
            return "BAD_SIZE"

        for price in (req.limit_price, req.stop_price):
            if price is not None and not is_on_tick(price, tick=spec.tick_size):
                return "BAD_TICK"

        fx = self._fx()
        if fx is None and not req.is_exit:
            return "NO_FX"

        if req.order_type in ("stop_market", "stop_limit"):
            if req.stop_price is None:
                return "BAD_TICK"
            mark = self._mark(req.instrument_id)
            if mark is None:
                return "NO_MARK"
            if not self._stop_is_on_the_right_side(req, mark[0]):
                return "STOP_ON_WRONG_SIDE"

        if req.reduce_only:
            clipped = self._clip_to_position(req, assume_position_side=assume_position_side)
            if clipped == 0:
                return "REDUCE_ONLY_NO_POSITION"

        book = self._book(req.instrument_id)
        marketable = self._is_marketable(req, book)

        # Rule 11: a market close (an exit, or any reduce-only market order) is
        # never refused for want of a book. No book, an old one or an empty side
        # all fall through to _activate, which fills it at the mark less
        # EXIT_FALLBACK_SLIPPAGE_BPS (review R5).
        if marketable and not self._is_market_close(req):
            if book is None:
                return "STALE_BOOK"
            # R13: an exit fills against the last book we have. Refusing to
            # close a position because the feed is a few seconds behind is the
            # one failure mode worse than a slightly stale price.
            if not req.is_exit and book.age_seconds(self._now()) > BOOK_MAX_AGE_SECONDS:
                return "STALE_BOOK"
            if book.is_empty(req.side):
                return "NO_LIQUIDITY"
            if req.post_only:
                return "POST_ONLY_WOULD_CROSS"
            if req.time_in_force == "fok":
                fills = walk(book, side=req.side, size=req.size_contracts, limit=req.limit_price)
                if sum(f.size for f in fills) < req.size_contracts:
                    return "FOK_NOT_FILLABLE"

        if not req.is_exit and not req.reduce_only and self._margin_short(req, spec):
            return "INSUFFICIENT_MARGIN"

        return None

    def _stop_is_on_the_right_side(self, req: OrderRequest, mark: Decimal) -> bool:
        """A long's sell stop sits below the mark; a short's buy stop above it."""
        assert req.stop_price is not None
        if req.side == "short":
            return req.stop_price <= mark
        return req.stop_price >= mark

    def _is_marketable(self, req: OrderRequest, book: OrderBookSnapshot | None) -> bool:
        if req.order_type in ("stop_market", "stop_limit"):
            return False
        if req.order_type == "market":
            return True
        if book is None or req.limit_price is None:
            return False
        if req.side == "long":
            return book.best_ask is not None and req.limit_price >= book.best_ask
        return book.best_bid is not None and req.limit_price <= book.best_bid

    def _margin_short(self, req: OrderRequest, spec: InstrumentSpec) -> bool:
        reference = self._reference_price(req)
        if reference is None:
            return False
        notional = notional_usd(
            price=reference, contract_value=spec.contract_value, contracts=req.size_contracts
        )
        margin = initial_margin_usd(notional=notional, leverage=req.leverage)
        reserve = fee_usd(notional=notional, rate=spec.taker_fee_rate)
        reserve = reserve + gst_usd(reserve)
        fx = self._fx()
        if fx is None:
            return False
        needed = usd_to_paise(margin + reserve, fx_rate=fx)
        available = int(self.ledger_sum()) - int(self._locked_margin_paise())
        return int(needed) > available

    def _reference_price(self, req: OrderRequest) -> Decimal | None:
        if req.limit_price is not None:
            return req.limit_price
        if req.stop_price is not None:
            return req.stop_price
        book = self._book(req.instrument_id)
        if book is not None:
            best = book.best_ask if req.side == "long" else book.best_bid
            if best is not None:
                return best
        mark = self._mark(req.instrument_id)
        return mark[0] if mark else None

    # ------------------------------------------------------------------
    # matching
    # ------------------------------------------------------------------
    def _effective_size(self, req: OrderRequest) -> int:
        if req.reduce_only:
            return self._clip_to_position(req)
        return req.size_contracts

    def _clip_to_position(
        self, req: OrderRequest, *, assume_position_side: Side | None = None
    ) -> int:
        """A reduce-only order is clipped to the open position, never grows it."""
        position = self._positions.get(req.instrument_id)
        held = position.size_contracts if position else 0
        if held == 0 and assume_position_side is not None:
            # Validating a bracket's children before the entry has filled: the
            # position does not exist yet, so trust the entry's side.
            held = 1 if assume_position_side == "long" else -1
            return req.size_contracts if self._reduces(req.side, held) else 0
        if held == 0 or not self._reduces(req.side, held):
            return 0
        return min(req.size_contracts, abs(held))

    @staticmethod
    def _reduces(side: Side, held: int) -> bool:
        return (side == "short" and held > 0) or (side == "long" and held < 0)

    def _activate(self, order: _Order) -> None:
        """Fill the marketable part now; rest, or cancel, the remainder."""
        req = order.req
        if req.order_type in ("stop_market", "stop_limit"):
            order.state = "resting"
            return

        book = self._book(req.instrument_id)
        if self._is_market_close(req) and not self._book_can_price_exit(book, req.side):
            # Review R5: a close is never refused (rule 11), and it is not
            # priced on depth too old to believe either.
            self._fill_at_the_mark(order)
            return
        if book is None:
            order.state = "resting"
            return

        if self._is_marketable(req, book):
            fills = walk(book, side=req.side, size=order.size_contracts, limit=req.limit_price)
            self._apply_fills(order, fills, liquidity="taker")
            remaining = order.size_contracts - order.filled_contracts
            if remaining > 0:
                if req.order_type == "market":
                    self._cancel(order, reason="DEPTH_EXHAUSTED")
                elif req.time_in_force == "ioc":
                    self._cancel(order, reason=None)
                else:
                    order.state = "partly_filled" if order.filled_contracts else "resting"
            else:
                order.state = "filled"
                self._on_terminal_fill(order)
        elif req.time_in_force == "ioc":
            self._cancel(order, reason=None)
        else:
            order.state = "resting"

    def _check_stops(self, instrument_id: UUID) -> None:
        """Mark crossed the trigger: the stop becomes a market or a limit order.

        Stops are swept before targets and before resting entries, which is how
        "the stop wins when both would fire in one tick" is true rather than
        merely intended (spec, Paper venue 3, Discuss 2).
        """
        mark = self._mark(instrument_id)
        if mark is None:
            return
        for order in list(self._orders.values()):
            req = order.req
            if req.instrument_id != instrument_id:
                continue
            if order.triggered:
                # A market stop that fired but could not finish (no book yet, or
                # the book ran out of depth) is retried on every poll. Left alone
                # it stayed "triggered" and unfilled for good, which is a stop
                # that fired and still did not close the position.
                if (
                    req.order_type == "stop_market"
                    and order.state in ("resting", "partly_filled")
                    and order.filled_contracts < order.size_contracts
                ):
                    self._fill_into_the_book(order, limit=None)
                continue
            if order.state != "resting" or req.order_type not in ("stop_market", "stop_limit"):
                continue
            if req.stop_price is None:
                continue
            fired = mark[0] <= req.stop_price if req.side == "short" else mark[0] >= req.stop_price
            if not fired:
                continue
            order.triggered = True
            self._emit("venue.stop_triggered", order=req.client_order_id, mark=str(mark[0]))
            if req.order_type == "stop_limit":
                order.limit_price = req.limit_price
                continue
            self._fill_into_the_book(order, limit=None)

    def _check_resting(self, instrument_id: UUID) -> None:
        """A resting order fills only when the opposite best price crosses it."""
        book = self._book(instrument_id)
        if book is None:
            return
        # Review R5: a resting limit (a target, or an entry) crosses only on a
        # book young enough to believe. Waiting is not refusing: nothing here is
        # a stop, and the stop itself never waits (see _fill_into_the_book).
        fresh = self._book_is_fresh_for_exit(book)
        for order in list(self._orders.values()):
            req = order.req
            if req.instrument_id != instrument_id:
                continue
            if order.state not in ("resting", "partly_filled"):
                continue
            if order.limit_price is None:
                continue
            if req.order_type in ("stop_market", "stop_limit") and not order.triggered:
                continue
            if not fresh and not order.triggered:
                continue
            opposite = book.best_ask if req.side == "long" else book.best_bid
            if opposite is None:
                continue
            crosses = (req.side == "long" and opposite <= order.limit_price) or (
                req.side == "short" and opposite >= order.limit_price
            )
            if not crosses:
                continue
            # Fills at its own price, for the displayed crossing size only.
            available = sum(level.size for level in book.levels(req.side))
            remaining = order.size_contracts - order.filled_contracts
            take = min(remaining, available)
            if take <= 0:
                continue

            liquidity: Liquidity = "taker" if order.triggered else "maker"
            self._apply_fills(
                order, [BookFill(price=order.limit_price, size=take)], liquidity=liquidity
            )
            if order.filled_contracts >= order.size_contracts:
                order.state = "filled"
                self._on_terminal_fill(order)
            else:
                order.state = "partly_filled"

    def _fill_into_the_book(self, order: _Order, *, limit: Decimal | None) -> None:
        book = self._book(order.req.instrument_id)
        if (
            limit is None
            and order.req.is_exit
            and not self._book_can_price_exit(book, order.req.side)
        ):
            # Review R5: a fired stop on a missing or old book used to wait (no
            # book) or walk depth up to any age (old book). Neither is right for
            # the one order that must close the position: it fills now, at the
            # mark less a slippage that never prices it better than a book would.
            self._fill_at_the_mark(order)
            return
        if book is None:
            return
        remaining = order.size_contracts - order.filled_contracts
        fills = walk(book, side=order.req.side, size=remaining, limit=limit)
        self._apply_fills(order, fills, liquidity="taker")
        if order.filled_contracts >= order.size_contracts:
            order.state = "filled"
            self._on_terminal_fill(order)
        elif order.filled_contracts:
            order.state = "partly_filled"

    def _book_is_fresh_for_exit(self, book: OrderBookSnapshot | None) -> bool:
        """Is this book young enough to price an exit on (review R5)?"""
        return book is not None and book.age_seconds(self._now()) <= EXIT_BOOK_MAX_AGE_SECONDS

    def _book_can_price_exit(self, book: OrderBookSnapshot | None, side: Side) -> bool:
        """Fresh enough, and with something on the side the exit takes."""
        return self._book_is_fresh_for_exit(book) and book is not None and not book.is_empty(side)

    @staticmethod
    def _is_market_close(req: OrderRequest) -> bool:
        """A market order that only reduces: never refused for want of a book (rule 11)."""
        return req.order_type == "market" and (req.is_exit or req.reduce_only)

    def _fill_at_the_mark(self, order: _Order) -> None:
        """Fill what is left of a market exit at the mark, less slippage, against him.

        The fallback when no book is fresh enough (review R5). It never refuses:
        with no mark either there is nothing to price on, the order rests, and a
        fired stop is retried on the next poll (``_check_stops``).
        """
        mark = self._mark(order.req.instrument_id)
        remaining = order.size_contracts - order.filled_contracts
        if mark is None or remaining <= 0:
            if order.state == "accepted":
                order.state = "resting"
            return
        slip = Decimal(EXIT_FALLBACK_SLIPPAGE_BPS) / Decimal(10_000)
        factor = (1 + slip) if order.req.side == "long" else (1 - slip)
        # Rounded to a tick away from him: a buy up, a sell down.
        price = round_to_tick(
            MONEY_CONTEXT.multiply(mark[0], factor),
            tick=self._specs[order.req.instrument_id].tick_size,
            side="short" if order.req.side == "long" else "long",
        )
        self._emit(
            "venue.exit_filled_at_mark",
            order=order.req.client_order_id,
            mark=str(mark[0]),
            price=str(price),
        )
        self._apply_fills(order, [BookFill(price=price, size=remaining)], liquidity="taker")
        if order.filled_contracts >= order.size_contracts:
            order.state = "filled"
            self._on_terminal_fill(order)
        elif order.filled_contracts:
            order.state = "partly_filled"
        elif order.state == "accepted":
            order.state = "resting"

    def _apply_fills(
        self,
        order: _Order,
        fills: Sequence[BookFill],
        *,
        liquidity: Liquidity,
    ) -> None:
        spec = self._specs[order.req.instrument_id]
        fx = self._fx()
        if fx is None:
            return
        at = self._now() + timedelta(milliseconds=FILL_LATENCY_MS)

        for raw in fills:
            price: Decimal = raw.price
            size: int = raw.size
            notional = notional_usd(price=price, contract_value=spec.contract_value, contracts=size)
            rate = (
                _ZERO
                if liquidity == "forced"
                else spec.fee_rate("maker" if liquidity == "maker" else "taker")
            )
            fee = fee_usd(notional=notional, rate=rate)
            gst = gst_usd(fee)
            fee_paise = usd_to_paise(fee, fx_rate=fx)
            gst_paise = usd_to_paise(gst, fx_rate=fx)

            fill = VenueFill(
                venue_fill_id=self._next_venue_id(prefix="fill"),
                client_order_id=order.req.client_order_id,
                instrument_id=order.req.instrument_id,
                price=price,
                size_contracts=size,
                fee_usd=fee,
                fee_paise=fee_paise,
                gst_paise=gst_paise,
                liquidity=liquidity,
                fx_rate=fx,
                ts=at,
            )
            self._fills.append(fill)
            order.filled_contracts += size

            if int(fee_paise):
                self._ledger.append(
                    LedgerRow(
                        kind="fee",
                        amount_paise=Paise(-int(fee_paise)),
                        at=at,
                        client_order_id=order.req.client_order_id,
                        venue_fill_id=fill.venue_fill_id,
                    )
                )
            if int(gst_paise):
                self._ledger.append(
                    LedgerRow(
                        kind="gst",
                        amount_paise=Paise(-int(gst_paise)),
                        at=at,
                        client_order_id=order.req.client_order_id,
                        venue_fill_id=fill.venue_fill_id,
                    )
                )

            self._apply_to_position(order, fill, spec, fx)
            self._emit(
                "venue.fill",
                order=order.req.client_order_id,
                price=str(price),
                size=size,
                liquidity=liquidity,
            )

        # O3, step 5: a partial fill resizes the stop and target at each step,
        # so the position is protected for what actually filled and no more.
        bracket = self._brackets.get(order.req.client_order_id)
        if bracket is not None:
            self._activate_children(bracket, filled=order.filled_contracts)

    def _apply_to_position(
        self, order: _Order, fill: VenueFill, spec: InstrumentSpec, fx: Decimal
    ) -> None:
        delta = fill.size_contracts if order.req.side == "long" else -fill.size_contracts
        position = self._positions.get(fill.instrument_id)

        if position is None or position.size_contracts == 0:
            self._positions[fill.instrument_id] = _Position(
                instrument_id=fill.instrument_id,
                size_contracts=delta,
                avg_entry=fill.price,
                leverage=order.req.leverage,
                opened_at=fill.ts,
                margin_mode=order.req.margin_mode,
            )
            return

        held = position.size_contracts
        if (held > 0) == (delta > 0):
            total = abs(held) + abs(delta)
            position.avg_entry = MONEY_CONTEXT.divide(
                MONEY_CONTEXT.multiply(position.avg_entry, Decimal(abs(held)))
                + MONEY_CONTEXT.multiply(fill.price, Decimal(abs(delta))),
                Decimal(total),
            )
            position.size_contracts = held + delta
            return

        closing = min(abs(held), abs(delta))
        direction = Decimal(1) if held > 0 else Decimal(-1)
        pnl_usd = MONEY_CONTEXT.multiply(
            (fill.price - position.avg_entry) * direction,
            MONEY_CONTEXT.multiply(spec.contract_value, Decimal(closing)),
        )
        self._credit_pnl(pnl_usd, fx=fx, at=fill.ts, client_order_id=order.req.client_order_id)

        remainder = abs(delta) - closing
        position.size_contracts = held + delta
        if position.size_contracts == 0:
            del self._positions[fill.instrument_id]
        elif remainder:
            position.avg_entry = fill.price
            position.leverage = order.req.leverage
            position.margin_mode = order.req.margin_mode
            position.opened_at = fill.ts

    def _credit_pnl(
        self,
        pnl_usd: Decimal,
        *,
        fx: Decimal,
        at: datetime,
        client_order_id: str | None,
        kind: LedgerKind = "pnl",
    ) -> None:
        paise = usd_to_paise(pnl_usd, fx_rate=fx)
        if int(paise):
            self._ledger.append(
                LedgerRow(kind=kind, amount_paise=paise, at=at, client_order_id=client_order_id)
            )

    def _on_terminal_fill(self, order: _Order) -> None:
        """Cancel the sibling of an exit: filling one ends the other (OCO)."""
        for sibling in self._oco.get(order.req.client_order_id, set()):
            other = self._orders.get(sibling)
            if other is not None and other.state in ("accepted", "resting", "partly_filled"):
                self._cancel(other, reason=None)

    def _activate_children(self, bracket: _Bracket, *, filled: int) -> None:
        """Stop and target go live sized to what the entry filled."""
        if filled <= 0:
            return
        if bracket.activated:
            self._resize(bracket.stop.client_order_id, filled)
            if bracket.target is not None:
                self._resize(bracket.target.client_order_id, filled)
            return

        bracket.activated = True
        children = [bracket.stop] + ([bracket.target] if bracket.target else [])
        placed: list[str] = []
        for child in children:
            reject = self._validate(child)
            if reject is not None:
                self._emit("venue.order_rejected", order=child.client_order_id, code=reject)
                continue
            order = _Order(
                req=child,
                venue_order_id=self._next_venue_id(),
                state="resting",
                size_contracts=filled,
                limit_price=child.limit_price,
                created_at=self._now(),
            )
            self._orders[child.client_order_id] = order
            placed.append(child.client_order_id)
            self._emit("venue.order_accepted", order=child.client_order_id, size=filled)
        for cid in placed:
            self._oco[cid] = {other for other in placed if other != cid}

    def _resize(self, client_order_id: str, size: int) -> None:
        order = self._orders.get(client_order_id)
        if order is None or order.state in ("filled", "cancelled", "rejected"):
            return
        order.size_contracts = max(order.filled_contracts, size)

    def _cancel(self, order: _Order, *, reason: RejectCode | None) -> None:
        order.state = "cancelled"
        order.reason = reason
        self._emit("venue.order_cancelled", order=order.req.client_order_id, code=reason)

        bracket = self._brackets.get(order.req.client_order_id)
        if bracket is not None and not bracket.activated:
            # No orphan stop or target is ever left behind (O3, step 5).
            self._brackets.pop(order.req.client_order_id, None)
        for sibling in self._oco.get(order.req.client_order_id, set()):
            other = self._orders.get(sibling)
            if other is not None and other.state in ("accepted", "resting"):
                other.state = "cancelled"
                self._emit("venue.order_cancelled", order=sibling, code=None)

    # ------------------------------------------------------------------
    # funding and liquidation
    # ------------------------------------------------------------------
    def _settle_funding(self) -> None:
        """Charge every funding boundary that has passed since the last poll."""
        if self._funding_cursor is None:
            return
        now = self._now()
        fx = self._fx()
        for instrument_id, position in list(self._positions.items()):
            spec = self._specs.get(instrument_id)
            if spec is None or position.size_contracts == 0:
                continue
            for boundary in _boundaries(self._funding_cursor, now, spec.funding_interval_hours):
                if position.opened_at > boundary:
                    continue
                rate = self._funding_rate(instrument_id, boundary)
                if rate is None:
                    self._emit("funding.rate_missing", instrument=str(instrument_id))
                    continue
                mark = self._mark(instrument_id)
                if mark is None or fx is None:
                    continue
                value = notional_usd(
                    price=mark[0],
                    contract_value=spec.contract_value,
                    contracts=abs(position.size_contracts),
                )
                paid = MONEY_CONTEXT.multiply(value, rate)
                if position.size_contracts < 0:
                    paid = -paid
                amount = Paise(-int(usd_to_paise(paid, fx_rate=fx)))
                self._funding.append(
                    FundingCharge(
                        instrument_id=instrument_id,
                        interval_end=boundary,
                        rate=rate,
                        notional_usd=value,
                        amount_paise=amount,
                    )
                )
                if int(amount):
                    self._ledger.append(LedgerRow(kind="funding", amount_paise=amount, at=boundary))
                self._emit(
                    "funding.charged",
                    instrument=str(instrument_id),
                    amount_paise=int(amount),
                )
        self._funding_cursor = now

    def _check_liquidation(self, instrument_id: UUID) -> None:
        """Mark reached the forced-close price: close there and lose the margin."""
        position = self._positions.get(instrument_id)
        spec = self._specs.get(instrument_id)
        mark = self._mark(instrument_id)
        fx = self._fx()
        if position is None or spec is None or mark is None or fx is None:
            return
        if position.size_contracts == 0:
            return

        side: Side = "long" if position.size_contracts > 0 else "short"
        liq = self._liquidation_price(position, spec, side)
        hit = mark[0] <= liq if side == "long" else mark[0] >= liq
        if not hit:
            return

        size = abs(position.size_contracts)
        direction = Decimal(1) if side == "long" else Decimal(-1)
        pnl_usd = MONEY_CONTEXT.multiply(
            (liq - position.avg_entry) * direction,
            MONEY_CONTEXT.multiply(spec.contract_value, Decimal(size)),
        )
        margin_paise = self._margin_paise(position, spec, fx)
        backing_paise = self._backing_paise(position, spec, fx)
        pnl_paise = usd_to_paise(pnl_usd, fx_rate=fx)
        # The loss is capped at what backed the position: its own margin when
        # isolated, the account's backing when cross. The wallet never goes
        # below zero (spec, Paper venue 3, Discuss 1: Claude's default).
        capped = Paise(max(int(pnl_paise), -int(backing_paise)))

        at = self._now() + timedelta(milliseconds=FILL_LATENCY_MS)
        self._fills.append(
            VenueFill(
                venue_fill_id=self._next_venue_id(prefix="fill"),
                client_order_id=f"LIQ-{instrument_id}",
                instrument_id=instrument_id,
                price=liq,
                size_contracts=size,
                fee_usd=_ZERO,
                fee_paise=Paise(0),
                gst_paise=Paise(0),
                liquidity="forced",
                fx_rate=fx,
                ts=at,
            )
        )
        if int(capped):
            self._ledger.append(LedgerRow(kind="pnl", amount_paise=capped, at=at))
        del self._positions[instrument_id]

        for order in list(self._orders.values()):
            # The position is gone, so its stop and target have nothing to
            # protect; leaving them resting would be an orphan.
            if (
                order.req.instrument_id == instrument_id
                and order.req.reduce_only
                and order.state in ("accepted", "resting", "partly_filled")
            ):
                self._cancel(order, reason=None)

        self._emit(
            "position.liquidated",
            instrument=str(instrument_id),
            liq_price=str(liq),
            margin_lost_paise=int(margin_paise),
            lost_paise=-int(capped),
            margin_mode=position.margin_mode,
        )

    def _close_at_mark(self, instrument_id: UUID) -> None:
        position = self._positions.get(instrument_id)
        spec = self._specs.get(instrument_id)
        mark = self._mark(instrument_id)
        fx = self._fx()
        if position is None or spec is None or mark is None or fx is None:
            return
        direction = Decimal(1) if position.size_contracts > 0 else Decimal(-1)
        pnl = MONEY_CONTEXT.multiply(
            (mark[0] - position.avg_entry) * direction,
            MONEY_CONTEXT.multiply(spec.contract_value, Decimal(abs(position.size_contracts))),
        )
        self._credit_pnl(pnl, fx=fx, at=self._now(), client_order_id=None)
        del self._positions[instrument_id]

    def _liquidation_price(self, position: _Position, spec: InstrumentSpec, side: Side) -> Decimal:
        """Rounded to a tick **against** the position, so it is never flattered."""
        ratio: Decimal | None = None
        fx = self._fx()
        if position.margin_mode == "cross" and fx is not None:
            notional = notional_usd(
                price=position.avg_entry,
                contract_value=spec.contract_value,
                contracts=abs(position.size_contracts),
            )
            backing_usd = MONEY_CONTEXT.divide(
                Decimal(int(self._backing_paise(position, spec, fx))),
                MONEY_CONTEXT.multiply(fx, Decimal(PAISE_PER_RUPEE)),
            )
            ratio = backing_ratio(backing_usd=backing_usd, notional=notional)
        raw = liquidation_price(
            entry=position.avg_entry,
            leverage=position.leverage,
            maintenance_margin_fraction=spec.maintenance_margin_fraction,
            side=side,
            backing_to_notional=ratio,
        )
        ticks = MONEY_CONTEXT.divide(raw, spec.tick_size)
        rounding = ROUND_CEILING if side == "long" else ROUND_DOWN
        return MONEY_CONTEXT.multiply(ticks.to_integral_value(rounding=rounding), spec.tick_size)

    # ------------------------------------------------------------------
    # wallet maths
    # ------------------------------------------------------------------
    def _margin_paise(self, position: _Position, spec: InstrumentSpec, fx: Decimal) -> Paise:
        notional = notional_usd(
            price=position.avg_entry,
            contract_value=spec.contract_value,
            contracts=abs(position.size_contracts),
        )
        return usd_to_paise(
            initial_margin_usd(notional=notional, leverage=position.leverage), fx_rate=fx
        )

    def _backing_paise(self, position: _Position, spec: InstrumentSpec, fx: Decimal) -> Paise:
        """What stands behind a position when it loses.

        Isolated: its own margin, which is what it always was. Cross: the one
        shared function the risk engine also calls, fed the balance plus the
        *other* positions' unrealised result, less the margin everything else
        holds. This position's own unrealised loss is left out on purpose: the
        liquidation test is "has the loss used up the backing", so subtracting
        the loss from the backing as well would count it twice.
        """
        own = self._margin_paise(position, spec, fx)
        if position.margin_mode != "cross":
            return own
        other_margin = max(int(self._locked_margin_paise()) - int(own), 0)
        equity = int(self.ledger_sum()) + int(
            self._unrealised_paise(exclude=position.instrument_id)
        )
        return cross_backing_paise(
            equity_paise=Paise(equity),
            other_margin_paise=Paise(other_margin),
            own_margin_paise=own,
            reserve_bps=self._cross_reserve_bps,
        )

    def _locked_margin_paise(self) -> Paise:
        fx = self._fx()
        if fx is None:
            return Paise(0)
        total = 0
        for instrument_id, position in self._positions.items():
            spec = self._specs.get(instrument_id)
            if spec is None or position.size_contracts == 0:
                continue
            total += int(self._margin_paise(position, spec, fx))
        for order in self._orders.values():
            if order.state not in ("accepted", "resting", "partly_filled"):
                continue
            if order.req.reduce_only or order.req.is_exit:
                continue
            spec = self._specs.get(order.req.instrument_id)
            reference = self._reference_price(order.req)
            if spec is None or reference is None:
                continue
            remaining = order.size_contracts - order.filled_contracts
            if remaining <= 0:
                continue
            notional = notional_usd(
                price=reference, contract_value=spec.contract_value, contracts=remaining
            )
            total += int(
                usd_to_paise(
                    initial_margin_usd(notional=notional, leverage=order.req.leverage),
                    fx_rate=fx,
                )
            )
        return Paise(total)

    def _unrealised_paise(self, *, exclude: UUID | None = None) -> Paise:
        fx = self._fx()
        if fx is None:
            return Paise(0)
        total = 0
        for instrument_id, position in self._positions.items():
            if instrument_id == exclude:
                continue
            spec = self._specs.get(instrument_id)
            mark = self._mark(instrument_id)
            if spec is None or mark is None or position.size_contracts == 0:
                continue
            direction = Decimal(1) if position.size_contracts > 0 else Decimal(-1)
            pnl = MONEY_CONTEXT.multiply(
                (mark[0] - position.avg_entry) * direction,
                MONEY_CONTEXT.multiply(spec.contract_value, Decimal(abs(position.size_contracts))),
            )
            total += int(usd_to_paise(pnl, fx_rate=fx))
        return Paise(total)

    def _public_position(self, position: _Position) -> VenuePosition:
        spec = self._specs[position.instrument_id]
        fx = self._fx() or Decimal(1)
        side: Side = "long" if position.size_contracts > 0 else "short"
        mark = self._mark(position.instrument_id)
        unrealised = Paise(0)
        if mark is not None:
            direction = Decimal(1) if side == "long" else Decimal(-1)
            pnl = MONEY_CONTEXT.multiply(
                (mark[0] - position.avg_entry) * direction,
                MONEY_CONTEXT.multiply(spec.contract_value, Decimal(abs(position.size_contracts))),
            )
            unrealised = usd_to_paise(pnl, fx_rate=fx)
        return VenuePosition(
            instrument_id=position.instrument_id,
            size_contracts=position.size_contracts,
            avg_entry=position.avg_entry,
            leverage=position.leverage,
            margin_paise=self._margin_paise(position, spec, fx),
            unrealised_paise=unrealised,
            liquidation_price=self._liquidation_price(position, spec, side),
            margin_mode=position.margin_mode,
        )

    # ------------------------------------------------------------------
    # feed and clock
    # ------------------------------------------------------------------
    def _now(self) -> datetime:
        now: datetime = self.clock.utc_now()  # type: ignore[attr-defined]
        return now

    def _book(self, instrument_id: UUID) -> OrderBookSnapshot | None:
        book: OrderBookSnapshot | None = self.feed.order_book(instrument_id)  # type: ignore[attr-defined]
        return book

    def _mark(self, instrument_id: UUID) -> tuple[Decimal, datetime] | None:
        mark: tuple[Decimal, datetime] | None = self.feed.mark(instrument_id)  # type: ignore[attr-defined]
        return mark

    def _funding_rate(self, instrument_id: UUID, boundary: datetime) -> Decimal | None:
        """The rate of the window that ends at ``boundary`` (review R6b).

        A feed that keeps the recent windows answers ``funding_rate_for``; one
        that knows only the latest rate (the replay harness) answers that.
        """
        for_boundary = getattr(self.feed, "funding_rate_for", None)
        if for_boundary is not None:
            exact: Decimal | None = for_boundary(instrument_id, boundary)
            return exact
        rate: Decimal | None = self.feed.funding_rate(instrument_id)  # type: ignore[attr-defined]
        return rate

    def _fx(self) -> Decimal | None:
        rate: Decimal | None = self.feed.usd_inr()  # type: ignore[attr-defined]
        if rate is not None:
            self._last_fx = rate
            return rate
        return self._last_fx

    def _next_venue_id(self, *, prefix: str = "paper") -> str:
        """``<prefix>-<user>-<n>``: ``fills.venue_fill_id`` is unique across every user.

        A bare counter gave two traders the same ``fill-00000001`` (the second
        one's fill row was silently dropped by ``on conflict do nothing``), and
        gave one trader the same id again after a restart. The user part fixes
        the first; :meth:`restore_sequence` fixes the second.
        """
        self._seq += 1
        return f"{prefix}-{self.user_id.hex[:8]}-{self._seq:08d}"

    def _emit(self, name: str, **props: object) -> None:
        self._events.append(
            AccountEvent(name=name, user_id=self.user_id, at=self._now(), props=dict(props))
        )


def _boundaries(after: datetime, until: datetime, interval_hours: int) -> list[datetime]:
    """Every funding instant in ``(after, until]`` on the UTC grid from 00:00.

    The grid starts at midnight UTC rather than at the account's first trade, so
    two accounts holding the same instrument are charged at the same instants.
    """
    if interval_hours <= 0:
        return []
    day = after.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    step = timedelta(hours=interval_hours)
    out: list[datetime] = []
    moment = day
    while moment <= until:
        if moment > after:
            out.append(moment)
        moment += step
    return out


def open_account(venue: PaperVenue, amount_paise: Paise) -> None:
    """``paper.open_account(user_id, amount_paise)`` as the spec names it."""
    venue.open_account(amount_paise)
