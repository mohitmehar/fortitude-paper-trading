"""The instrument catalogue: the eight beta instruments, and what makes one tradeable.

Spec 01's feature "Instrument catalogue, rupee contract maths and market hours".
The maths is in ``contracts.py`` and the calendar in ``market_hours.py``; this
module holds the catalogue itself and the two decisions that gate it:

1. **Is this product one of ours, and is the product list still the one we
   checked?** :func:`plan_sync`. A renamed or vanished symbol fails the sync
   and the old specs are kept, because the alternative is adopting an
   instrument nobody has looked at.
2. **Is it tradeable right now?** :func:`listing_decision`. An instrument is
   ``listed`` only with a tight enough book and the margin fields a liquidation
   price needs.

Both are pure functions over data the adapter fetched, with no database and no
network, so the cases that matter — a book that widened, a symbol that
disappeared, a product with no margin fields — are ordinary unit tests.

**Display names never say Delta** (rule 9), and they never say "perp" either.
Nobody has to know what a perpetual future is to use the product. Spec 01's
example was "Silver (tracks the SLV silver fund)"; user testing (19 Nov 2026)
found that name reaching alerts and sentences, lower-cased mid-sentence, so the
name is now the short word a person says ("Silver") and what it tracks is a
separate ``note`` ("Tracks the SLV silver fund"), shown beside the name and
never inside a sentence.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import Final

from fortitude_core.contracts import ContractSpec
from fortitude_core.venues.base import MarketHoursProfile, OrderBook, ProductSpec

__all__ = [
    "BETA_INSTRUMENTS",
    "BetaInstrument",
    "ListingDecision",
    "SyncPlan",
    "UnlistReason",
    "contract_spec_from",
    "listing_decision",
    "plan_sync",
]

# Rule 2's ceiling. The venue allows far more; the product never does.
MAX_LEVERAGE: Final = Decimal(5)


@dataclass(frozen=True, slots=True)
class BetaInstrument:
    """One of the eight, as the product decides it rather than the venue.

    ``symbol`` is the venue's; everything else is ours. The display name and the
    hours profile are product decisions and do not come from the product
    payload, which is why they live in code and not in the sync.
    """

    symbol: str
    display_name: str
    """The short name a person says: "Silver", never "Silver (tracks ...)"."""
    market_hours_profile: MarketHoursProfile
    underlying_symbol: str | None = None
    note: str | None = None
    """What it tracks, said once beside the name: "Tracks the SLV silver fund"."""
    unit: str = "unit"
    """What one unit of the price is, in plain words: a price "a unit" names it."""


# (Assumption) Spec 01's display names, verbatim, and its hours profiles.
#
# The symbols are the ones in BETA_SYMBOLS and marked [confirm]: they have not
# been checked against the venue's product list, because there are no
# credentials in this environment. `plan_sync` is what turns a wrong symbol here
# into a failed sync rather than a missing instrument.
#
# Silver and oil follow the US equity session because the instruments track
# American funds (SLV and USO), not the underlying metal or barrel - so they
# stop when the fund stops. Gold tracks the metal and trades 24x5.
#
# The five US names are the venue's "bStocks" perpetuals (AAPLBUSD and so on). It
# closed the xStock ones we started with (AAPLXUSD...) on 30 Nov 2026; the sync
# unlists those rows, and old trades keep pointing at them.
#
# (Assumption) the units: gold's token is one troy ounce, the index and fund
# trackers one share of the fund, the stocks one share.
BETA_INSTRUMENTS: Final[tuple[BetaInstrument, ...]] = (
    BetaInstrument("XAUTUSD", "Gold", MarketHoursProfile.GOLD_24X5, "XAU", None, "ounce"),
    BetaInstrument(
        "SLVONUSD",
        "Silver",
        MarketHoursProfile.US_EQUITY,
        "SLV",
        "Tracks the SLV silver fund",
        "fund share",
    ),
    BetaInstrument(
        "OILUSD",
        "Oil",
        MarketHoursProfile.US_EQUITY,
        "USO",
        "Tracks the USO oil fund",
        "fund share",
    ),
    BetaInstrument(
        "QQQBUSD",
        "Nasdaq 100",
        MarketHoursProfile.US_EQUITY,
        "QQQ",
        "Tracks the QQQ fund",
        "fund share",
    ),
    BetaInstrument(
        "SPYBUSD",
        "S&P 500",
        MarketHoursProfile.US_EQUITY,
        "SPY",
        "Tracks the SPY fund",
        "fund share",
    ),
    BetaInstrument("NVDABUSD", "Nvidia", MarketHoursProfile.US_EQUITY, "NVDA", None, "share"),
    BetaInstrument("TSLABUSD", "Tesla", MarketHoursProfile.US_EQUITY, "TSLA", None, "share"),
    BetaInstrument("AAPLBUSD", "Apple", MarketHoursProfile.US_EQUITY, "AAPL", None, "share"),
)

BY_SYMBOL: Final[Mapping[str, BetaInstrument]] = {
    instrument.symbol: instrument for instrument in BETA_INSTRUMENTS
}


class UnlistReason(StrEnum):
    """Why an instrument is not tradeable. A closed set; the copy is the UI's.

    The trader sees "Not available right now" for all of them (spec 01). The
    distinction is for the admin health screen and the logs, where "the book is
    wide" and "the venue never sent us a maintenance margin" need different
    responses.
    """

    SPREAD_TOO_WIDE = "spread_too_wide"
    NO_TWO_SIDED_BOOK = "no_two_sided_book"
    MISSING_MARGIN_FIELDS = "missing_margin_fields"
    NOT_IN_THE_CATALOGUE = "not_in_the_catalogue"


@dataclass(frozen=True, slots=True)
class ListingDecision:
    """Whether to set ``instruments.listed``, and the spread that decided it."""

    symbol: str
    listed: bool
    spread_bps: Decimal | None
    reason: UnlistReason | None = None


def listing_decision(
    spec: ProductSpec,
    book: OrderBook | None,
    *,
    max_spread_bps: int,
) -> ListingDecision:
    """Is this instrument tradeable? Checked at every sync.

    ``max_spread_bps`` is config (``SPREAD_CHECK_MAX_BPS``, Assumption: 30).
    Spec 01 requires a spread check and the PRD gives no number, so the number
    is the owner's to change without a release.

    Order matters. The catalogue check comes first because an unknown symbol's
    spread is not interesting, and the margin check comes before the spread
    because migration 0019 will refuse the row outright without those fields —
    better to report the real reason than to let the insert fail.
    """
    if spec.symbol not in BY_SYMBOL:
        return ListingDecision(
            spec.symbol, listed=False, spread_bps=None, reason=UnlistReason.NOT_IN_THE_CATALOGUE
        )

    # Rule 11, and 0019's instruments_listed_needs_margin_fields. A liquidation
    # price cannot be computed without both fractions, and a card that showed
    # one derived from a null would be worse than no card.
    if not spec.has_margin_fields:
        return ListingDecision(
            spec.symbol, listed=False, spread_bps=None, reason=UnlistReason.MISSING_MARGIN_FIELDS
        )

    spread = book.spread_bps if book is not None else None
    if spread is None:
        # No book, or one-sided. Not a wide market — an absent one.
        return ListingDecision(
            spec.symbol, listed=False, spread_bps=None, reason=UnlistReason.NO_TWO_SIDED_BOOK
        )

    if spread > max_spread_bps:
        return ListingDecision(
            spec.symbol, listed=False, spread_bps=spread, reason=UnlistReason.SPREAD_TOO_WIDE
        )

    return ListingDecision(spec.symbol, listed=True, spread_bps=spread)


@dataclass(frozen=True, slots=True)
class SyncPlan:
    """What a product sync found, and whether it may be applied.

    ``ok`` is false when the product list no longer matches the catalogue. The
    caller then keeps the specs it already has: spec 01's edge state is "Symbol
    renamed in product list -> sync fails; old specs kept".
    """

    ok: bool
    specs: Mapping[str, ProductSpec]
    missing: tuple[str, ...] = ()
    """Catalogue symbols the venue no longer lists — renamed, or delisted."""

    unexpected: tuple[str, ...] = ()
    """Symbols the venue lists that look like ours but are not in the catalogue.

    Reported rather than ignored: a new ``XAUT2USD`` beside a vanished
    ``XAUTUSD`` is how a rename shows up, and seeing both is what makes the
    cause obvious in the log.
    """

    @property
    def failure(self) -> str | None:
        """One sentence for the log and the admin screen, or ``None``."""
        if self.ok:
            return None
        parts = []
        if self.missing:
            parts.append(f"no longer listed: {', '.join(self.missing)}")
        if self.unexpected:
            parts.append(f"new and unrecognised: {', '.join(self.unexpected)}")
        return "product sync refused; " + "; ".join(parts) + ". Existing specs kept."


def plan_sync(
    venue_specs: Iterable[ProductSpec],
    *,
    expected: Sequence[str] | None = None,
) -> SyncPlan:
    """Check a product list against the catalogue before anything is written.

    ``expected`` defaults to the eight in :data:`BETA_INSTRUMENTS`; config's
    ``BETA_SYMBOLS`` overrides it, because the symbols are marked [confirm] and
    the owner may need to correct one without a release.

    **A sync that finds a symbol missing refuses the whole batch**, rather than
    updating the seven it did find. Partial application is how the catalogue
    ends up in a state nobody designed: seven instruments fresh and one stale,
    with no record of which.
    """
    wanted = tuple(expected) if expected else tuple(BY_SYMBOL)
    found = {spec.symbol: spec for spec in venue_specs}

    missing = tuple(symbol for symbol in wanted if symbol not in found)
    # Only report an extra symbol when something is also missing. The venue
    # lists hundreds of products we do not care about; an unrecognised one is
    # only evidence when it arrives alongside a disappearance.
    unexpected = tuple(symbol for symbol in found if symbol not in wanted) if missing else ()

    return SyncPlan(
        ok=not missing,
        specs={symbol: found[symbol] for symbol in wanted if symbol in found},
        missing=missing,
        unexpected=unexpected,
    )


def contract_spec_from(
    spec: ProductSpec,
    *,
    funding_rate: Decimal = Decimal(0),
    max_leverage: Decimal = MAX_LEVERAGE,
) -> ContractSpec:
    """The sizing view of a product: the bridge from the venue's spec to the maths.

    ``max_leverage`` is the **lower** of the venue's cap and rule 2's 5x, so a
    venue offering 100x cannot widen the product's ceiling by publishing a
    number. That is the one line in this module that is a safety rule rather
    than plumbing.
    """
    return ContractSpec(
        symbol=spec.symbol,
        contract_value=spec.contract_value,
        tick_size=spec.tick_size,
        min_size_contracts=spec.min_size_contracts,
        taker_fee_rate=spec.taker_fee_rate,
        maker_fee_rate=spec.maker_fee_rate,
        max_leverage=min(spec.max_leverage_venue, max_leverage),
        funding_rate=funding_rate,
        funding_interval_hours=spec.funding_interval_hours,
        initial_margin_fraction=spec.initial_margin_fraction,
        maintenance_margin_fraction=spec.maintenance_margin_fraction,
    )
