"""Which Binance symbol stands in for each instrument, or nothing.

Spec 01's "Discuss with Claude" for this feature asks exactly this, and gives
the default: "confirm against Binance's list at build; where none exists use the
underlying's daily series, as the PRD allows."

**The list has now been read (2026-11-13) and the map is unchanged on purpose.**
Binance's ``exchangeInfo`` and kline endpoints were checked live. ``XAUTUSDT`` is
real and trading (daily history from 2026-03-26). More than that, **the claim
below that Binance lists no equities is out of date**: it lists tokenised US
stocks and funds with a ``B`` suffix - ``NVDABUSDT``, ``TSLABUSDT``,
``QQQBUSDT``, ``SPYBUSDT``, ``AAPLBUSDT`` - all trading, with live prices within
about 0.3% of the venue's matching perpetual. Their history is short (first
daily bar between roughly June and July 2026), and **nothing was found for
silver (SLV) or oil (USO)**. Whether to map these five, and what Binance's data
terms allow on a screen, is the owner's call (OPEN-QUESTIONS Q24); this file
adopts none of them, and ``licence_tag`` stays ``internal`` for every row that
is not gold.

**Correction, 14 Nov 2026: oil is mapped now, and "nothing was found for oil"
above was wrong.** It was wrong because only the *spot* catalogue was searched.
``CLUSDT`` (WTI) and ``BZUSDT`` (Brent) are listed on Binance's USD-M **futures**
host, ``fapi.binance.com``. Oil is the instrument that needed this most: the
venue gives it 44 daily bars while the leverage ladder asks about 90, so it was
the only one of the eight that could not answer the stop-odds question at all.
Oil's row below records what was measured; :attr:`BinanceMapping.levels_track`
records the catch, and OPEN-QUESTIONS Q27 holds the licence half, still open.

**Gold and oil are mapped.** The other six track
American funds and single stocks — SLV, QQQ, SPY, NVDA, TSLA, AAPL. For
those, spec 01 falls back to the underlying's **daily** series, which means:

* a backtest on them is daily-only (spec 01's edge state says so, and Module 7
  surfaces it);
* and the source of that daily data is an open question. See
  ``docs/adr/0006-underlying-daily-history.md``: spec 01's default is "a free
  source chosen in the build session and recorded in an ADR", and choosing one
  needs the network to compare licences and coverage. The ADR records the
  shortlist and why nothing was picked, rather than inventing a third option.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

__all__ = [
    "BINANCE_SYMBOL_MAP",
    "BinanceMapping",
    "BinanceMarket",
    "HistorySource",
    "backup_mappings",
    "mapping_for",
]


class HistorySource(StrEnum):
    """Where an instrument's deep history comes from. Matches ``series.source``."""

    BINANCE = "binance"
    """A Binance symbol tracks the same thing closely enough to be checked."""

    UNDERLYING = "underlying"
    """No Binance symbol. Daily history from the underlying, flagged as such."""


class BinanceMarket(StrEnum):
    """Which Binance venue a symbol is listed on. Two hosts, two paths.

    This field exists because its absence hid oil for a week. ``CLUSDT`` is a
    USD-M **futures** contract on ``fapi.binance.com``; a search of the spot
    catalogue on ``api.binance.com`` finds nothing and reads as "Binance does
    not list oil", which is what ADR 0006 originally recorded. Naming the
    market per row makes the host a property of the mapping instead of an
    assumption in the loader.
    """

    SPOT = "spot"
    FUTURES = "futures"


@dataclass(frozen=True, slots=True)
class BinanceMapping:
    """One instrument's history source.

    ``binance_symbol`` is set only for ``HistorySource.BINANCE``. For
    ``UNDERLYING`` the caller uses ``underlying_symbol`` against whatever daily
    source the ADR settles on, and ``minute_candles`` is false — which is the
    flag Module 7 reads to say "daily-only backtest" rather than silently
    running a minute strategy on daily bars.
    """

    symbol: str
    source: HistorySource
    underlying_symbol: str
    binance_symbol: str | None = None
    minute_candles: bool = False
    licence_tag: str = "internal"
    """``internal`` never reaches a screen. The web API filters on this column,
    and a chart endpoint that forgets to is a licence breach, not a bug."""
    market: BinanceMarket = BinanceMarket.SPOT
    """Which Binance host serves this symbol. Meaningless without a symbol."""
    levels_track: bool = True
    """Do the two series trade at comparable *levels*, or only comparable shapes?

    ``True`` for gold: XAUT/USDT and the venue's XAUTUSD are the same metal at
    roughly the same number, so the agreement check's median-gap bar is
    meaningful and a backup chart would be drawable.

    ``False`` for oil: ``CLUSDT`` sits near 87 while the venue marks oil near
    144, a gap of about 60%. The *returns* correlate at 0.980, so the daily
    bar's shape stands in — but anything that compares or displays levels is
    wrong by that 60%, which is why this is a field and not a comment. A
    ``False`` row may feed a scale-free statistic and may never be a chart or a
    price.
    """
    daily_history_symbol: str | None = None
    """A different symbol, on the same host, whose *daily* history is deeper.

    ``binance_symbol`` is the like-for-like stand-in (gold's XAUT/USDT, which
    the agreement check compares at 15 minutes). Its history starts in March
    2026, no longer than the venue's own. Paxos gold (``PAXGUSDT``) is another
    one-ounce gold token and has daily bars from 28 August 2020, which is what
    lets the strategy desk judge the gold trend-follower at all (ADR 0009).
    When set, the backup daily series is loaded from this symbol, always as
    ``internal``: it is a stand-in for depth, not for display.
    """
    desk_history: bool = False
    """The strategy desk reads this backup series, so load years, not 400 days."""

    def __post_init__(self) -> None:
        if self.daily_history_symbol and self.source is not HistorySource.BINANCE:
            raise ValueError(f"{self.symbol}: a daily history symbol needs a Binance mapping")
        if self.source is HistorySource.BINANCE and not self.binance_symbol:
            raise ValueError(f"{self.symbol}: source is binance but no symbol is given")
        if self.market is BinanceMarket.FUTURES and self.source is not HistorySource.BINANCE:
            raise ValueError(f"{self.symbol}: a market is only meaningful for a Binance symbol")
        if not self.levels_track and self.licence_tag != "internal":
            raise ValueError(
                f"{self.symbol}: a series whose levels do not track the venue's cannot be "
                "displayable - a chart drawn from it would be wrong by the level gap"
            )
        if self.source is HistorySource.UNDERLYING and self.binance_symbol:
            raise ValueError(
                f"{self.symbol}: source is the underlying, so a Binance symbol here "
                "would be read by nothing and believed by someone"
            )
        if self.minute_candles and self.source is not HistorySource.BINANCE:
            raise ValueError(
                f"{self.symbol}: minute candles only come from Binance; the "
                "underlying fallback is daily, which is what makes a backtest on it "
                "daily-only"
            )


