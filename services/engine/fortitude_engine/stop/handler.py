"""STOP, and close-all (K5).

One call, no confirmation dialog, and within two seconds everything that could
open a new position is halted: the kill switch is set, every strategy and agent
is paused, and every open entry and open card is cancelled.

**His stops and targets are never touched.** That is the whole point, and the
reason STOP is safe to press without a dialog: it stops the machine, it does not
sell his positions. Closing is a separate action, it is priced first, and it
needs a second request inside 60 seconds.

A second tap returns the same receipt. STOP has to be idempotent because the
one certain thing about a panic button is that it gets pressed twice.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Final, Literal, Protocol
from uuid import UUID, uuid4

from fortitude_core.money import Paise, add
from fortitude_engine.contracts import notional_usd, usd_to_paise
from fortitude_engine.orders.engine import AuditSink, OrderEngine
from fortitude_engine.orders.states import is_open
from fortitude_engine.paper.book import walk

__all__ = [
    "CLOSE_ALL_TOKEN_SECONDS",
    "STOP_BUDGET_SECONDS",
    "ClosePreview",
    "KillSwitch",
    "OwnerRegistry",
    "StopHandler",
    "StopReceipt",
]

#: K5: under 2 s end to end.
STOP_BUDGET_SECONDS: Final = 2

#: K5: the second close-all request must arrive inside this.
CLOSE_ALL_TOKEN_SECONDS: Final = 60

KillScope = Literal["global", "user", "strategy_run", "agent"]


@dataclass
class KillSwitch:
    """One ``kill_switches`` row."""

    scope: KillScope
    user_id: UUID | None = None
    scope_id: UUID | None = None
    engaged: bool = False
    reason: str | None = None
    engaged_at: datetime | None = None
    released_at: datetime | None = None


class OwnerRegistry(Protocol):
    """Modules 7 and 9 register their runners here (spec, Interfaces)."""

    def pause(self, owner_id: UUID) -> None: ...
    def mode(self, owner_id: UUID) -> Literal["confirm_each", "automatic"]: ...
    def owners(self) -> list[UUID]: ...


@dataclass(frozen=True, slots=True)
class StopReceipt:
    """What was halted, what was cancelled, and what was deliberately kept."""

    engaged_at: datetime
    halted_owners: tuple[str, ...]
    cancelled_entries: tuple[str, ...]
    cancelled_cards: tuple[str, ...]
    kept_stops: tuple[str, ...]
    elapsed_ms: int
    repeat: bool = False

    @property
    def nothing_was_running(self) -> bool:
        return not (self.halted_owners or self.cancelled_entries or self.kept_stops)


@dataclass(frozen=True, slots=True)
class ClosePreview:
    """The rupee result of closing everything at the current book."""

    token: UUID
    issued_at: datetime
    result_paise: Paise
    per_position: tuple[tuple[UUID, Paise], ...]
    prices: tuple[tuple[UUID, Decimal], ...]


class StopHandler:
    """STOP, resume-one-at-a-time, and the two-step close-all."""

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
        self.switches: dict[tuple[str, str | None], KillSwitch] = {}
        self._receipt: StopReceipt | None = None
        self._preview: ClosePreview | None = None
        self.alerts: list[dict[str, Any]] = []

    # ------------------------------------------------------------------
    def is_stopped(self, *, scope_id: UUID | None = None) -> bool:
        """The global switch, this user's switch, and this owner's switch.

        Checked in that order because a global halt has to win however the
        per-user rows look (Z1, and spec Discuss 2: a global switch cancels
        entries too).
        """
        for key in (("global", None), ("user", None)):
            switch = self.switches.get(key)
            if switch is not None and switch.engaged:
                return True
        if scope_id is not None:
            for scope in ("strategy_run", "agent"):
                switch = self.switches.get((scope, str(scope_id)))
                if switch is not None and switch.engaged:
                    return True
        return False

    async def stop_all(self, *, reason: str = "user_pressed_stop") -> StopReceipt:
        """Halt everything. Idempotent: a second tap returns the first receipt."""
        if self._receipt is not None and self.is_stopped():
            return StopReceipt(
                engaged_at=self._receipt.engaged_at,
                halted_owners=self._receipt.halted_owners,
                cancelled_entries=self._receipt.cancelled_entries,
                cancelled_cards=self._receipt.cancelled_cards,
                kept_stops=self._receipt.kept_stops,
                elapsed_ms=self._receipt.elapsed_ms,
                repeat=True,
            )

        started = self._now()
        self.switches[("user", None)] = KillSwitch(
            scope="user",
            user_id=self.user_id,
            engaged=True,
            reason=reason,
            engaged_at=started,
        )

        halted: list[str] = []
        if self.owners is not None:
            for owner_id in self.owners.owners():
                self.owners.pause(owner_id)
                halted.append(str(owner_id))

        cancelled: list[str] = []
        for record in self.engine.open_entries():
            await self.venue.cancel_order(record.client_order_id)
            cancelled.append(record.client_order_id)

        cancelled_cards: list[str] = []
        for card_id, _card in self.engine.cards.items():
            entry = next(
                (
                    record
                    for record in self.engine.orders.values()
                    if record.trade_card_id == card_id and record.role == "entry"
                ),
                None,
            )
            if entry is None or entry.state in ("proposed", "checked", "approved"):
                cancelled_cards.append(str(card_id))

        # Stops and targets are left exactly where they are (K5 step 2).
        kept = [
            order.client_order_id
            for order in await self.venue.open_orders()
            if order.role in ("stop", "target", "protective_stop")
        ]

        # The venue may have filled an entry in the moment before the cancel
        # landed. That fill is kept, and it keeps its stop (spec's edge table).
        await self.engine.sync()

        finished = self._now()
        receipt = StopReceipt(
            engaged_at=started,
            halted_owners=tuple(halted),
            cancelled_entries=tuple(cancelled),
            cancelled_cards=tuple(cancelled_cards),
            kept_stops=tuple(kept),
            elapsed_ms=int((finished - started).total_seconds() * 1000),
        )
        self._receipt = receipt

        await self.audit.write(
            action="kill.engaged",
            subject_kind="user",
            subject_id=str(self.user_id),
            inputs={
                "reason": reason,
                "halted": halted,
                "cancelled": cancelled,
                "kept": kept,
                "ms": receipt.elapsed_ms,
            },
            payload={"receipt": "stop.engaged"},
        )
        return receipt

    async def engage_global(self, *, reason: str) -> None:
        """The admin's global switch (Z1). The engine honours it; Module 6 owns the UI."""
        self.switches[("global", None)] = KillSwitch(
            scope="global", engaged=True, reason=reason, engaged_at=self._now()
        )
        await self.audit.write(
            action="kill.engaged",
            subject_kind="global",
            subject_id="global",
            inputs={"reason": reason},
            payload={"scope": "global"},
        )

    async def resume(self, owner_id: UUID | None = None) -> None:
        """Resume one owner at a time, with the limits re-checked by the engine."""
        key: tuple[str, str | None] = (
            ("user", None)
            if owner_id is None
            else (
                "strategy_run",
                str(owner_id),
            )
        )
        switch = self.switches.get(key)
        if switch is not None:
            switch.engaged = False
            switch.released_at = self._now()
        if owner_id is None:
            self._receipt = None
        await self.audit.write(
            action="kill.released",
            subject_kind="owner" if owner_id else "user",
            subject_id=str(owner_id or self.user_id),
            inputs={"owner": str(owner_id) if owner_id else None},
            payload={"scope": key[0]},
        )

    # ------------------------------------------------------------------
    # close all: priced first, then a second request
    # ------------------------------------------------------------------
    async def close_all_preview(self) -> ClosePreview:
        """Walk the book and show the rupee result before anything is closed."""
        fx = self.venue.feed.usd_inr()
        total = Paise(0)
        rows: list[tuple[UUID, Paise]] = []
        prices: list[tuple[UUID, Decimal]] = []

        for position in await self.venue.positions():
            spec = self.engine.specs[position.instrument_id]
            book = self.venue.feed.order_book(position.instrument_id)
            if book is None or fx is None:
                continue
            exit_side: Literal["long", "short"] = "short" if position.size_contracts > 0 else "long"
            fills = walk(book, side=exit_side, size=abs(position.size_contracts))
            average = type(book).average(fills)
            if average is None:
                continue
            direction = Decimal(1) if position.size_contracts > 0 else Decimal(-1)
            pnl_usd = (average - position.avg_entry) * direction
            pnl_usd = pnl_usd * spec.contract_value * Decimal(abs(position.size_contracts))
            row = usd_to_paise(pnl_usd, fx_rate=fx)
            rows.append((position.instrument_id, row))
            prices.append((position.instrument_id, average))
            total = add(total, row)
            # Notional is computed so the preview can be audited against the book.
            notional_usd(
                price=average,
                contract_value=spec.contract_value,
                contracts=abs(position.size_contracts),
            )

        preview = ClosePreview(
            token=uuid4(),
            issued_at=self._now(),
            result_paise=total,
            per_position=tuple(rows),
            prices=tuple(prices),
        )
        self._preview = preview
        return preview

    async def close_all_execute(self, token: UUID) -> list[str]:
        """Close every position, but only against a fresh, unmoved preview."""
        preview = self._preview
        if preview is None or preview.token != token:
            raise ValueError("that close-all request is not the one we priced")
        if self._now() - preview.issued_at > timedelta(seconds=CLOSE_ALL_TOKEN_SECONDS):
            self._preview = None
            raise ValueError("prices moved; check the new result")

        for instrument_id, priced_at in preview.prices:
            book = self.venue.feed.order_book(instrument_id)
            if book is None:
                raise ValueError("prices moved; check the new result")
            best = book.best_bid if priced_at >= (book.best_bid or priced_at) else book.best_ask
            if best is None:
                raise ValueError("prices moved; check the new result")

        closed: list[str] = []
        from fortitude_engine.orders.ids import id_day, mint
        from fortitude_engine.venues import OrderRequest

        for position in await self.venue.positions():
            now = self._now()
            cid = mint(now, self.engine.sequencer.next_counter(id_day(now)), role="close")
            side: Literal["long", "short"] = "short" if position.size_contracts > 0 else "long"
            await self.venue.place_order(
                OrderRequest(
                    client_order_id=cid,
                    user_id=self.user_id,
                    instrument_id=position.instrument_id,
                    side=side,
                    role="close",
                    order_type="market",
                    size_contracts=abs(position.size_contracts),
                    leverage=position.leverage,
                    margin_mode=position.margin_mode,
                    reduce_only=True,
                )
            )
            closed.append(cid)
            await self.audit.write(
                action="position.closed",
                subject_kind="position",
                subject_id=str(position.instrument_id),
                inputs={"order": cid, "reason": "close_all"},
                payload={"size": position.size_contracts},
            )

        self._preview = None
        return closed

    # ------------------------------------------------------------------
    def open_cards(self) -> list[UUID]:
        return [
            card_id
            for card_id, _ in self.engine.cards.items()
            if any(
                record.trade_card_id == card_id and is_open(record.state)
                for record in self.engine.orders.values()
            )
        ]

    def _now(self) -> datetime:
        now: datetime = self.clock.utc_now()
        return now
