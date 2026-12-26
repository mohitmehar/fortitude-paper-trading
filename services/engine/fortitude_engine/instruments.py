"""Reading ``instruments`` into the specs the engine computes from.

RECONCILE item 3. Module 2 carried ``DEFAULT_MAINTENANCE_MARGIN_RATE = 0.5%``
(Assumption) because ``instruments`` had no column for it. Migration 0019 added
``maintenance_margin_fraction``; this module is the wire, and the constant is
gone rather than demoted to a fallback.

**Why there is no fallback.** The liquidation price is
``E x (1 - 1/L + mmr)`` for a long, risk check 3 blocks when the forced close
sits nearer than three stop distances, and the paper venue force-closes at that
price. A wrong ``mmr`` therefore moves every liquidation price, every check-3
verdict and every forced close, in the same direction, invisibly. A default that
is right for one product and wrong for seven is worse than no number at all, so
a null column is a refusal (rule 11).

**Fail closed for entries, open for exits.** :func:`spec_from_row` raises, and
:func:`load_specs` catches per row: one instrument with no margin figure loses
its spec and nothing else does. No spec means no risk context, which means
:func:`fortitude_engine.risk.check` fails closed for that instrument — while the
other seven keep trading, exits included. A loader that raised for the whole
set would block exits on every instrument to protect entries on one, which is
the wrong way round.

``instruments_listed_needs_margin_fields`` (0019) means a null can only reach an
**unlisted** row, and check 1 already refuses those as ``NOT_LISTED``. That is
what makes skipping safe rather than merely convenient.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Final, Literal, cast
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from fortitude_engine.contracts import InstrumentSpec

__all__ = [
    "MAX_PLAUSIBLE_MAINTENANCE_MARGIN",
    "InstrumentLoad",
    "MissingMaintenanceMargin",
    "load_report_from_rows",
    "load_specs",
    "spec_from_row",
]

#: (Assumption) A maintenance margin above a fifth of notional would cap every
#: position at 5x by the venue's own arithmetic, which is the product's ceiling
#: rather than a margin tier. 0019's ``CHECK (<= 1)`` is the schema's backstop;
#: RECONCILE item 3 notes the real risk is a factor-of-100 misread of a
#: percentage, and a figure that large is what that looks like.
MAX_PLAUSIBLE_MAINTENANCE_MARGIN: Final = Decimal("0.2")

_PROFILES: Final = ("us_equity", "gold_24x5", "always")

#: Every column :class:`InstrumentSpec` is built from, named rather than
#: ``select *``: a column added to ``instruments`` by a later migration must not
#: change what this reads, and a column renamed under us should fail here.
_SELECT: Final = """
    select id, symbol, display_name, contract_value, tick_size, min_size_contracts,
           maker_fee_rate, taker_fee_rate, max_leverage_venue,
           maintenance_margin_fraction, funding_interval_hours,
           market_hours_profile, listed, contract_unit
      from instruments
     where venue = :venue and env = :env