# XAUTUSDT confirmed against Binance's live list; the underlying rows are unchanged.
#
# XAUT/USDT is a tokenised-gold pair, so it tracks the same underlying as the
# venue's gold perp but is a different instrument on a different book — which is
# precisely why `check_agreement` has to pass before it is used for anything,
# and why it can never price a paper fill.
BINANCE_SYMBOL_MAP: Final[tuple[BinanceMapping, ...]] = (
    BinanceMapping(
        symbol="XAUTUSD",
        source=HistorySource.BINANCE,
        underlying_symbol="XAU",
        binance_symbol="XAUTUSDT",
        minute_candles=True,
        # Displayable is an (Assumption): check the source's data terms before
        # showing this series.
        licence_tag="displayable",
        # 17 Nov 2026, ADR 0009: the daily series is Paxos gold, not XAUT,
        # because XAUT's history (from 2026-03-26) is shorter than the venue's
        # own and the desk needs years. Measured 2026-11-17 over the 237 days
        # both exist: PAXGUSDT/XAUTUSDT daily closes within 0.998-1.005 of each
        # other (median 1.0012), daily-return correlation 0.998. The desk still
        # joins them by returns, never by level (lab/splice.py).
        daily_history_symbol="PAXGUSDT",
        desk_history=True,
    ),
    BinanceMapping("SLVONUSD", HistorySource.UNDERLYING, "SLV"),
    # Oil, added 14 Nov 2026, and the one row here that was measured rather
    # than assumed.
    #
    # The venue lists oil with 44 days of daily history, and the leverage
    # ladder asks how often a stop would have been hit over 90. That question
    # could not be answered at all until this row existed. `CLUSDT` is WTI
    # crude on Binance's USD-M futures, 228 daily bars from 2026-04-01.
    #
    # Measured against the venue's own OILUSD over the 44 days they overlap:
    # daily-return correlation 0.980 (Brent's BZUSDT managed 0.923, so the
    # venue tracks WTI), and the stop-hit counts `count_stop_odds` produces
    # agree within a few days at every stop distance from 0.5% to 3%.
    #
    # `levels_track=False` is the important half: WTI sits near 87.66 against
    # the venue's 144.70. The relationship is in the returns and in the shape
    # of each day's bar, not in the price. So this row may feed a scale-free
    # count and may never be a chart, a mark or a fill - `licence_tag` stays
    # `internal`, `__post_init__` refuses to let it be anything else, and
    # whether even a derived count may be shown is the owner's (Q27).
    BinanceMapping(
        symbol="OILUSD",
        source=HistorySource.BINANCE,
        underlying_symbol="WTI",
        binance_symbol="CLUSDT",
        minute_candles=False,
        licence_tag="internal",
        market=BinanceMarket.FUTURES,
        levels_track=False,
    ),
    BinanceMapping("QQQBUSD", HistorySource.UNDERLYING, "QQQ"),
    BinanceMapping("SPYBUSD", HistorySource.UNDERLYING, "SPY"),
    BinanceMapping("NVDABUSD", HistorySource.UNDERLYING, "NVDA"),
    BinanceMapping("TSLABUSD", HistorySource.UNDERLYING, "TSLA"),
    BinanceMapping("AAPLBUSD", HistorySource.UNDERLYING, "AAPL"),
)

_BY_SYMBOL: Final = {mapping.symbol: mapping for mapping in BINANCE_SYMBOL_MAP}


def mapping_for(symbol: str) -> BinanceMapping | None:
    """The history source for ``symbol``, or ``None`` if it has none.

    ``None`` rather than a raise: an instrument with no history is a real state
    (spec 01's edge case "No Binance symbol -> daily history from the underlying
    only; flagged"), and the caller's job is to flag it, not to fail.
    """
    return _BY_SYMBOL.get(symbol)


def backup_mappings() -> tuple[BinanceMapping, ...]:
    """Every row a loader can actually fetch: the ones with a Binance symbol.

    The ``UNDERLYING`` rows are excluded because there is nowhere to fetch them
    from — ADR 0006's source question is still open — and a loader iterating the
    whole map would spend eight failures a run on seven rows that were never
    fetchable. Returned as a function rather than a second constant so there is
    one list and no chance of the two drifting.
    """
    return tuple(m for m in BINANCE_SYMBOL_MAP if m.source is HistorySource.BINANCE)
