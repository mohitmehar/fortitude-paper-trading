"""The order engine: the state machine, Fortitude order ids and brackets (O2, O3).

This is the only thing in Fortitude that creates an order, and it only ever
creates one from an approved card. The shape of it is fixed by two rules:

**R5, no position without a stop.** The stop is validated before the entry is
placed, so a stop that cannot be set means no entry rests. A filled entry is
not finished: it becomes ``protected`` only when the venue confirms a stop for
the **full** filled size, and until then the bracket is ``stop_missing`` and the
reconciler is counting down.

**R12, the id before the order.** The ``client_order_id`` is minted before
anything is sent. A retry reuses it, so the venue cannot create a second order,
and a restart resolves by it rather than guessing.

Every transition writes an ``order_transitions`` row and an ``audit_events`` row
in the same transaction as the change (rule 6). That is why :class:`AuditSink`
takes the whole write rather than returning a connection: the only way to call
it is inside the caller's transaction.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Final, Literal, Protocol
from uuid import UUID, uuid4

from fortitude_core.money import Paise
from fortitude_engine.contracts import (
    DEFAULT_MARGIN_MODE,
    InstrumentSpec,
    MarginMode,
    round_to_tick,
)
from fortitude_engine.orders.alerts import AlertDraft, close_alert, filled_alert
from fortitude_engine.orders.ids import Sequencer, child_id, id_day, mint
from fortitude_engine.orders.result import TradeResult
from fortitude_engine.orders.states import (
    BracketStatus,
    IllegalTransition,
    OrderState,
    assert_legal,
    is_open,
)
from fortitude_engine.risk import RiskContext, RiskDecision, check
from fortitude_engine.risk.guards import classify_stopout
from fortitude_engine.risk.types import IntentDraft, Phase
from fortitude_engine.venues import (
    BracketRequest,
    EditBracketRequest,
    OrderRequest,
    OrderRole,
    VenueFill,
    VenueOrder,
)

__all__ = [
    "ENTRY_EDGE",
    "RESTING_ENTRY_MAX_AGE_SECONDS",
    "AuditSink",
    "Card",
    "OrderEngine",
    "OrderIds",
    "OrderJournal",
    "OrderRecord",
    "StopMove",
    "SubmitResult",
    "entry_limit_price",
]

#: O2: the entry is a limit at the best price plus 0.1%, so it crosses but does
#: not chase. Buys pay up to ask x 1.001; sells accept down to bid x 0.999.
ENTRY_EDGE: Final = Decimal("0.001")

#: O2: re-price once after 30 s unfilled, then cancel the rest 30 s later.
REPRICE_AFTER_SECONDS: Final = 30

RESTING_ENTRY_MAX_AGE_SECONDS: Final = 24 * 60 * 60
"""Assumption: how long a trader-set limit entry may rest unfilled before it is
cancelled. Market-style entries (the touch plus a buffer) are re-priced at 30 s
and cancelled at 60 s; a limit the trader chose below the market is a different
promise, "buy there or not at all", so it waits for its price. A day is long
enough for a swing entry and short enough that a forgotten order cannot fill a
week later. The owner can change it."""
CANCEL_AFTER_SECONDS: Final = 30

#: O3: the stop must be live within 2 s of the entry filling.
STOP_REST_TARGET_SECONDS: Final = 2

#: The default `ingest_fills` cursor. Every fill, which is what a cold start
#: wants: the venue's own list is the source of truth and `fills` is idempotent
#: on `venue_fill_id`, so asking for all of them cannot double-count one.
_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)

Cause = Literal["card", "rule", "agent", "tap", "reconciler", "stop_all", "venue", "timer"]


class AuditSink(Protocol):
    """Writes an audit row inside the caller's transaction (rule 6).

    The Postgres implementation is
    :class:`fortitude_engine.orders.persistence.PostgresJournal`, which calls
    ``fortitude_core.audit.write_audit`` on the connection it was given and
    never opens its own transaction.
    """

    async def write(
        self,
        *,
        action: str,
        subject_kind: str,
        subject_id: str,
        inputs: Mapping[str, Any],
        payload: Mapping[str, Any],
    ) -> None: ...


class OrderJournal(Protocol):
    """Where the engine's rows go when there is a database (RECONCILE item 4).

    :class:`fortitude_engine.orders.persistence.PostgresJournal` satisfies it,
    and also satisfies :class:`AuditSink` — in production the engine is handed
    the same object as both, which is what keeps every row and its audit row on
    one connection inside one transaction.

    ``journal`` is optional because the engine has to run with no database at
    all: ``make test`` has none, the replay harness has none, and the backtester
    should not be writing ``orders`` rows. With no journal the engine behaves
    exactly as it did before this protocol existed — the state machine is in
    memory either way, and the journal only mirrors it.
    """

    async def upsert_order(self, record: OrderRecord) -> None: ...
    async def upsert_bracket(self, bracket: BracketRecord) -> None: ...
    async def insert_transition(
        self,
        record: OrderRecord,
        *,
        from_state: str | None,
        to_state: str,
        cause: str,
        at: datetime,
    ) -> None: ...
    async def record_fill(
        self,
        *,
        client_order_id: str,
        venue_fill_id: str,
        price: Any,
        size_contracts: int,
        fee_usd: Any,
        fee_paise: Paise,
        gst_paise: Paise,
        liquidity: str,
        fx_rate: Any,
        ts: datetime,
    ) -> None: ...
    async def upsert_position(self, result: TradeResult) -> None: ...
    async def close_position(self, result: TradeResult) -> None: ...
    async def record_stopout(self, *, instrument_id: UUID, at: datetime, counts: int) -> None: ...
    async def record_risk_checks(
        self,
        *,
        trade_card_id: UUID,
        decision: RiskDecision,
        context_snapshot: Mapping[str, Any] | None = None,
    ) -> None: ...
    async def record_intent_receipt(
        self,
        *,
        trade_card_id: UUID,
        card_snapshot: Mapping[str, Any],
        user_words: str | None,
        approval_kind: Literal["tap", "mandate"],
        approval_ref: UUID | None,
        order_ids: Sequence[UUID],
    ) -> None: ...
    async def append_ledger(self, rows: Sequence[Any]) -> int: ...
    async def record_funding_charges(self, charges: Sequence[Any]) -> None: ...
    async def beat(
        self, service: str, *, at: datetime, detail: Mapping[str, Any] | None = None
    ) -> None: ...
    async def raise_alert(
        self,
        *,
        kind: str,
        title: str,
        body: str,
        deep_link: str | None,
        dedupe_key: str,
        payload: Mapping[str, Any],
        critical: bool,
        ignores_quiet_hours: bool,
        at: datetime,
    ) -> UUID | None: ...


@dataclass
class OrderRecord:
    """The engine's own row: what ``orders`` holds, before it is written."""

    client_order_id: str
    user_id: UUID
    trade_card_id: UUID | None
    instrument_id: UUID
    role: OrderRole
    side: Literal["long", "short"]
    order_type: Literal["market", "limit", "stop_market", "stop_limit"]
    size_contracts: int
    leverage: Decimal
    margin_mode: MarginMode = DEFAULT_MARGIN_MODE
    state: OrderState = "proposed"
    filled_contracts: int = 0
    limit_price: Decimal | None = None
    stop_price: Decimal | None = None
    reduce_only: bool = False
    state_reason: str | None = None
    reprice_count: int = 0
    cause: Cause = "card"
    bracket_id: UUID | None = None
    venue_order_id: str | None = None
    created_at: datetime | None = None
    sent_at: datetime | None = None
    acked_at: datetime | None = None
    env: str = "paper"


