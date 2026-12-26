"""Reconciliation every 10 seconds, and the unprotected-position sweep (O4).

The venue is the source of truth about orders, positions and the wallet. The
engine's rows are a cache of it, and this is what keeps the cache honest: it
pulls the venue's own state, applies whatever the event stream missed, and —
the part that matters — finds any position without a confirmed stop for its full
size and either gives it one or closes it, inside 30 seconds.

**Why a pull and not only a stream.** The event stream can drop mid-fill. If the
only path to "this entry filled" were the stream, a dropped event would leave an
unprotected position that nothing was looking for. Pulling makes the stream an
optimisation rather than a dependency.

**The second hand-cancelled stop.** K2 and O4 say a stop cancelled by hand is
re-placed once and he is alerted, and that a second cancellation pauses the
owner and asks him. R5 says no position without a stop. Both hold here: the
owner is paused and alerted on the second cancellation, **and** the position is
still closed if it is unprotected 30 seconds later. Asking him is not a reason
to leave a position naked.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Final, Literal
from uuid import UUID

from fortitude_engine.orders.engine import AuditSink, BracketRecord, OrderEngine
from fortitude_engine.orders.ids import id_day, mint
from fortitude_engine.stop.handler import OwnerRegistry
from fortitude_engine.venues import OrderRequest, VenueOrder

__all__ = [
    "RECONCILE_INTERVAL_SECONDS",
    "UNPROTECTED_GRACE_SECONDS",
    "Drift",
    "DriftKind",
    "ReconRun",
    "Reconciler",
]

#: O4: every 10 s per user.
RECONCILE_INTERVAL_SECONDS: Final = 10

#: O4: a position without a stop gets one, or is closed, within 30 s.
UNPROTECTED_GRACE_SECONDS: Final = 30

DriftKind = Literal[
    "MISSED_FILL",
    "MISSING_STOP",
    "QTY_MISMATCH",
    "UNKNOWN_ORDER",
    "LOST_ORDER",
    "FOREIGN_POSITION",
]


@dataclass(frozen=True, slots=True)
class Drift:
    """One disagreement between the engine and the venue."""

    kind: DriftKind
    subject: str
    detail: dict[str, object] = field(default_factory=dict)


@dataclass
class ReconRun:
    """One ``recon_runs`` row."""

    started_at: datetime
    drifts: list[Drift] = field(default_factory=list)
    fixed: bool = False
    stops_replaced: list[str] = field(default_factory=list)
    positions_closed: list[str] = field(default_factory=list)
    alerts: list[dict[str, object]] = field(default_factory=list)


class Reconciler:
    """One per user. ``run_once`` is what the 10-second loop calls."""

    def __init__(
        self,
        *,
        user_id: UUID,
        engine: OrderEngine,
        venue: Any,
        clock: Any,
        audit: AuditSink,
        owners: OwnerRegistry | None = None,
    ) -> None:
        self.user_id = user_id
        self.engine = engine
        self.venue = venue
        self.clock = clock
        self.audit = audit
        self.owners = owners
        self.runs: list[ReconRun] = []
        self._unprotected_since: dict[UUID, datetime] = {}

    async def run_once(self) -> ReconRun:
        run = ReconRun(started_at=self._now())

        before = {cid: record.filled_contracts for cid, record in self.engine.orders.items()}
        await self.engine.sync()
        for cid, record in self.engine.orders.items():
            if record.filled_contracts != before.get(cid, record.filled_contracts):
                run.drifts.append(
                    Drift(
                        kind="MISSED_FILL",
                        subject=cid,
                        detail={
                            "was": before.get(cid),
                            "now": record.filled_contracts,
                        },
                    )
                )

        await self._find_unknown_orders(run)
        await self._find_foreign_positions(run)
        await self._protect_or_close(run)

        run.fixed = bool(run.stops_replaced or run.positions_closed)
        self.runs.append(run)
        # O4 step 4: new entries are refused until one full reconcile has run.
        self.engine.boot_reconciled = True
        return run

    # ------------------------------------------------------------------
    async def _find_unknown_orders(self, run: ReconRun) -> None:
        """An order the venue has that we do not, and the other way round."""
        ours = set(self.engine.orders)
        for live in await self.venue.open_orders():
            if live.client_order_id not in ours:
                run.drifts.append(Drift(kind="UNKNOWN_ORDER", subject=live.client_order_id))
        for cid, record in self.engine.orders.items():
            if record.state in ("sent", "partly_filled"):
                live_order: VenueOrder | None = await self.venue.get_order_by_client_id(cid)
                if live_order is None:
                    run.drifts.append(Drift(kind="LOST_ORDER", subject=cid))
                elif live_order.filled_contracts != record.filled_contracts:
                    run.drifts.append(
                        Drift(
                            kind="QTY_MISMATCH",
                            subject=cid,
                            detail={
                                "ours": record.filled_contracts,
                                "venue": live_order.filled_contracts,
                            },
                        )
                    )

    async def _find_foreign_positions(self, run: ReconRun) -> None:
        """A position we never opened. The instrument is blocked, not traded."""
        known = {
            record.instrument_id
            for record in self.engine.orders.values()
            if record.filled_contracts
        }
        for position in await self.venue.positions():
            if position.instrument_id not in known:
                run.drifts.append(
                    Drift(
                        kind="FOREIGN_POSITION",
                        subject=str(position.instrument_id),
                        detail={"size": position.size_contracts},
                    )
                )

    # ------------------------------------------------------------------
    async def _protect_or_close(self, run: ReconRun) -> None:
        now = self._now()
        unprotected = self.engine.unprotected_brackets()
        live_ids = {bracket.id for bracket in unprotected}
        for bracket_id in list(self._unprotected_since):
            if bracket_id not in live_ids:
                del self._unprotected_since[bracket_id]

        for bracket in unprotected:
            first_seen = self._unprotected_since.setdefault(bracket.id, now)
            entry = self.engine.orders[bracket.entry_client_order_id]
            run.drifts.append(
                Drift(
                    kind="MISSING_STOP",
                    subject=bracket.entry_client_order_id,
                    detail={"filled": entry.filled_contracts},
                )
            )

            stop_price = self._stop_price_for(bracket)
            expired = (now - first_seen) >= timedelta(seconds=UNPROTECTED_GRACE_SECONDS)

            if bracket.stop_replaced_count >= 1:
                # A second cancellation. Pause the owner and tell him, and still
                # close if it is not protected by the grace deadline.
                await self._pause_and_alert(bracket, run)
                if expired:
                    await self._close_unprotected(bracket, run)
                continue

            if stop_price is None:
                await self._close_unprotected(bracket, run)
                continue

            placed = await self._place_protective_stop(bracket, stop_price, run)
            if not placed and expired:
                await self._close_unprotected(bracket, run)

    def _stop_price_for(self, bracket: BracketRecord) -> Decimal | None:
        """The card's stop. If it is gone, there is nothing safe to place (O4 Discuss 2)."""
        entry = self.engine.orders.get(bracket.entry_client_order_id)
        if entry is None or entry.trade_card_id is None:
            return None
        card = self.engine.cards.get(entry.trade_card_id)
        return card.draft.stop if card else None

    async def _place_protective_stop(
        self, bracket: BracketRecord, stop_price: Decimal, run: ReconRun
    ) -> bool:
        entry = self.engine.orders[bracket.entry_client_order_id]
        now = self._now()
        cid = mint(now, self.engine.sequencer.next_counter(id_day(now)), role="protective_stop")
        exit_side: Literal["long", "short"] = "short" if entry.side == "long" else "long"
        ack = await self.venue.place_order(
            OrderRequest(
                client_order_id=cid,
                user_id=self.user_id,
                instrument_id=entry.instrument_id,
                side=exit_side,
                role="protective_stop",
                order_type="stop_market",
                size_contracts=entry.filled_contracts,
                leverage=entry.leverage,
                margin_mode=entry.margin_mode,
                stop_price=stop_price,
                reduce_only=True,
            )
        )
        if not ack.accepted:
            return False

        bracket.stop_client_order_id = cid
        bracket.stop_replaced_count += 1
        bracket.status = "user_cancelled_once"
        run.stops_replaced.append(cid)
        await self.audit.write(
            action="stop.replaced",
            subject_kind="bracket",
            subject_id=str(bracket.id),
            inputs={"stop": cid, "price": str(stop_price), "size": entry.filled_contracts},
            payload={"bracket": str(bracket.id)},
        )
        run.alerts.append(
            {
                "kind": "stop.replaced",
                "critical": True,
                "message": "Your stop had gone, so we put it back.",
            }
        )
        await self.engine.sync()
        return True

    async def _pause_and_alert(self, bracket: BracketRecord, run: ReconRun) -> None:
        entry = self.engine.orders[bracket.entry_client_order_id]
        card = self.engine.cards.get(entry.trade_card_id) if entry.trade_card_id else None
        owner_id = card.draft.owner_id if card else None
        if owner_id is not None and self.owners is not None:
            self.owners.pause(owner_id)
        run.alerts.append(
            {
                "kind": "stop.missing",
                "critical": True,
                "message": "Your stop was removed twice. Trading is paused until you look.",
            }
        )
        await self.audit.write(
            action="stop.missing",
            subject_kind="bracket",
            subject_id=str(bracket.id),
            inputs={"cancellations": bracket.stop_replaced_count + 1, "paused": True},
            payload={"bracket": str(bracket.id)},
        )

    async def _close_unprotected(self, bracket: BracketRecord, run: ReconRun) -> None:
        """A reduce-only market close, and a critical alert that ignores quiet hours."""
        entry = self.engine.orders[bracket.entry_client_order_id]
        now = self._now()
        cid = mint(now, self.engine.sequencer.next_counter(id_day(now)), role="close")
        exit_side: Literal["long", "short"] = "short" if entry.side == "long" else "long"
        ack = await self.venue.place_order(
            OrderRequest(
                client_order_id=cid,
                user_id=self.user_id,
                instrument_id=entry.instrument_id,
                side=exit_side,
                role="close",
                order_type="market",
                size_contracts=entry.filled_contracts,
                leverage=entry.leverage,
                margin_mode=entry.margin_mode,
                reduce_only=True,
            )
        )
        if not ack.accepted:
            return
        bracket.status = "closed"
        run.positions_closed.append(cid)
        run.alerts.append(
            {
                "kind": "position.force_closed_unprotected",
                "critical": True,
                "message": "We closed your position because we couldn't protect it.",
            }
        )
        await self.audit.write(
            action="position.closed",
            subject_kind="position",
            subject_id=str(entry.instrument_id),
            inputs={"order": cid, "reason": "unprotected"},
            payload={"bracket": str(bracket.id)},
        )
        await self.engine.sync()

    def _now(self) -> datetime:
        now: datetime = self.clock.utc_now()
        return now