"""


class MissingMaintenanceMargin(ValueError):
    """No usable ``maintenance_margin_fraction`` on this row.

    Raised rather than defaulted. The message names the symbol and says what
    the figure decides, because the next person to read it will be deciding
    whether to put a fallback back in.
    """


@dataclass(frozen=True, slots=True)
class InstrumentLoad:
    """What came back: the usable specs, and why each other row was not."""

    specs: Mapping[UUID, InstrumentSpec] = field(default_factory=dict)
    unusable: Mapping[UUID, str] = field(default_factory=dict)

    @property
    def usable_count(self) -> int:
        return len(self.specs)


def _decimal(value: Any, what: str, symbol: str) -> Decimal:
    """R10: no float reaches the sizing path, not even through a driver.

    psycopg returns ``numeric`` as ``Decimal`` already, so a float here means a
    row built in Python by something that should not have been.
    """
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return Decimal(value)
    raise MissingMaintenanceMargin(
        f"{symbol}: {what} came back as {type(value).__name__}, not Decimal; "
        "a float cannot hold a tick size or a margin fraction exactly (R10)"
    )


def _maintenance_margin(value: Any, symbol: str, *, listed: bool) -> Decimal:
    if value is None:
        listed_note = (
            " This row is `listed`, which instruments_listed_needs_margin_fields "
            "(0019) forbids, so that constraint has been dropped."
            if listed
            else ""
        )
        raise MissingMaintenanceMargin(
            f"{symbol}: instruments.maintenance_margin_fraction is null, so no "
            "liquidation price can be computed and no entry can be sized. There "
            "is deliberately no default: 0.5% was an Assumption, and a wrong "
            f"margin moves every liquidation price and every check-3 verdict.{listed_note}"
        )

    fraction = _decimal(value, "maintenance_margin_fraction", symbol)
    if not fraction.is_finite() or fraction <= 0 or fraction > 1:
        raise MissingMaintenanceMargin(
            f"{symbol}: maintenance_margin_fraction is {fraction}, which is not "
            "between 0 and 1. 0019 has a CHECK for this; reaching here means the "
            "venue's figure was read as a percentage when it is a fraction, or "
            "the other way round, and every margin is 100x out"
        )
    if fraction > MAX_PLAUSIBLE_MAINTENANCE_MARGIN:
        raise MissingMaintenanceMargin(
            f"{symbol}: maintenance_margin_fraction is {fraction}, which is "
            f"implausibly large — above {MAX_PLAUSIBLE_MAINTENANCE_MARGIN} the "
            "venue's own arithmetic caps the position below the product's 5x, so "
            "this is a misread payload rather than a margin tier"
        )
    return fraction


def spec_from_row(row: Mapping[str, Any]) -> InstrumentSpec:
    """One ``instruments`` row as the engine needs it.

    Pure. Raises :class:`MissingMaintenanceMargin` rather than returning a spec
    carrying a guessed margin.
    """
    symbol = str(row["symbol"])
    profile = str(row["market_hours_profile"])
    if profile not in _PROFILES:
        raise MissingMaintenanceMargin(
            f"{symbol}: market_hours_profile is {profile!r}, which is not one of "
            f"{_PROFILES}. fortitude_core.market_hours fails closed on an unknown "
            "profile, so an entry would be refused anyway; this says why"
        )

    return InstrumentSpec(
        instrument_id=cast("UUID", row["id"]),
        symbol=symbol,
        display_name=str(row["display_name"]),
        contract_value=_decimal(row["contract_value"], "contract_value", symbol),
        tick_size=_decimal(row["tick_size"], "tick_size", symbol),
        min_size_contracts=int(row["min_size_contracts"]),
        maker_fee_rate=_decimal(row["maker_fee_rate"], "maker_fee_rate", symbol),
        taker_fee_rate=_decimal(row["taker_fee_rate"], "taker_fee_rate", symbol),
        max_leverage_venue=_decimal(row["max_leverage_venue"], "max_leverage_venue", symbol),
        maintenance_margin_fraction=_maintenance_margin(
            row["maintenance_margin_fraction"], symbol, listed=bool(row["listed"])
        ),
        funding_interval_hours=int(row["funding_interval_hours"]),
        market_hours_profile=cast("Literal['us_equity', 'gold_24x5', 'always']", profile),
        listed=bool(row["listed"]),
        contract_unit=str(row.get("contract_unit") or ""),
    )


def load_report_from_rows(rows: Iterable[Mapping[str, Any]]) -> InstrumentLoad:
    """Build every spec that can be built, and say why each other row could not."""
    specs: dict[UUID, InstrumentSpec] = {}
    unusable: dict[UUID, str] = {}
    for row in rows:
        instrument_id = cast("UUID", row["id"])
        try:
            specs[instrument_id] = spec_from_row(row)
        except MissingMaintenanceMargin as refusal:
            unusable[instrument_id] = str(refusal)
    return InstrumentLoad(specs=specs, unusable=unusable)


async def load_specs(
    conn: AsyncConnection,
    *,
    env: str,
    venue: str = "delta_india",
) -> InstrumentLoad:
    """Read ``instruments`` on the caller's connection.

    Takes a connection rather than an engine for the same reason
    :class:`~fortitude_engine.orders.persistence.PostgresJournal` does: the
    caller owns the transaction, and the specs a risk context is assembled from
    should be the ones that transaction can see.

    ``env`` has **no default on purpose.** Every other ``env`` column in the
    schema allows ``'paper'``; ``instruments.env`` is the one that does not —
    its CHECK is ``('testnet', 'live')``, from before the pivot. So the engine's
    own ``ENV = 'paper'`` is not the right value here and a default of it would
    silently return no instruments at all, which reads as "nothing is
    tradeable". The caller states which product list it means. The
    inconsistency is written up in ``docs/schema-requests/module-2.md``.
    """
    result = await conn.execute(text(_SELECT), {"env": env, "venue": venue})
    rows: Sequence[Mapping[str, Any]] = [dict(row) for row in result.mappings()]
    return load_report_from_rows(rows)