@dataclass
class BracketRecord:
    """``brackets``: entry plus stop plus target, and whether we are protected."""

    id: UUID
    user_id: UUID
    entry_client_order_id: str
    stop_client_order_id: str
    target_client_order_id: str | None
    status: BracketStatus = "pending"
    stop_qty: int = 0
    stop_confirmed_at: datetime | None = None
    stop_replaced_count: int = 0
    superseded_entries: list[str] = field(default_factory=list)


@dataclass
class Card:
    """What reaches the engine: a validated card, never a raw request."""

    id: UUID
    draft: IntentDraft
    expires_at: datetime
    approval_mode: Literal["confirm_each", "automatic"] = "confirm_each"
    resolution: Literal["intraday", "daily"] = "intraday"
    user_words: str | None = None
    amber_unconfirmed: bool = False
    price_at_build: Decimal | None = None


@dataclass(frozen=True, slots=True)
class StopMove:
    """What :meth:`OrderEngine.move_stop` did. ``previous`` is the stop it had."""

    moved: bool
    reason: str | None
    stop_client_order_id: str | None
    previous: Decimal | None


@dataclass(frozen=True, slots=True)
class OrderIds:
    entry: str
    stop: str
    target: str | None = None


@dataclass(frozen=True, slots=True)
class SubmitResult:
    """The answer to ``submit_card``: the checks, and what happens next."""

    card_id: UUID
    decision: RiskDecision
    order_ids: OrderIds | None
    needs_confirm: bool = False
    rejected_reason: str | None = None

    @property
    def accepted(self) -> bool:
        return self.order_ids is not None and self.rejected_reason is None


def entry_limit_price(
    *, best_bid: Decimal | None, best_ask: Decimal | None, side: str, tick: Decimal
) -> Decimal | None:
    """O2: buy at ask x 1.001, sell at bid x 0.999, rounded to tick toward the book."""
    if side == "long":
        if best_ask is None:
            return None
        raw = best_ask * (Decimal(1) + ENTRY_EDGE)
        return round_to_tick(raw, tick=tick, side="long")
    if best_bid is None:
        return None
    raw = best_bid * (Decimal(1) - ENTRY_EDGE)
    return round_to_tick(raw, tick=tick, side="short")


