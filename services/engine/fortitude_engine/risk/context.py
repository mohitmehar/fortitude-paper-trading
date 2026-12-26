"""Assembling the two figures the risk context used to be handed.

RECONCILE item 6. ``market_open`` and ``instrument_owner`` were ``RiskContext``
parameters because ``fortitude_core.market_hours`` did not exist when Module 2
was written and ``instrument_owners`` had no reader. Both exist now, so both are
computed here and neither has a default.

The split follows ``fortitude_core.market_hours``' own: :func:`gate_for` is pure
over (profile, instant, calendar), so a holiday, a half day and a Sunday evening
are ordinary unit tests; :func:`load_holidays` and
:func:`load_instrument_owner` are the two queries, and they take a connection
rather than an engine so the gate a context is built from is what the caller's
transaction can see.

**Fail closed, and only for entries.** ``market_status`` raises on a profile it
does not know, which is correct for a pure function and wrong here: an exception
while assembling a context would take the exits down with the entries. So an
unknown profile becomes a shut gate with the reason on it, check 1 blocks the
entry, and :func:`fortitude_engine.risk.check` leaves exits alone because
``IntentDraft.is_exit`` short-circuits ahead of check 1.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from fortitude_core.market_hours import MarketHolidays, calendar_from_rows, market_status
from fortitude_engine.contracts import InstrumentSpec
from fortitude_engine.risk.types import InstrumentGate, OwnerKind

__all__ = [
    "NYSE",
    "claim_instrument",
    "gate_for",
    "load_gate",
    "load_holidays",
    "load_instrument_owner",
]

NYSE: Final = "NYSE"
"""The one market in ``market_holidays`` (0007's CHECK).

Both US-session profiles follow it: silver and oil track American funds, so they
stop when the fund stops, and the five stock perps are the funds' own session.
"""


def gate_for(
    spec: InstrumentSpec,
    *,
    at: datetime,
    holidays: MarketHolidays,
    instrument_owner: tuple[OwnerKind, UUID | None] | None = None,
) -> InstrumentGate:
    """Is ``spec``'s market open at ``at``, given ``holidays``.

    ``holidays`` is required rather than defaulted: an empty calendar is right
    for ``gold_24x5`` and ``always`` and **wrong for ``us_equity``**, where it
    makes every NYSE holiday read as a normal trading day. A default here would
    be the fail-open behaviour this module exists to remove.
    """
    try:
        status = market_status(spec.market_hours_profile, at, holidays)
    except ValueError as unknown_profile:
        return InstrumentGate.shut(detail=str(unknown_profile))

    return InstrumentGate(
        market_open=status.open,
        instrument_owner=instrument_owner,
        closed_reason=status.reason,
        next_open_utc=status.next_open_utc,
        next_close_utc=status.next_close_utc,
    )


async def load_holidays(conn: AsyncConnection, *, market: str = NYSE) -> MarketHolidays:
    """The ``market_holidays`` rows for one market, as a calendar.

    Every row, not a window: the table is a few hundred rows for the whole
    decade, and a window would have to be wide enough for
    ``_next_us_open``'s ten-day search anyway.
    """
    result = await conn.execute(
        text(
            """
            select date, kind, close_time_local
              from market_holidays
             where market = :market
             order by date
            """
        ),
        {"market": market},
    )
    return calendar_from_rows((row.date, row.kind, row.close_time_local) for row in result.all())


async def load_instrument_owner(
    conn: AsyncConnection,
    *,
    user_id: UUID,
    instrument_id: UUID,
    env: str = "paper",
) -> tuple[OwnerKind, UUID | None] | None:
    """Who is trading this instrument, or ``None`` if nobody is.

    Risk check R1 is one owner per instrument: a manual trade and a strategy run
    fighting over the same instrument is how a stop gets cancelled by something
    that did not place it. ``None`` means the instrument is free, which is a
    different answer from "owned by nobody" — hence the nullable ``owner_id``
    inside the tuple rather than a nullable tuple for the manual case.
    """
    result = await conn.execute(
        text(
            """
            select owner_kind, owner_id
              from instrument_owners
             where user_id = :user_id
               and instrument_id = :instrument_id
               and env = :env
            """
        ),
        {"user_id": user_id, "instrument_id": instrument_id, "env": env},
    )
    row: Any = result.first()
    if row is None:
        return None
    owner_kind: OwnerKind = row.owner_kind
    return (owner_kind, row.owner_id)


async def load_gate(
    conn: AsyncConnection,
    spec: InstrumentSpec,
    *,
    at: datetime,
    user_id: UUID,
    env: str = "paper",
    holidays: MarketHolidays | None = None,
) -> InstrumentGate:
    """Both halves in one call, for a caller that has one instrument in hand.

    ``holidays`` may be passed when the caller already has the calendar — the
    reconciler loops over eight instruments every ten seconds and should read
    ``market_holidays`` once, not eight times.
    """
    calendar = holidays if holidays is not None else await load_holidays(conn)
    owner = await load_instrument_owner(
        conn, user_id=user_id, instrument_id=spec.instrument_id, env=env
    )
    return gate_for(spec, at=at, holidays=calendar, instrument_owner=owner)


async def claim_instrument(
    conn: AsyncConnection,
    *,
    user_id: UUID,
    instrument_id: UUID,
    owner_kind: OwnerKind,
    owner_id: UUID | None,
    env: str = "paper",
) -> tuple[OwnerKind, UUID | None]:
    """Take ownership of an instrument, or report who already holds it.

    The primary key is ``(user_id, env, instrument_id)``, so this is one
    statement and the database settles the race rather than the engine reading
    and then writing. The pair returned is the owner **after** the call: when it
    is not the one asked for, something else got there first, and check 1
    refuses the entry on the next pass with ``WRONG_OWNER``.

    A claim is given back by :func:`release_idle_instruments` once nothing is
    open on the market (ADR 0015). ``fortitude_system`` still has no DELETE here.
    """
    await conn.execute(
        text(
            """
            insert into instrument_owners
              (user_id, env, instrument_id, owner_kind, owner_id)
            values (:user_id, :env, :instrument_id, :owner_kind, :owner_id)
            on conflict (user_id, env, instrument_id) do nothing
            """
        ),
        {
            "user_id": user_id,
            "env": env,
            "instrument_id": instrument_id,
            "owner_kind": owner_kind,
            "owner_id": owner_id,
        },
    )
    held = await load_instrument_owner(conn, user_id=user_id, instrument_id=instrument_id, env=env)
    # The row was either inserted just now or already there, so it exists.
    assert held is not None
    return held


async def release_idle_instruments(conn: AsyncConnection, *, user_id: UUID) -> None:
    """Give back every market this trader has nothing open on (ADR 0015).

    ``app.release_idle_instruments`` is the only way a claim is removed: it can
    drop one only when no open position and no live entry stands behind it.
    """
    await conn.execute(
        text("select app.release_idle_instruments(:u, :env)"), {"u": user_id, "env": "paper"}
    )
