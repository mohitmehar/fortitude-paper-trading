"""Rebuild a paper session's open positions and stops from the database.

``PaperVenue`` lives in memory. ``restore_ledger`` brought the *cash* back after
a restart but not the position, the stop or the target, so the database showed
exposure that the session did not know about: new entries were refused with
"catching up" forever, and - the part that matters - a stop the engine had
forgotten is a stop that never fires.

This reads what the journal wrote (``positions``, ``brackets``, ``orders``) and
puts it back: the position in the venue, the resting stop and target in the
venue, and the engine's own records beside them. It writes nothing except the
cancellation of an entry that never filled (see ``OrderEngine.restore``).

**Exits are never gated here (rule 11).** Nothing in this module consults the
price feed, the risk context or the clock for a decision. A restored stop is
simply resting; the venue's next ``poll`` compares its trigger with the first
mark it sees, which is exactly a gap (D7), and fires it if the price already
went through. A failure to recover is raised to the caller, which leaves the
session unbuilt so the next tick tries again; entries stay refused meanwhile
(``TradeService._unknown_exposure``), exits and reads do not.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any, Final, cast
from uuid import UUID

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from fortitude_core.money import Paise
from fortitude_engine.contracts import InstrumentSpec
from fortitude_engine.orders.engine import BracketRecord, OrderEngine, OrderRecord
from fortitude_engine.orders.result import TradeResult
from fortitude_engine.paper import PaperVenue
from fortitude_engine.venues import OrderRequest, VenueOrderState

__all__ = ["Recovered", "recover_session", "users_with_exposure"]

log = structlog.get_logger(__name__)

ENV: Final = "paper"

_OPEN: Final = frozenset({"approved", "sent", "partly_filled"})


@dataclass(slots=True)
class Recovered:
    """What came back, for the log and for the tests."""

    positions: list[UUID] = field(default_factory=list)
    stops: list[str] = field(default_factory=list)
    targets: list[str] = field(default_factory=list)
    entries_cancelled: list[str] = field(default_factory=list)
    unprotected: list[UUID] = field(default_factory=list)


async def users_with_exposure(conn: AsyncConnection) -> list[UUID]:
    """Every trader the database shows holding a paper position or a live entry.

    Only traders with a paper account: a position row with no account cannot be
    valued or closed (there is no wallet to settle into) and is left to whoever
    wrote it.
    """
    rows = (
        await conn.execute(
            text(
                """
                select user_id from (
                  select user_id from positions
                   where env = :env and closed_at is null and size_contracts <> 0
                  union
                  select user_id from orders
                   where env = :env and role = 'entry'
                     and state in ('approved', 'sent', 'partly_filled')
                ) exposed
                where exists (select 1 from paper_accounts a where a.user_id = exposed.user_id)
                order by user_id
                """
            ),
            {"env": ENV},
        )
    ).all()
    return [UUID(str(r.user_id)) for r in rows]


def _venue_state(row: Any) -> VenueOrderState:
    """What the venue should believe about an order the database has stored."""
    state = row.state
    if row.role == "entry":
        # An entry is never resumed (its stop and target were never placed):
        # fully filled stays filled, everything else is gone from the venue and
        # the engine cancels its record when it asks.
        if row.filled_contracts >= row.size_contracts:
            return "filled"
        return "rejected" if state == "rejected" else "cancelled"
    if state in _OPEN:
        return "partly_filled" if row.filled_contracts else "resting"
    if state in ("filled", "protected"):
        return "filled"
    if state == "rejected":
        return "rejected"
    return "cancelled"


def _request(row: Any) -> OrderRequest:
    return OrderRequest(
        client_order_id=row.client_order_id,
        user_id=UUID(str(row.user_id)),
        instrument_id=UUID(str(row.instrument_id)),
        side=row.side,
        role=row.role,
        order_type=row.order_type,
        size_contracts=int(row.size_contracts),
        leverage=row.leverage,
        limit_price=row.limit_price,
        stop_price=row.stop_price,
        reduce_only=bool(row.reduce_only),
        margin_mode=row.margin_mode,
    )


def _record(row: Any) -> OrderRecord:
    return OrderRecord(
        client_order_id=row.client_order_id,
        user_id=UUID(str(row.user_id)),
        trade_card_id=UUID(str(row.trade_card_id)) if row.trade_card_id else None,
        instrument_id=UUID(str(row.instrument_id)),
        role=row.role,
        side=row.side,
        order_type=row.order_type,
        size_contracts=int(row.size_contracts),
        leverage=row.leverage,
        margin_mode=row.margin_mode,
        state=row.state,
        filled_contracts=int(row.filled_contracts),
        limit_price=row.limit_price,
        stop_price=row.stop_price,
        reduce_only=bool(row.reduce_only),
        state_reason=row.state_reason,
        reprice_count=int(row.reprice_count),
        bracket_id=UUID(str(row.bracket_id)) if row.bracket_id else None,
        venue_order_id=row.venue_order_id,
        created_at=row.created_at,
        sent_at=row.sent_at,
        acked_at=row.acked_at,
    )


async def recover_session(
    conn: AsyncConnection,
    *,
    user_id: UUID,
    venue: PaperVenue,
    engine: OrderEngine,
    specs: Mapping[UUID, InstrumentSpec],
) -> Recovered:
    """Put the user's open positions, stops and targets back.

    Call once, on a venue whose ledger has just been restored and which holds
    nothing else. Raises on anything it cannot make sense of rather than
    guessing: a half-recovered book is worse than a refused one.
    """
    out = Recovered()

    positions = (
        await conn.execute(
            text(
                """
                select p.instrument_id, p.size_contracts, p.avg_entry, p.opened_at,
                       p.margin_mode, p.protecting_bracket_id, p.protected, p.is_foreign,
                       p.owner_kind, p.owner_id, p.peak_contracts, p.realised_paise,
                       p.fees_paise, p.gst_paise, p.funding_paise
                  from positions p
                 where p.user_id = :u and p.env = :env
                   and p.closed_at is null and p.size_contracts <> 0
                 order by p.opened_at
                """
            ),
            {"u": user_id, "env": ENV},
        )
    ).all()

    bracket_ids = [UUID(str(p.protecting_bracket_id)) for p in positions if p.protecting_bracket_id]
    order_rows = (
        await conn.execute(
            text(
                """
                select o.client_order_id, o.user_id, o.trade_card_id, o.bracket_id, o.role,
                       o.venue_order_id, o.instrument_id, o.side, o.order_type,
                       o.size_contracts, o.filled_contracts, o.limit_price, o.stop_price,
                       o.reduce_only, o.leverage, o.margin_mode, o.state, o.state_reason,
                       o.reprice_count, o.created_at, o.sent_at, o.acked_at
                  from orders o
                 where o.user_id = :u and o.env = :env
                   and ( o.bracket_id = any(cast(:bids as uuid[]))
                      or (o.role = 'entry' and o.state in ('approved', 'sent', 'partly_filled')) )
                 order by o.created_at, o.id
                """
            ),
            {"u": user_id, "env": ENV, "bids": bracket_ids},
        )
    ).all()
    bracket_rows = (
        await conn.execute(
            text(
                """
                select b.id, b.status, b.stop_qty, b.stop_confirmed_at, b.stop_replaced_count,
                       e.client_order_id as entry_cid, s.client_order_id as stop_cid,
                       t.client_order_id as target_cid
                  from brackets b
                  join orders e on e.id = b.entry_order_id
                  left join orders s on s.id = b.stop_order_id
                  left join orders t on t.id = b.target_order_id
                 where b.user_id = :u
                   and ( b.id = any(cast(:bids as uuid[]))
                      or e.state in ('approved', 'sent', 'partly_filled') )
                """
            ),
            {"u": user_id, "bids": bracket_ids},
        )
    ).all()

    by_cid = {r.client_order_id: r for r in order_rows}
    brackets = {UUID(str(b.id)): b for b in bracket_rows}

    # 1. Positions, into the venue.
    results: list[TradeResult] = []
    for p in positions:
        instrument_id = UUID(str(p.instrument_id))
        if instrument_id not in specs:
            raise RuntimeError(
                f"{user_id} holds {instrument_id} but there is no instrument spec for it; "
                "the position cannot be valued, so the session is not built"
            )
        bracket = (
            brackets.get(UUID(str(p.protecting_bracket_id))) if p.protecting_bracket_id else None
        )
        entry = by_cid.get(bracket.entry_cid) if bracket else None
        leverage: Decimal = entry.leverage if entry is not None else Decimal(1)
        venue.restore_position(
            instrument_id=instrument_id,
            size_contracts=int(p.size_contracts),
            avg_entry=p.avg_entry,
            leverage=leverage,
            opened_at=p.opened_at,
            margin_mode=p.margin_mode,
        )
        results.append(
            TradeResult(
                user_id=user_id,
                instrument_id=instrument_id,
                size_contracts=int(p.size_contracts),
                avg_entry=p.avg_entry,
                peak_contracts=int(p.peak_contracts or abs(int(p.size_contracts))),
                leverage=leverage,
                margin_mode=p.margin_mode,
                realised_paise=Paise(int(p.realised_paise)),
                fees_paise=Paise(int(p.fees_paise)),
                gst_paise=Paise(int(p.gst_paise)),
                funding_paise=Paise(int(p.funding_paise)),
                opened_at=p.opened_at,
                owner_kind=p.owner_kind,
                owner_id=UUID(str(p.owner_id)) if p.owner_id else None,
                protecting_bracket_id=(
                    UUID(str(p.protecting_bracket_id)) if p.protecting_bracket_id else None
                ),
                protected=bool(p.protected),
                is_foreign=bool(p.is_foreign),
            )
        )
        out.positions.append(instrument_id)
        if bracket is None or bracket.stop_cid is None:
            # Not fatal and not hidden: the reconciler's unprotected sweep gives
            # it a stop or closes it inside 30 s (O4).
            out.unprotected.append(instrument_id)

    # 2. Orders, into the venue.
    for row in order_rows:
        venue.restore_order(
            _request(row),
            venue_order_id=row.venue_order_id or f"restored-{row.client_order_id}",
            state=_venue_state(row),
            size_contracts=int(row.size_contracts),
            filled_contracts=int(row.filled_contracts),
            created_at=row.created_at,
        )
        if row.role == "stop" and row.state in _OPEN:
            out.stops.append(row.client_order_id)
        elif row.role == "target" and row.state in _OPEN:
            out.targets.append(row.client_order_id)
        elif (
            row.role == "entry" and row.state in _OPEN and row.filled_contracts < row.size_contracts
        ):
            out.entries_cancelled.append(row.client_order_id)

    for b in bracket_rows:
        if b.stop_cid is None or b.stop_cid not in by_cid:
            if b.status in ("pending", "resting"):
                # The entry never filled, so its stop was never placed and the
                # row would otherwise sit in `brackets_unprotected_idx` forever.
                await conn.execute(
                    text("update brackets set status = 'closed' where id = :b"), {"b": b.id}
                )
            continue
        venue.restore_bracket(
            entry_cid=b.entry_cid,
            stop=_request(by_cid[b.stop_cid]),
            target=_request(by_cid[b.target_cid]) if b.target_cid in by_cid else None,
        )

    # 3. Counters that must never go backwards.
    seq = (
        await conn.execute(
            text(
                """
                select coalesce(max(n), 0) as n from (
                  select substring(venue_order_id from '(\\d+)$')::bigint as n
                    from orders where user_id = :u and venue_order_id is not null
                  union all
                  select substring(venue_fill_id from '(\\d+)$')::bigint
                    from fills where user_id = :u
                ) ids
                """
            ),
            {"u": user_id},
        )
    ).scalar()
    venue.restore_sequence(int(seq or 0))

    settled = (
        await conn.execute(
            text(
                """
                select greatest(
                         (select max(at) from paper_ledger where user_id = :u),
                         (select max(interval_end) from funding_charges where user_id = :u)
                       ) as at
                """
            ),
            {"u": user_id},
        )
    ).scalar()
    if settled is not None and positions:
        venue.restore_funding_cursor(cast("datetime", settled))

    # 4. The engine's records, then let it resolve them through the venue.
    await engine.restore(
        orders=[_record(r) for r in order_rows],
        brackets=[
            BracketRecord(
                id=UUID(str(b.id)),
                user_id=user_id,
                entry_client_order_id=b.entry_cid,
                stop_client_order_id=b.stop_cid,
                target_client_order_id=b.target_cid,
                status=b.status,
                stop_qty=int(b.stop_qty),
                stop_confirmed_at=b.stop_confirmed_at,
                stop_replaced_count=int(b.stop_replaced_count),
            )
            for b in bracket_rows
            if b.stop_cid is not None
        ],
        results=results,
    )

    log.info(
        "recovery.session_restored",
        user_id=str(user_id),
        positions=len(out.positions),
        stops=len(out.stops),
        targets=len(out.targets),
        entries_cancelled=len(out.entries_cancelled),
        without_bracket=len(out.unprotected),
    )
    for instrument_id in out.unprotected:
        log.warning(
            "recovery.position_without_bracket",
            user_id=str(user_id),
            instrument_id=str(instrument_id),
        )
    return out