class OrderEngine:
    """One engine per process. Holds the order rows it has not yet flushed.

    ``venue`` is anything satisfying the ``Venue`` protocol; in the beta it is
    always the paper venue. ``audit`` is the sink described above. ``journal``
    is optional: when present, every record change is flushed to Postgres in
    the same transaction as its audit row.
    """

    def __init__(
        self,
        *,
        user_id: UUID,
        venue: Any,
        clock: Any,
        sequencer: Sequencer,
        specs: Mapping[UUID, InstrumentSpec],
        audit: AuditSink,
        journal: OrderJournal | None = None,
    ) -> None:
        self.user_id = user_id
        self.venue = venue
        self.clock = clock
        self.sequencer = sequencer
        self.specs = dict(specs)
        self.audit = audit
        self.journal = journal

        self.cards: dict[UUID, Card] = {}
        self.orders: dict[str, OrderRecord] = {}
        self.brackets: dict[UUID, BracketRecord] = {}
        self.receipts: list[dict[str, Any]] = []
        self.risk_rows: list[dict[str, Any]] = []
        self.illegal_transitions: list[IllegalTransition] = []

        # One per instrument while a position is open, replaced when the next
        # one opens. This is what `positions` holds: the running result and the
        # five columns Module 6's net figure reads (RECONCILE item 6c).
        self.results: dict[UUID, TradeResult] = {}
        self.fills_seen: set[str] = set()
        self.ledger_cursor = 0
        self.funding_cursor = 0

        # O4 step 4: conservative mode until one full reconcile has finished.
        self.boot_reconciled = False

    # ------------------------------------------------------------------
    # card_build
    # ------------------------------------------------------------------
    async def submit_card(self, card: Card, ctx: RiskContext | None) -> SubmitResult:
        """Run the ``card_build`` checks, mint the ids, and draft the bracket."""
        self.cards[card.id] = card
        decision = check(card.draft, ctx, "card_build")
        await self._record_risk(card, decision)

        if not decision.passed and not decision.approvable:
            return SubmitResult(
                card_id=card.id,
                decision=decision,
                order_ids=None,
                rejected_reason=decision.codes[0] if decision.codes else "BLOCKED",
            )

        ids = self._mint_bracket_ids(card)
        entry = self._draft_entry(card, ctx, ids)
        if entry is None:
            return SubmitResult(
                card_id=card.id,
                decision=decision,
                order_ids=None,
                rejected_reason="NO_BOOK",
            )

        await self._transition(entry, "checked", cause="card")

        bracket = BracketRecord(
            id=uuid4(),
            user_id=self.user_id,
            entry_client_order_id=ids.entry,
            stop_client_order_id=ids.stop,
            target_client_order_id=ids.target,
        )
        self.brackets[bracket.id] = bracket
        entry.bracket_id = bracket.id
        await self._flush_bracket(bracket)

        needs_confirm = card.approval_mode == "confirm_each" or (
            not decision.passed and decision.approvable
        )
        return SubmitResult(
            card_id=card.id,
            decision=decision,
            order_ids=ids,
            needs_confirm=needs_confirm,
        )

    # ------------------------------------------------------------------
    # approval and send
    # ------------------------------------------------------------------
    async def approve(
        self,
        card_id: UUID,
        *,
        kind: Literal["tap", "mandate"],
        at: datetime | None = None,
        ref: UUID | None = None,
    ) -> None:
        """Record his slide or the mandate that covers this card (C1). ``ref`` is that mandate."""
        card = self.cards[card_id]
        now = at or self._now()
        if now >= card.expires_at:
            raise ValueError(
                f"this card expired at {card.expires_at.isoformat()}; a fresh one is needed"
            )
        if card.amber_unconfirmed:
            # K4's slide precondition, checked by the engine rather than the UI.
            raise ValueError(
                "an AI-filled value on this card has not been confirmed, so it cannot be approved"
            )
        entry = self._entry_for(card_id)
        await self._transition(entry, "approved", cause="tap" if kind == "tap" else "card")
        self.receipts.append(
            {
                "trade_card_id": str(card_id),
                "user_words": card.user_words,
                "approval_kind": kind,
                "order_ids": [entry.client_order_id],
                "at": now.isoformat(),
            }
        )
        if self.journal is not None:
            # C1: his words, the card as it was on screen, and what approved it.
            # `record_intent_receipt` writes its own `card.approved` audit row,
            # with the snapshot hashed into it, so the engine does not write a
            # second one.
            await self.journal.record_intent_receipt(
                trade_card_id=card_id,
                card_snapshot=self._card_snapshot(card),
                user_words=card.user_words,
                approval_kind=kind,
                approval_ref=ref,
                order_ids=[],
            )
            return

        await self.audit.write(
            action="card.approved",
            subject_kind="trade_card",
            subject_id=str(card_id),
            inputs={"approval_kind": kind, "entry": entry.client_order_id},
            payload={"card": str(card_id)},
        )

    def _card_snapshot(self, card: Card) -> dict[str, Any]:
        """The card as it was on screen, frozen.

        Stored rather than joined: the card can be re-priced after approval, and
        a receipt that changed with it would not be a receipt. Every figure is a
        string, because ``Decimal`` goes into jsonb as its exact digits (R10) and
        a float would not come back as what went in.
        """
        draft = card.draft
        return {
            "card_id": str(card.id),
            "instrument_id": str(draft.instrument_id),
            "side": draft.side,
            "order_type": draft.order_type,
            "entry": str(draft.entry),
            "stop": str(draft.stop) if draft.stop is not None else None,
            "target": str(draft.target) if draft.target is not None else None,
            "size_contracts": draft.size_contracts,
            "leverage": str(draft.leverage),
            "margin_mode": draft.margin_mode,
            "max_loss_paise": int(draft.max_loss_paise),
            "owner_kind": draft.owner_kind,
            "approval_mode": card.approval_mode,
            "price_at_build": str(card.price_at_build) if card.price_at_build is not None else None,
            "expires_at": card.expires_at.isoformat(),
        }

    async def send(self, card_id: UUID, ctx: RiskContext | None) -> SubmitResult:
        """Run ``pre_send``, set leverage, and place the bracket as one request."""
        card = self.cards[card_id]
        entry = self._entry_for(card_id)
        decision = check(card.draft, ctx, "pre_send")
        await self._record_risk(card, decision)

        if not decision.passed:
            await self._transition(
                entry,
                "rejected",
                cause="card",
                reason=decision.codes[0] if decision.codes else "BLOCKED",
            )
            await self._drop_bracket(entry)
            return SubmitResult(
                card_id=card_id,
                decision=decision,
                order_ids=None,
                rejected_reason=decision.codes[0] if decision.codes else "BLOCKED",
            )

        if not self.boot_reconciled:
            await self._transition(entry, "cancelled", cause="reconciler", reason="BOOT_RECONCILE")
            await self._drop_bracket(entry)
            return SubmitResult(
                card_id=card_id,
                decision=decision,
                order_ids=None,
                rejected_reason="BOOT_RECONCILE",
            )

        bracket = self.brackets[entry.bracket_id] if entry.bracket_id else None
        assert bracket is not None

        # O1: leverage is set explicitly on every order, never the venue default.
        await self.venue.set_leverage(entry.instrument_id, entry.leverage)

        request = self._bracket_request(card, entry, bracket)
        entry.sent_at = self._now()
        ack = await self.venue.place_bracket(request)
        if not ack.accepted:
            # The stop could not be placed, so the entry is cancelled and
            # nothing fills (R5, PRD flow step 5).
            await self._transition(entry, "rejected", cause="venue", reason=ack.reason)
            await self._drop_bracket(entry)
            return SubmitResult(
                card_id=card_id,
                decision=decision,
                order_ids=None,
                rejected_reason=ack.reason or "VENUE_REJECTED",
            )

        entry.venue_order_id = ack.venue_order_id
        entry.acked_at = self._now()
        await self._transition(entry, "sent", cause="card")
        bracket.status = "resting"
        await self._flush_bracket(bracket)

        await self.sync()
        return SubmitResult(
            card_id=card_id,
            decision=decision,
            order_ids=OrderIds(
                entry=bracket.entry_client_order_id,
                stop=bracket.stop_client_order_id,
                target=bracket.target_client_order_id,
            ),
        )

    # ------------------------------------------------------------------
    # venue -> engine
    # ------------------------------------------------------------------
    async def sync(self) -> None:
        """Pull the venue's view and move every order to where it really is.

        Pulling rather than only listening is deliberate: the event stream can
        drop, and O4's whole job is that a dropped event changes nothing about
        the outcome.
        """
        for record in list(self.orders.values()):
            if not is_open(record.state):
                continue
            live: VenueOrder | None = await self.venue.get_order_by_client_id(
                record.client_order_id
            )
            if live is None:
                continue
            record.venue_order_id = live.venue_order_id
            record.filled_contracts = live.filled_contracts
            await self._apply_venue_state(record, live)

        await self._adopt_children()
        for bracket in list(self.brackets.values()):
            await self._confirm_protection(bracket)

    async def _adopt_children(self) -> None:
        """Give the stop and the target rows of their own once they are live.

        The venue only creates them when the entry fills, so the engine cannot
        write them at send time. Without this, a reconcile would see two orders
        at the venue it has never heard of and call them ``UNKNOWN_ORDER``,
        which is exactly the drift the sweep is supposed to be rare.
        """
        for bracket in list(self.brackets.values()):
            for cid, role in (
                (bracket.stop_client_order_id, "stop"),
                (bracket.target_client_order_id, "target"),
            ):
                if not cid or cid in self.orders:
                    continue
                live: VenueOrder | None = await self.venue.get_order_by_client_id(cid)
                if live is None:
                    continue
                record = OrderRecord(
                    client_order_id=cid,
                    user_id=self.user_id,
                    trade_card_id=self.orders[bracket.entry_client_order_id].trade_card_id
                    if bracket.entry_client_order_id in self.orders
                    else None,
                    instrument_id=live.instrument_id,
                    role=live.role,
                    side=live.side,
                    order_type=live.order_type,
                    size_contracts=live.size_contracts,
                    leverage=live.leverage,
                    margin_mode=live.margin_mode,
                    limit_price=live.limit_price,
                    stop_price=live.stop_price,
                    reduce_only=live.reduce_only,
                    bracket_id=bracket.id,
                    venue_order_id=live.venue_order_id,
                    created_at=self._now(),
                    sent_at=self._now(),
                    acked_at=self._now(),
                )
                self.orders[cid] = record
                assert role in ("stop", "target")
                await self._transition(record, "checked", cause="card")
                await self._transition(record, "approved", cause="card")
                await self._transition(record, "sent", cause="venue")
                record.filled_contracts = live.filled_contracts
                await self._apply_venue_state(record, live)

    async def _apply_venue_state(self, record: OrderRecord, live: VenueOrder) -> None:
        if live.state == "rejected":
            await self._transition(record, "rejected", cause="venue", reason=live.reason)
            return
        if live.state == "cancelled":
            if record.filled_contracts and record.filled_contracts >= record.size_contracts:
                await self._transition(record, "filled", cause="venue")
            elif record.state in ("sent", "partly_filled", "approved"):
                await self._transition(record, "cancelled", cause="venue", reason=live.reason)
            return
        if live.state == "filled":
            if record.state == "sent" or record.state == "partly_filled":
                await self._transition(record, "filled", cause="venue")
            return
        if live.state == "partly_filled" and record.state == "sent":
            await self._transition(record, "partly_filled", cause="venue")

    async def _confirm_protection(self, bracket: BracketRecord) -> None:
        """A position is protected only when the venue confirms the full size."""
        entry = self.orders.get(bracket.entry_client_order_id)
        if entry is None or entry.filled_contracts == 0:
            return
        if entry.state not in ("filled", "partly_filled", "protected"):
            return

        stop: VenueOrder | None = await self.venue.get_order_by_client_id(
            bracket.stop_client_order_id
        )
        covered = (
            stop is not None and stop.is_open and stop.size_contracts >= entry.filled_contracts
        )
        if covered:
            assert stop is not None
            bracket.stop_qty = stop.size_contracts
            if bracket.status != "stop_confirmed":
                bracket.status = "stop_confirmed"
                bracket.stop_confirmed_at = self._now()
                latency = (
                    int((bracket.stop_confirmed_at - entry.sent_at).total_seconds() * 1000)
                    if entry.sent_at
                    else 0
                )
                await self.audit.write(
                    action="stop.confirmed",
                    subject_kind="bracket",
                    subject_id=str(bracket.id),
                    inputs={
                        "stop": bracket.stop_client_order_id,
                        "qty": stop.size_contracts,
                        "latency_ms": latency,
                    },
                    payload={"bracket": str(bracket.id)},
                )
                await self._flush_bracket(bracket)
            if entry.state == "filled":
                await self._transition(entry, "protected", cause="venue")
        else:
            if not any(
                p.instrument_id == entry.instrument_id for p in await self.venue.positions()
            ):
                # The stop is gone because the position is: it fired, or the
                # target did, or the trader closed it. That is a finished bracket,
                # not a naked position, and calling it `stop_missing` sent the
                # reconciler off to protect or close a position that no longer
                # existed - every ten seconds, with an alert each time.
                if bracket.status != "closed":
                    bracket.status = "closed"
                    await self._flush_bracket(bracket)
                return
            # The stop has gone — cancelled by hand, or never placed. The
            # bracket is demoted even from `stop_confirmed`, because a stop that
            # was confirmed and then removed leaves exactly the same naked
            # position as one that was never placed, and the sweep has to see it.
            if bracket.status != "stop_missing":
                bracket.status = "stop_missing"
                bracket.stop_confirmed_at = None
                await self.audit.write(
                    action="stop.missing",
                    subject_kind="bracket",
                    subject_id=str(bracket.id),
                    inputs={
                        "entry": bracket.entry_client_order_id,
                        "filled": entry.filled_contracts,
                    },
                    payload={"bracket": str(bracket.id)},
                )
                await self._flush_bracket(bracket)

    # ------------------------------------------------------------------
    # timers
    # ------------------------------------------------------------------
    async def tick(self) -> None:
        """Re-price once at 30 s unfilled, then cancel the rest 30 s later.

        A **partly** filled entry is never re-priced (Assumption). Once part of
        it has filled, the position exists and is protected at the card's size;
        moving the remaining price would drag the average entry away from the
        card he approved, which is a different trade. The remainder is cancelled
        at 60 s instead.
        """
        now = self._now()
        for record in list(self.orders.values()):
            if record.role != "entry" or record.sent_at is None:
                continue
            if record.state not in ("sent", "partly_filled"):
                continue
            age = (now - record.sent_at).total_seconds()

            card = self.cards.get(record.trade_card_id) if record.trade_card_id else None
            if card is not None and card.draft.set_price and not record.filled_contracts:
                # A limit the trader set rests at his price; it is not chased.
                if age >= RESTING_ENTRY_MAX_AGE_SECONDS:
                    await self._cancel_remainder(record)
                continue

            if record.filled_contracts == 0 and record.reprice_count == 0:
                if age >= REPRICE_AFTER_SECONDS:
                    await self._reprice(record)
                continue

            deadline = (
                REPRICE_AFTER_SECONDS
                if record.reprice_count
                else REPRICE_AFTER_SECONDS + CANCEL_AFTER_SECONDS
            )
            if age >= deadline:
                await self._cancel_remainder(record)

    async def _reprice(self, old: OrderRecord) -> None:
        """Cancel the unfilled entry and place a fresh one at the new best price.

        A new Fortitude id, not the old one: re-sending an id must never create
        a second order, so a re-price is a different order with its own row and
        its own audit trail. The bracket keeps the old id in
        ``superseded_entries`` so "Why did this happen" can still walk it.
        """
        bracket = self.brackets.get(old.bracket_id) if old.bracket_id else None
        card = self.cards.get(old.trade_card_id) if old.trade_card_id else None
        if bracket is None or card is None:
            await self._cancel_remainder(old)
            return

        await self.venue.cancel_order(old.client_order_id)
        await self._transition(old, "cancelled", cause="timer", reason="REPRICED")

        new_id = self._mint(card, "entry")
        price = self._entry_price(card)
        if price is None:
            return
        fresh = OrderRecord(
            client_order_id=new_id,
            user_id=self.user_id,
            trade_card_id=card.id,
            instrument_id=card.draft.instrument_id,
            role="entry",
            side=card.draft.side,
            order_type="limit",
            size_contracts=old.size_contracts - old.filled_contracts,
            leverage=card.draft.leverage,
            margin_mode=card.draft.margin_mode,
            limit_price=price,
            reprice_count=old.reprice_count + 1,
            bracket_id=bracket.id,
            created_at=self._now(),
        )
        self.orders[new_id] = fresh
        await self._transition(fresh, "checked", cause="timer")
        await self._transition(fresh, "approved", cause="timer")

        bracket.superseded_entries.append(old.client_order_id)
        bracket.entry_client_order_id = new_id
        fresh.bracket_id = bracket.id
        await self._flush_bracket(bracket)

        fresh.sent_at = self._now()
        ack = await self.venue.place_bracket(self._bracket_request(card, fresh, bracket))
        if not ack.accepted:
            await self._transition(fresh, "rejected", cause="venue", reason=ack.reason)
            await self._drop_bracket(fresh)
            return
        fresh.venue_order_id = ack.venue_order_id
        fresh.acked_at = self._now()
        await self._transition(fresh, "sent", cause="timer")
        await self.sync()

    async def close_position(self, instrument_id: UUID, *, cause: Cause = "tap") -> str | None:
        """Close one open position with a reduce-only market order. Returns its id.

        An exit, so it is never held up by the feed (rule 11, R13): the venue
        fills it against the last book it has. The order is an engine order like
        any other - minted id, state machine, audit rows, a journal row for the
        fill to hang on - not a call straight at the venue, which is what let a
        close leave a fill with no order behind it.
        """
        position = next(
            (p for p in await self.venue.positions() if p.instrument_id == instrument_id), None
        )
        if position is None or position.size_contracts == 0:
            return None
        now = self._now()
        cid = mint(now, self.sequencer.next_counter(id_day(now)), role="close")
        exit_side: Literal["long", "short"] = "short" if position.size_contracts > 0 else "long"
        record = OrderRecord(
            client_order_id=cid,
            user_id=self.user_id,
            trade_card_id=None,
            instrument_id=instrument_id,
            role="close",
            side=exit_side,
            order_type="market",
            size_contracts=abs(position.size_contracts),
            leverage=position.leverage,
            margin_mode=position.margin_mode,
            reduce_only=True,
            cause=cause,
            created_at=now,
        )
        self.orders[cid] = record
        await self._transition(record, "checked", cause=cause)
        await self._transition(record, "approved", cause=cause)
        record.sent_at = now
        ack = await self.venue.place_order(
            OrderRequest(
                client_order_id=cid,
                user_id=self.user_id,
                instrument_id=instrument_id,
                side=exit_side,
                role="close",
                order_type="market",
                size_contracts=record.size_contracts,
                leverage=position.leverage,
                margin_mode=position.margin_mode,
                reduce_only=True,
            )
        )
        if not ack.accepted:
            await self._transition(record, "rejected", cause="venue", reason=ack.reason)
            return None
        record.venue_order_id = ack.venue_order_id
        record.acked_at = self._now()
        await self._transition(record, "sent", cause=cause)
        await self.sync()
        if not any(p.instrument_id == instrument_id for p in await self.venue.positions()):
            # Flat. The position's stop and target have nothing left to protect, and
            # leaving them resting would attach them to the next position opened on
            # this instrument, so they are cancelled with it.
            for other in list(self.orders.values()):
                if (
                    other.instrument_id == instrument_id
                    and other.role in ("stop", "target", "protective_stop")
                    and is_open(other.state)
                ):
                    await self.venue.cancel_order(other.client_order_id)
            await self.sync()
        return cid

    def live_stop(self, instrument_id: UUID) -> tuple[BracketRecord, OrderRecord] | None:
        """The bracket protecting an open position on this instrument, and its stop."""
        for bracket in self.brackets.values():
            if bracket.status == "closed":
                continue
            entry = self.orders.get(bracket.entry_client_order_id)
            if entry is None or entry.instrument_id != instrument_id or not entry.filled_contracts:
                continue
            stop = self.orders.get(bracket.stop_client_order_id)
            if stop is not None and is_open(stop.state):
                return bracket, stop
        return None

    async def move_stop(
        self,
        instrument_id: UUID,
        stop_price: Decimal,
        *,
        cause: Cause = "tap",
        detail: Mapping[str, object] | None = None,
    ) -> StopMove:
        """Move the stop protecting this position to ``stop_price``, in place.

        Rule 2 is the shape of this method. The stop is **amended**, never
        cancelled and re-placed, so there is no moment at which the position
        has no stop; and there is no argument that removes one. If the venue
        refuses the new price, the old stop is untouched and still protecting
        the position, and the refusal code comes back.

        The row and an audit row are written on the caller's connection, in the
        same transaction as the change (rule 6). ``detail`` is what the caller
        computed about the move (the rupees at risk before and after, the risk
        verdict) and goes into that audit row's inputs beside the prices.
        """
        await self.sync()
        found = self.live_stop(instrument_id)
        if found is None:
            return StopMove(False, "NO_STOP", None, None)
        bracket, stop = found
        previous = stop.stop_price
        ack = await self.venue.edit_bracket(
            EditBracketRequest(
                entry_client_order_id=bracket.entry_client_order_id,
                stop_size_contracts=stop.size_contracts,
                stop_price=stop_price,
                stop_client_order_id=stop.client_order_id,
            )
        )
        if not ack.accepted:
            return StopMove(False, ack.reason or "REFUSED", stop.client_order_id, previous)
        stop.stop_price = stop_price
        if self.journal is not None:
            await self.journal.upsert_order(stop)
        await self.audit.write(
            action="stop.moved",
            subject_kind="order",
            subject_id=stop.client_order_id,
            inputs={
                **(detail or {}),
                "from": str(previous) if previous is not None else None,
                "to": str(stop_price),
                "cause": cause,
            },
            payload={"bracket": str(bracket.id), "order": stop.client_order_id},
        )
        await self.sync()
        return StopMove(True, None, stop.client_order_id, previous)

    async def cancel_entry(self, client_order_id: str, *, cause: Cause = "tap") -> OrderRecord:
        """Cancel one entry that has not filled, or the unfilled rest of one.

        A part that has already filled stays open with its stop, which was
        sized to it; only what is still waiting goes. Raises ``KeyError`` when
        this is not an open entry, so a caller cannot cancel a stop through it.
        """
        record = self.orders.get(client_order_id)
        if record is None or record.role != "entry" or record not in self.open_entries():
            raise KeyError(client_order_id)
        await self.venue.cancel_order(record.client_order_id)
        # Read what the venue now says before `sync` does, so the transition is
        # recorded as his (cause and reason) rather than as an anonymous venue
        # cancel - S28 has to be able to say who cancelled it.
        live = await self.venue.get_order_by_client_id(record.client_order_id)
        if live is not None:
            record.filled_contracts = live.filled_contracts
        filled_all = record.filled_contracts >= record.size_contracts
        if not filled_all and (live is None or live.state == "cancelled"):
            reason = "CANCELLED_BY_EXIT_RULE" if cause == "rule" else "CANCELLED_BY_TRADER"
            await self._transition(record, "cancelled", cause=cause, reason=reason)
        await self.sync()
        if record.filled_contracts == 0:
            await self._drop_bracket(record)
        return record

    async def cancel_open_entries(self) -> int:
        """Cancel every entry still resting or part-filled. Returns how many."""
        entries = self.open_entries()
        for record in entries:
            await self._cancel_remainder(record)
        return len(entries)

    async def _cancel_remainder(self, record: OrderRecord) -> None:
        await self.venue.cancel_order(record.client_order_id)
        await self.sync()
        if record.state in ("sent", "partly_filled"):
            if record.filled_contracts >= record.size_contracts:
                return
            await self._transition(record, "cancelled", cause="timer", reason="UNFILLED_TIMEOUT")
        if record.filled_contracts == 0:
            await self._drop_bracket(record)

    # ------------------------------------------------------------------
    # restart
    # ------------------------------------------------------------------
    async def adopt(self) -> list[str]:
        """Resolve every non-terminal order through the venue, by client id.

        Never re-sends under a new id (O4 step 4). An order we think is
        ``approved`` but the venue has never heard of is cancelled, because we
        cannot tell whether it was sent and we will not find out by guessing.
        """
        adopted: list[str] = []
        for record in list(self.orders.values()):
            if not is_open(record.state):
                continue
            live: VenueOrder | None = await self.venue.get_order_by_client_id(
                record.client_order_id
            )
            if live is None:
                if record.state == "approved":
                    await self._transition(
                        record, "cancelled", cause="reconciler", reason="NEVER_REACHED_VENUE"
                    )
                continue
            if record.state == "approved":
                record.venue_order_id = live.venue_order_id
                record.acked_at = self._now()
                await self._transition(record, "sent", cause="reconciler")
            record.filled_contracts = live.filled_contracts
            await self._apply_venue_state(record, live)
            adopted.append(record.client_order_id)

        for bracket in list(self.brackets.values()):
            await self._confirm_protection(bracket)

        self.boot_reconciled = True
        return adopted

    async def restore(
        self,
        *,
        orders: Sequence[OrderRecord],
        brackets: Sequence[BracketRecord],
        results: Sequence[TradeResult],
    ) -> list[str]:
        """Load what the database holds after a restart, then resolve it at the venue.

        The caller has already put the same positions and resting orders into
        the venue (``PaperVenue.restore_*``); this puts the engine's records
        beside them, so ``sync`` and ``ingest_fills`` can carry on a position
        the way they would have if the process had never stopped.

        An entry that never filled is not resumed. Its stop and target were
        never placed (the venue creates them when the entry fills), so there is
        nothing to protect it with and nothing safe to re-send: it is cancelled
        and its bracket closed, never re-sent under a new id (O4 step 4).
        """
        for record in orders:
            self.orders[record.client_order_id] = record
        for bracket in brackets:
            self.brackets[bracket.id] = bracket
        for result in results:
            self.results[result.instrument_id] = result

        adopted = await self.adopt()

        for bracket in list(self.brackets.values()):
            entry = self.orders.get(bracket.entry_client_order_id)
            if (
                entry is not None
                and entry.filled_contracts == 0
                and bracket.status != "closed"
                and not is_open(entry.state)
            ):
                await self._drop_bracket(entry)
        return adopted

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def _now(self) -> datetime:
        now: datetime = self.clock.utc_now()
        return now

    def _mint(self, card: Card, role: OrderRole) -> str:
        now = self._now()
        return mint(now, self.sequencer.next_counter(id_day(now)), role=role)

    def _mint_bracket_ids(self, card: Card) -> OrderIds:
        entry = self._mint(card, "entry")
        return OrderIds(
            entry=entry,
            stop=child_id(entry, "stop"),
            target=child_id(entry, "target") if card.draft.target is not None else None,
        )

    def _entry_price(self, card: Card) -> Decimal | None:
        if card.draft.set_price:
            # The trader set this price. It is never replaced by the touch.
            return card.draft.entry
        spec = self.specs[card.draft.instrument_id]
        book = self.venue.feed.order_book(card.draft.instrument_id)
        if book is None:
            return None
        return entry_limit_price(
            best_bid=book.best_bid,
            best_ask=book.best_ask,
            side=card.draft.side,
            tick=spec.tick_size,
        )

    def _draft_entry(
        self, card: Card, ctx: RiskContext | None, ids: OrderIds
    ) -> OrderRecord | None:
        price = self._entry_price(card)
        if price is None:
            return None
        size = card.draft.size_contracts
        record = OrderRecord(
            client_order_id=ids.entry,
            user_id=self.user_id,
            trade_card_id=card.id,
            instrument_id=card.draft.instrument_id,
            role="entry",
            side=card.draft.side,
            order_type="limit",
            size_contracts=size,
            leverage=card.draft.leverage,
            margin_mode=card.draft.margin_mode,
            limit_price=price,
            created_at=self._now(),
        )
        self.orders[ids.entry] = record
        return record

    def _bracket_request(
        self, card: Card, entry: OrderRecord, bracket: BracketRecord
    ) -> BracketRequest:
        draft = card.draft
        exit_side: Literal["long", "short"] = "short" if draft.side == "long" else "long"
        assert draft.stop is not None, "R5: the card builder never produces a stop-less card"

        entry_req = OrderRequest(
            client_order_id=entry.client_order_id,
            user_id=self.user_id,
            instrument_id=draft.instrument_id,
            side=draft.side,
            role="entry",
            order_type="limit",
            size_contracts=entry.size_contracts,
            leverage=draft.leverage,
            margin_mode=draft.margin_mode,
            limit_price=entry.limit_price,
        )
        stop_req = OrderRequest(
            client_order_id=bracket.stop_client_order_id,
            user_id=self.user_id,
            instrument_id=draft.instrument_id,
            side=exit_side,
            role="stop",
            # R6/D3: every position's stop is a stop-market on mark price.
            order_type="stop_market",
            size_contracts=entry.size_contracts,
            leverage=draft.leverage,
            margin_mode=draft.margin_mode,
            stop_price=draft.stop,
            reduce_only=True,
        )
        target_req = None
        if draft.target is not None and bracket.target_client_order_id:
            target_req = OrderRequest(
                client_order_id=bracket.target_client_order_id,
                user_id=self.user_id,
                instrument_id=draft.instrument_id,
                side=exit_side,
                role="target",
                order_type="limit",
                size_contracts=entry.size_contracts,
                leverage=draft.leverage,
                margin_mode=draft.margin_mode,
                limit_price=draft.target,
                reduce_only=True,
            )
        return BracketRequest(entry=entry_req, stop=stop_req, target=target_req)

    def _entry_for(self, card_id: UUID) -> OrderRecord:
        for record in self.orders.values():
            if record.trade_card_id == card_id and record.role == "entry" and is_open(record.state):
                return record
        raise KeyError(f"no open entry for card {card_id}")

    async def _drop_bracket(self, entry: OrderRecord) -> None:
        """No orphan stop or target is ever left behind (O3 step 5)."""
        if entry.bracket_id is None:
            return
        bracket = self.brackets.get(entry.bracket_id)
        if bracket is None:
            return
        for cid in (bracket.stop_client_order_id, bracket.target_client_order_id):
            if cid:
                await self.venue.cancel_order(cid)
                child = self.orders.get(cid)
                if child is not None and is_open(child.state):
                    await self._transition(child, "cancelled", cause="card")
        bracket.status = "closed"
        await self._flush_bracket(bracket)

    async def resize_children(self, bracket: BracketRecord) -> None:
        """Size the stop and target to what the entry has actually filled."""
        entry = self.orders.get(bracket.entry_client_order_id)
        if entry is None or entry.filled_contracts <= 0:
            return
        await self.venue.edit_bracket(
            EditBracketRequest(
                entry_client_order_id=bracket.entry_client_order_id,
                stop_size_contracts=entry.filled_contracts,
                target_size_contracts=entry.filled_contracts
                if bracket.target_client_order_id
                else None,
            )
        )
        await self.sync()

    async def _transition(
        self,
        record: OrderRecord,
        to_state: OrderState,
        *,
        cause: Cause,
        reason: str | None = None,
    ) -> None:
        """One state change, one ``order_transitions`` row, one audit row.

        An illegal transition raises and writes an audit row (O2). It is kept on
        ``illegal_transitions`` as well, so a test can assert the machine
        refused rather than having to catch the exception everywhere.
        """
        from_state = record.state
        if from_state == to_state:
            return
        try:
            assert_legal(record.client_order_id, from_state, to_state)
        except IllegalTransition as error:
            self.illegal_transitions.append(error)
            await self.audit.write(
                action="order.transition",
                subject_kind="order",
                subject_id=record.client_order_id,
                inputs={
                    "from": from_state,
                    "to": to_state,
                    "illegal": True,
                    "cause": cause,
                },
                payload={"order": record.client_order_id},
            )
            raise

        record.state = to_state
        record.state_reason = reason
        at = self._now()

        # The row, then the transition, then the audit row — in that order and
        # on one connection, because `order_transitions.order_id` is resolved
        # from `orders` by the Fortitude id, so the order row has to be there
        # first. Rule 6: all three are the caller's single transaction.
        if self.journal is not None:
            await self.journal.upsert_order(record)
            await self.journal.insert_transition(
                record, from_state=from_state, to_state=to_state, cause=cause, at=at
            )

        await self.audit.write(
            action="order.transition",
            subject_kind="order",
            subject_id=record.client_order_id,
            inputs={
                "from": from_state,
                "to": to_state,
                "cause": cause,
                "reason": reason,
                "filled": record.filled_contracts,
            },
            payload={"order": record.client_order_id, "state": to_state},
        )

    async def _record_risk(self, card: Card, decision: RiskDecision) -> None:
        """``risk_checks`` plus audit, for both phases (rule 5 and rule 6)."""
        self.risk_rows.append(
            {
                "trade_card_id": str(card.id),
                "phase": decision.phase,
                "passed": decision.passed,
                "results": decision.as_json(),
                "intent_digest_16": decision.intent_digest.hex()[:16],
                "engine_version": decision.engine_version,
            }
        )
        if self.journal is not None:
            # `record_risk_checks` writes its own audit row, and the full
            # 64-character digest, which cannot go in one (see persistence.py).
            await self.journal.record_risk_checks(trade_card_id=card.id, decision=decision)
            return
        await self.audit.write(
            action="risk.checked",
            subject_kind="trade_card",
            subject_id=str(card.id),
            inputs={
                "phase": decision.phase,
                "passed": decision.passed,
                "codes": list(decision.codes),
                "intent_digest_16": decision.intent_digest.hex()[:16],
                "engine_version": decision.engine_version,
            },
            payload={"results": decision.as_json()},
        )

    # ------------------------------------------------------------------
    # the journal (RECONCILE item 4)
    # ------------------------------------------------------------------
    async def _flush_bracket(self, bracket: BracketRecord) -> None:
        """The ``brackets`` row, then the ``orders.bracket_id`` that points at it.

        In that order, because ``orders.bracket_id`` is a foreign key: writing
        the order first would reference a bracket that does not exist yet.
        ``upsert_bracket`` resolves all three legs from ``orders`` by their
        Fortitude ids, so the entry row has to be there — which it is, because
        every record reaches the journal through ``_transition`` first.
        """
        if self.journal is None:
            return
        await self.journal.upsert_bracket(bracket)
        for cid in (
            bracket.entry_client_order_id,
            bracket.stop_client_order_id,
            bracket.target_client_order_id,
        ):
            record = self.orders.get(cid) if cid else None
            if record is not None and record.bracket_id == bracket.id:
                await self.journal.upsert_order(record)

    async def ingest_fills(self, *, since: datetime | None = None) -> list[VenueFill]:
        """Pull the venue's fills, write them, and move each position on.

        Every figure a closed trade is judged on comes from here, which is why
        it is one method and not three: a fill changes ``fills``, the position's
        running cost and — on the fill that takes the size to zero — the five
        columns Module 6's net result reads. Doing them separately is how one of
        them ends up written and another not.

        Idempotent on ``venue_fill_id`` twice over: ``fills`` has
        ``on conflict do nothing`` and :class:`TradeResult` keeps its own seen
        set, because O4's whole point is that the event stream and the
        ten-second reconcile deliver the same fill and neither may charge the
        fee again.
        """
        cursor = since or _EPOCH
        fills: list[VenueFill] = await self.venue.fills_since(cursor)
        applied: list[VenueFill] = []
        entries_filled: dict[str, OrderRecord] = {}

        for fill in sorted(fills, key=lambda f: (f.ts, f.venue_fill_id)):
            if fill.venue_fill_id in self.fills_seen:
                continue
            self.fills_seen.add(fill.venue_fill_id)
            applied.append(fill)

            order = self.orders.get(fill.client_order_id)
            if self.journal is not None:
                await self.journal.record_fill(
                    client_order_id=fill.client_order_id,
                    venue_fill_id=fill.venue_fill_id,
                    price=fill.price,
                    size_contracts=fill.size_contracts,
                    fee_usd=fill.fee_usd,
                    fee_paise=fill.fee_paise,
                    gst_paise=fill.gst_paise,
                    liquidity=fill.liquidity,
                    fx_rate=fill.fx_rate,
                    ts=fill.ts,
                )
            was_open = self._is_open(fill.instrument_id)
            await self._apply_to_result(fill, order)
            if order is not None and order.role == "entry":
                entries_filled[order.client_order_id] = order
            elif was_open and not self._is_open(fill.instrument_id):
                await self._alert_close(fill)

        # One "filled" alert per entry, after all of this pass's fills, so an
        # entry that walked two book levels is one alert with both fills' fees.
        for entry in entries_filled.values():
            await self._alert_filled(entry)

        await self._mark_protected()
        await self._flush_wallet()
        return applied

    # ------------------------------------------------------------------
    # N1: the alerts a fill raises, in the fill's own transaction
    # ------------------------------------------------------------------
    def _is_open(self, instrument_id: UUID) -> bool:
        result = self.results.get(instrument_id)
        return result is not None and result.is_open

    def _name(self, instrument_id: UUID) -> str:
        spec = self.specs.get(instrument_id)
        return spec.display_name if spec is not None else "Your trade"

    async def _raise(self, draft: AlertDraft) -> None:
        if self.journal is None:
            return
        await self.journal.raise_alert(
            kind=draft.kind,
            title=draft.title,
            body=draft.body,
            deep_link=draft.deep_link,
            dedupe_key=draft.dedupe_key,
            payload=draft.payload,
            critical=draft.critical,
            ignores_quiet_hours=draft.ignores_quiet_hours,
            at=self._now(),
        )

    async def _alert_filled(self, entry: OrderRecord) -> None:
        result = self.results.get(entry.instrument_id)
        if result is None or not result.is_open:
            return
        await self._raise(
            filled_alert(
                client_order_id=entry.client_order_id,
                name=self._name(entry.instrument_id),
                side=entry.side,
                result=result,
            )
        )

    async def _alert_close(self, fill: VenueFill) -> None:
        """A stop, a target or a forced close took the position to zero."""
        result = self.results.get(fill.instrument_id)
        if result is None:
            return
        bracket = (
            self.brackets.get(result.protecting_bracket_id)
            if result.protecting_bracket_id is not None
            else None
        )
        entry_cid = bracket.entry_client_order_id if bracket is not None else fill.client_order_id
        draft = close_alert(
            entry_client_order_id=entry_cid,
            closing_client_order_id=fill.client_order_id,
            name=self._name(fill.instrument_id),
            result=result,
        )
        if draft is not None:
            await self._raise(draft)

    async def _mark_protected(self) -> None:
        """Carry the bracket's confirmed stop onto the position row.

        ``TradeResult.protected`` had no writer: the bracket knew its stop was
        confirmed and ``positions.protected`` stayed false, so a screen reading
        the position would call a protected trade naked. A position is
        protected exactly when its bracket is ``stop_confirmed`` (R5).
        """
        for bracket in self.brackets.values():
            entry = self.orders.get(bracket.entry_client_order_id)
            result = self.results.get(entry.instrument_id) if entry is not None else None
            if result is None or not result.is_open or result.protecting_bracket_id != bracket.id:
                continue
            protected = bracket.status == "stop_confirmed"
            if result.protected != protected:
                result.protected = protected
                if self.journal is not None:
                    await self.journal.upsert_position(result)

    async def _apply_to_result(self, fill: VenueFill, order: OrderRecord | None) -> None:
        """Fold one fill into the position's running result, and persist it.

        A fill whose order the engine has never heard of still moves the
        position: that is a position opened outside Fortitude, and pretending it
        did not happen is how a naked position goes unnoticed. ``is_foreign`` is
        set on the row so check 1 refuses new entries on that instrument, which
        is the reconciler's ``FOREIGN_POSITION`` drift seen from the other side.
        """
        spec = self.specs.get(fill.instrument_id)
        if spec is None:
            # No spec means no contract value, so no rupee figure can be
            # computed. Fail closed and leave it to the reconciler to shout.
            return

        result = self.results.get(fill.instrument_id)
        if result is None or not result.is_open:
            result = TradeResult(user_id=self.user_id, instrument_id=fill.instrument_id)
            card = self.cards.get(order.trade_card_id) if order and order.trade_card_id else None
            if card is not None:
                # Whose trade it is: a run's losses count against that run.
                result.owner_kind = card.draft.owner_kind
                result.owner_id = card.draft.owner_id
            self.results[fill.instrument_id] = result

        if order is None:
            result.is_foreign = True
            side: Literal["long", "short"] = "long" if fill.size_contracts > 0 else "short"
            role: OrderRole = "close"
            cause: Cause = "venue"
        else:
            side = order.side
            role = order.role
            cause = order.cause
            if order.bracket_id is not None and role == "entry":
                result.protecting_bracket_id = order.bracket_id
            result.leverage = order.leverage
            if role == "entry":
                result.margin_mode = order.margin_mode

        realised_before = int(result.realised_paise)
        applied = result.apply_fill(
            fill, side=side, role=role, cause=cause, contract_value=spec.contract_value
        )
        if not applied:
            return

        if self.journal is None:
            return
        if result.is_open:
            await self.journal.upsert_position(result)
        else:
            # The open row has to exist before it can be closed: a liquidation
            # can be the very first fill the engine sees after a restart.
            await self.journal.upsert_position(result)
            await self.journal.close_position(result)
            # K2, in the same transaction as the close it follows from. Judged on
            # the closing fill, so a stop filled in pieces is one stop-out.
            stopout = classify_stopout(
                role=role,
                liquidity=fill.liquidity,
                realised_paise=Paise(int(result.realised_paise) - realised_before),
            )
            if stopout.is_stopout:
                await self.journal.record_stopout(
                    instrument_id=fill.instrument_id, at=fill.ts, counts=stopout.counts
                )

    async def _flush_wallet(self) -> None:
        """Append whatever the venue has added to its ledger since last time.

        The paper wallet lived in ``PaperVenue._ledger`` and did not survive a
        restart, which RECONCILE item 1 called the biggest functional
        consequence of the missing migration. 0022's ``paper_ledger`` and
        ``funding_charges`` are append-only, so a cursor over the venue's own
        lists is the whole of it — and ``funding_charges`` is keyed on
        ``(user, instrument, interval_end)`` so a replayed settlement is a
        no-op rather than a second charge.
        """
        if self.journal is None:
            return
        ledger = getattr(self.venue, "ledger", None)
        if callable(ledger):
            rows = ledger()
            if len(rows) > self.ledger_cursor:
                self.ledger_cursor += await self.journal.append_ledger(rows[self.ledger_cursor :])
        charges = getattr(self.venue, "funding_charges", None)
        if callable(charges):
            settled = charges()
            if len(settled) > self.funding_cursor:
                pending = settled[self.funding_cursor :]
                await self.journal.record_funding_charges(pending)
                self.funding_cursor = len(settled)
                for charge in pending:
                    result = self.results.get(charge.instrument_id)
                    if result is not None and result.is_open:
                        result.apply_funding(charge.amount_paise)
                        await self.journal.upsert_position(result)

    async def beat(self, service: str = "engine", *, detail: Any = None) -> None:
        """Say the engine is alive. The admin health panel reads the age.

        RECONCILE item 6c's second half: the panel shows "unknown" for paper
        fidelity, heartbeats and price age until the engine writes them. With no
        journal this does nothing, which is correct for the backtester.
        """
        if self.journal is None:
            return
        await self.journal.beat(service, at=self._now(), detail=detail or {})

    # ------------------------------------------------------------------
    # queries the reconciler and STOP use
    # ------------------------------------------------------------------
    def open_entries(self) -> list[OrderRecord]:
        return [
            record
            for record in self.orders.values()
            if record.role == "entry" and record.state in ("approved", "sent", "partly_filled")
        ]

    def unprotected_brackets(self) -> list[BracketRecord]:
        return [
            bracket
            for bracket in self.brackets.values()
            if bracket.status in ("pending", "resting", "stop_missing")
            and (entry := self.orders.get(bracket.entry_client_order_id)) is not None
            and entry.filled_contracts > 0
        ]

    def max_loss_of(self, card_id: UUID) -> Paise:
        return self.cards[card_id].draft.max_loss_paise

    def phase_rows(self, phase: Phase) -> list[dict[str, Any]]:
        return [row for row in self.risk_rows if row["phase"] == phase]
