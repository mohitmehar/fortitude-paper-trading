"""Acts on what switched-on runs decided: the engine's half of ADR 0015.

The worker writes ``strategy_signals``; this loop is the only reader that does
anything with them. It has no order path of its own: an entry is a card built,
checked, approved and placed by :class:`TradeService`, and an exit is the trade
service's own close.

Each signal is one transaction under the trader's advisory lock. The signal row
is read again inside it, locked, and must still be ``pending``, so two loops, a
restart or a repeated pass act once.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Final
from uuid import UUID

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from fortitude_core.money import Paise, format_paise
from fortitude_core.timeutil import to_ist
from fortitude_engine.orders.approval import route_for
from fortitude_engine.orders.persistence import PostgresJournal
from fortitude_engine.trading.models import TradeRefusal
from fortitude_engine.trading.runs import (
    RunOwner,
    entry_deadline,
    load_run,
    settle_signal,
    wait_until,
)
from fortitude_engine.trading.service import TradeService

__all__ = ["SIGNAL_BATCH", "StrategyRunner"]

log = structlog.get_logger(__name__)

#: Signals looked at in one pass. (Assumption) Exits come first, so a queue of
#: entries can never hold one back.
SIGNAL_BATCH: Final = 200

NOTE_LATE: Final = "Skipped: live prices were not fresh in time, so it was too late to enter."
NOTE_STOPPED: Final = "Skipped: it was not running when the signal came."
NOTE_NO_MANDATE: Final = "Skipped: there is no signed permission to place trades for you."
NOTE_GONE: Final = "The trade was already closed."
NOTE_EXPIRED: Final = "You did not open it in time."
NOTE_FAILED: Final = "Skipped: this trade could not be placed."


class StrategyRunner:
    def __init__(self, trades: TradeService) -> None:
        self.trades = trades

    async def run_pass(self) -> int:
        """Settle every signal that is due. One failing is logged and does not stop the rest."""
        async with self.trades.db.writer() as conn:
            rows = (
                await conn.execute(
                    text(
                        "select id, user_id, kind from strategy_signals where status = 'pending' "
                        "order by (kind = 'exit') desc, decided_at, id limit :n"
                    ),
                    {"n": SIGNAL_BATCH},
                )
            ).all()
        settled = 0
        for row in rows:
            signal_id, user_id = UUID(str(row.id)), UUID(str(row.user_id))
            try:
                if row.kind == "exit":
                    settled += await self._exit(user_id, signal_id)
                else:
                    settled += await self._entry(user_id, signal_id)
            except TradeRefusal as refusal:
                settled += await self._refused(signal_id, row.kind, refusal)
            except Exception as error:
                # Left pending: an exit is tried again on the next pass, and an
                # entry until it is too late to enter.
                log.error(
                    "strategy_signal.failed",
                    signal=str(signal_id),
                    kind=row.kind,
                    error_type=type(error).__name__,
                    error=str(error),
                )
        await self._expire()
        return settled

    async def _locked(self, conn: AsyncConnection, signal_id: UUID) -> Any:
        """The signal, if it is still ours to act on."""
        return (
            await conn.execute(
                text(
                    "select * from strategy_signals where id = :id and status = 'pending' "
                    "for update"
                ),
                {"id": signal_id},
            )
        ).first()

    async def _run_of(self, conn: AsyncConnection, signal: Any, now: datetime) -> RunOwner | None:
        return await load_run(
            conn, user_id=UUID(str(signal.user_id)), run_id=UUID(str(signal.run_id)), now=now
        )

    # ------------------------------------------------------------------
    # entries
    # ------------------------------------------------------------------
    async def _entry(self, user_id: UUID, signal_id: UUID) -> int:
        trades = self.trades
        now = trades.now()
        async with (
            trades.db.writer() as conn,
            trades.trader(conn, user_id) as desk,
        ):
            signal = await self._locked(conn, signal_id)
            if signal is None:
                return 0
            run = await self._run_of(conn, signal, now)
            if run is None or not run.may_enter(now):
                await settle_signal(
                    conn, signal_id, "skipped", now=now, code="NOT_RUNNING", note=NOTE_STOPPED
                )
                return 1
            if now > entry_deadline(signal.decided_at, daily=run.daily):
                await settle_signal(
                    conn, signal_id, "skipped", now=now, code="LATE", note=NOTE_LATE
                )
                return 1
            if run.approval_mode == "confirm_each":
                await self._ask(conn, signal, run, now)
                return 1
            if run.mandate_id is None:
                await settle_signal(
                    conn, signal_id, "skipped", now=now, code="NO_MANDATE", note=NOTE_NO_MANDATE
                )
                return 1
            if not await desk.price_is_live(run.instrument_id):
                return 0  # tried again next pass, until it is too late

            card = await desk.build_for_run(signal, run)
            route = route_for(card.decision, mode=run.approval_mode)
            # Only what goes beyond his mandate is his to decide. A limit he signed
            # (trades a day, trades at once) is not a question: the entry is skipped.
            beyond = all(code.startswith("OUTSIDE_MANDATE") for code in card.decision.codes)
            if route.kind == "one_off_confirm" and beyond:
                await self._ask(conn, signal, run, now)
                return 1
            if route.kind != "straight_through" or card.card_id is None:
                await settle_signal(
                    conn,
                    signal_id,
                    "skipped",
                    now=now,
                    code=card.decision.codes[0] if card.decision.codes else "BLOCKED",
                    note=_skipped(card.decision.message),
                    card_id=card.card_id,
                )
                return 1
            placed = await desk.place_for_run(card.card_id, run)
            await settle_signal(
                conn,
                signal_id,
                "placed" if placed.placed else "skipped",
                now=now,
                code=placed.reason_code,
                note=None if placed.placed else _skipped(placed.block_message),
                card_id=card.card_id,
            )
            log.info(
                "strategy_signal.entry",
                signal=str(signal_id),
                run=str(run.run_id),
                placed=placed.placed,
                code=placed.reason_code,
            )
            return 1

    async def _ask(self, conn: AsyncConnection, signal: Any, run: RunOwner, now: datetime) -> None:
        """Wait for the trader, and tell them. The card is built when they open it."""
        until = wait_until(signal.decided_at, daily=run.daily)
        await settle_signal(conn, signal.id, "waiting", now=now, until=until)
        spec = await self.trades.spec_of(conn, run.instrument_id)
        name = spec.display_name if spec is not None else "Your market"
        verb = "buy" if signal.side == "long" else "sell"
        cap = int(run.limits.budget_paise) * run.limits.per_trade_loss_bps // 10_000
        most = min(cap, int(signal.risk_paise)) if signal.risk_paise else cap
        await PostgresJournal(conn, user_id=run.user_id).raise_alert(
            kind="strategy_signal",
            title=f"{name}: your {run.noun} says {verb}",
            body=(
                f"{run.name}. Most you can lose is {format_paise(Paise(most))}. "
                f"Open it before {to_ist(until):%H:%M} IST to decide."
            ),
            deep_link=f"/automate/review/{signal.id}",
            dedupe_key=f"strategy_signal:{signal.id}",
            payload={"signal": str(signal.id), "run": str(run.run_id)},
            critical=False,
            ignores_quiet_hours=False,
            at=now,
        )

    # ------------------------------------------------------------------
    # exits: never blocked by the feed, STOP, a pause or an expiry (rule 11)
    # ------------------------------------------------------------------
    async def _exit(self, user_id: UUID, signal_id: UUID) -> int:
        trades = self.trades
        now = trades.now()
        async with (
            trades.db.writer() as conn,
            trades.trader(conn, user_id) as desk,
        ):
            signal = await self._locked(conn, signal_id)
            if signal is None:
                return 0
            run = await self._run_of(conn, signal, now)
            left = None if run is None else await desk.close_for_run(run)
            if run is not None and left:
                return 0  # a thin book took part of it; the rest is tried again
            if run is None or left is None:
                await settle_signal(
                    conn, signal_id, "skipped", now=now, code="ALREADY_CLOSED", note=NOTE_GONE
                )
                return 1
            await settle_signal(conn, signal_id, "closed", now=now)
            log.info("strategy_signal.exit", signal=str(signal_id), run=str(run.run_id))
            return 1

    async def _refused(self, signal_id: UUID, kind: str, refusal: TradeRefusal) -> int:
        """The trade service would not start. An exit keeps trying; an entry is done
        unless the reason is one that passes by itself."""
        log.warning("strategy_signal.refused", signal=str(signal_id), kind=kind, code=refusal.code)
        if kind == "exit" or refusal.status == 503:
            return 0
        async with self.trades.db.writer() as conn:
            if await self._locked(conn, signal_id) is None:
                return 0
            await settle_signal(
                conn,
                signal_id,
                "skipped",
                now=self.trades.now(),
                code=refusal.code,
                note=_skipped(refusal.message),
            )
        return 1

    async def _expire(self) -> None:
        """Nobody opened it in time. One with a live card open keeps that card's life."""
        async with self.trades.db.writer() as conn:
            await conn.execute(
                text(
                    "update strategy_signals s set status = 'expired', settled_at = :now, "
                    "reason_code = 'NOT_OPENED', note = :n "
                    "where s.status = 'waiting' and s.wait_until <= :now and not exists ("
                    "  select 1 from trade_cards c where c.id = s.trade_card_id "
                    "  and c.status = 'awaiting_approval' and c.expires_at > :now)"
                ),
                {"now": self.trades.now(), "n": NOTE_EXPIRED},
            )


def _skipped(message: str | None) -> str:
    return f"Skipped: {message}" if message else NOTE_FAILED
