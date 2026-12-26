"""Per-venue collectors for public market data.

Each collector reads only unauthenticated public endpoints, turns the response
into ``Observation`` rows and records the URL it read. The response shapes below
are the ones each venue documents for its public market-data endpoints; the
recorded fixtures in ``tests/fixtures/scan`` are hand-written to that shape (see
the README there), so **the first live run must be watched**: a parser that meets
a shape it does not know raises ``ScanParseError``, the job records the failure
for that source, and nothing is written for it. It never guesses a number.

Collected: funding rate, open interest, 24-hour volume and turnover, tick size
(product spec), and a spread computed from the public best bid and ask.
Not collected: anything per-account, anything signed, order books beyond the top
of book, trades, or anyone's positions.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Final

from fortitude_worker.scanner.fetch import Fetcher, FetchError
from fortitude_worker.scanner.models import Observation


class ScanParseError(ValueError):
    """A public response did not have the shape this parser knows."""


@dataclass(frozen=True, slots=True)
class WatchList:
    """The symbols each venue is asked about (keeps requests few and polite)."""

    binance: tuple[str, ...] = ("BTCUSDT", "ETHUSDT", "SOLUSDT")
    bybit: tuple[str, ...] = ("BTCUSDT", "ETHUSDT", "SOLUSDT")
    okx: tuple[str, ...] = ("BTC-USDT-SWAP", "ETH-USDT-SWAP", "SOL-USDT-SWAP")
    delta: tuple[str, ...] = ("BTCUSD", "ETHUSD", "SOLUSD")
    extra: Mapping[str, tuple[str, ...]] = field(default_factory=dict)


_BPS: Final = Decimal(10_000)


def _dec(value: Any, what: str) -> Decimal:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise ScanParseError(f"{what}: not a number") from error
    if not number.is_finite():
        raise ScanParseError(f"{what}: not finite")
    return number


def _ms(value: Any) -> datetime | None:
    if value in (None, "", 0, "0"):
        return None
    return datetime.fromtimestamp(int(value) / 1000, tz=UTC)


def _us(value: Any) -> datetime | None:
    if value in (None, "", 0, "0"):
        return None
    return datetime.fromtimestamp(int(value) / 1_000_000, tz=UTC)


def _need(mapping: Mapping[str, Any], key: str, where: str) -> Any:
    if not isinstance(mapping, Mapping) or key not in mapping:
        raise ScanParseError(f"{where}: missing {key!r}")
    return mapping[key]


def _spread_bps(bid: Decimal, ask: Decimal) -> Decimal | None:
    if bid <= 0 or ask <= 0 or ask < bid:
        return None
    mid = (bid + ask) / 2
    return (ask - bid) / mid * _BPS


def _obs(
    venue: str,
    symbol: str,
    metric: str,
    value: Decimal,
    unit: str,
    url: str,
    fetched_at: datetime,
    venue_time: datetime | None,
    derived: bool = False,
) -> Observation:
    return Observation(venue, symbol, metric, value, unit, url, fetched_at, venue_time, derived)


# ---------------------------------------------------------------------------
# Binance USD-M futures (public)
# ---------------------------------------------------------------------------

BINANCE: Final = "https://fapi.binance.com"


async def collect_binance(
    fetcher: Fetcher, watch: Sequence[str], now: datetime
) -> list[Observation]:
    out: list[Observation] = []
    url, premium = await fetcher.get_json(f"{BINANCE}/fapi/v1/premiumIndex")
    for row in _rows(premium, "binance premiumIndex"):
        if row.get("symbol") in watch:
            out.append(
                _obs(
                    "binance",
                    row["symbol"],
                    "funding_rate",
                    _dec(_need(row, "lastFundingRate", "binance premiumIndex"), "funding"),
                    "fraction per funding interval",
                    url,
                    now,
                    _ms(row.get("time")),
                )
            )
    url, ticker = await fetcher.get_json(f"{BINANCE}/fapi/v1/ticker/24hr")
    for row in _rows(ticker, "binance ticker/24hr"):
        if row.get("symbol") in watch:
            t = _ms(row.get("closeTime"))
            out.append(
                _obs(
                    "binance",
                    row["symbol"],
                    "volume_24h",
                    _dec(_need(row, "volume", "binance ticker"), "volume"),
                    "base units",
                    url,
                    now,
                    t,
                )
            )
            out.append(
                _obs(
                    "binance",
                    row["symbol"],
                    "turnover_24h",
                    _dec(_need(row, "quoteVolume", "binance ticker"), "turnover"),
                    "quote currency",
                    url,
                    now,
                    t,
                )
            )
    url, book = await fetcher.get_json(f"{BINANCE}/fapi/v1/ticker/bookTicker")
    for row in _rows(book, "binance bookTicker"):
        if row.get("symbol") in watch:
            spread = _spread_bps(
                _dec(_need(row, "bidPrice", "bookTicker"), "bid"),
                _dec(_need(row, "askPrice", "bookTicker"), "ask"),
            )
            if spread is not None:
                out.append(
                    _obs(
                        "binance",
                        row["symbol"],
                        "spread_bps",
                        spread,
                        "basis points of mid",
                        url,
                        now,
                        _ms(row.get("time")),
                        True,
                    )
                )
    for symbol in watch:
        url, oi = await fetcher.get_json(f"{BINANCE}/fapi/v1/openInterest", {"symbol": symbol})
        out.append(
            _obs(
                "binance",
                symbol,
                "open_interest",
                _dec(_need(oi, "openInterest", "binance openInterest"), "oi"),
                "base units",
                url,
                now,
                _ms(oi.get("time")),
            )
        )
    url, info = await fetcher.get_json(f"{BINANCE}/fapi/v1/exchangeInfo")
    for sym in _need(info, "symbols", "binance exchangeInfo"):
        if sym.get("symbol") in watch:
            for f in sym.get("filters", []):
                if f.get("filterType") == "PRICE_FILTER":
                    out.append(
                        _obs(
                            "binance",
                            sym["symbol"],
                            "tick_size",
                            _dec(_need(f, "tickSize", "PRICE_FILTER"), "tick"),
                            "quote currency",
                            url,
                            now,
                            _ms(info.get("serverTime")),
                        )
                    )
    return out


# ---------------------------------------------------------------------------
# Bybit linear (public)
# ---------------------------------------------------------------------------

BYBIT: Final = "https://api.bybit.com"


async def collect_bybit(fetcher: Fetcher, watch: Sequence[str], now: datetime) -> list[Observation]:
    url, payload = await fetcher.get_json(f"{BYBIT}/v5/market/tickers", {"category": "linear"})
    if _need(payload, "retCode", "bybit") != 0:
        raise ScanParseError("bybit: retCode is not 0")
    venue_time = _ms(payload.get("time"))
    out: list[Observation] = []
    for row in _need(_need(payload, "result", "bybit"), "list", "bybit result"):
        symbol = row.get("symbol")
        if symbol not in watch:
            continue
        if row.get("fundingRate") not in (None, ""):
            out.append(
                _obs(
                    "bybit",
                    symbol,
                    "funding_rate",
                    _dec(row["fundingRate"], "funding"),
                    "fraction per funding interval",
                    url,
                    now,
                    venue_time,
                )
            )
        out.append(
            _obs(
                "bybit",
                symbol,
                "open_interest",
                _dec(_need(row, "openInterest", "bybit ticker"), "oi"),
                "base units",
                url,
                now,
                venue_time,
            )
        )
        out.append(
            _obs(
                "bybit",
                symbol,
                "volume_24h",
                _dec(_need(row, "volume24h", "bybit ticker"), "volume"),
                "base units",
                url,
                now,
                venue_time,
            )
        )
        out.append(
            _obs(
                "bybit",
                symbol,
                "turnover_24h",
                _dec(_need(row, "turnover24h", "bybit ticker"), "turnover"),
                "quote currency",
                url,
                now,
                venue_time,
            )
        )
        spread = _spread_bps(
            _dec(_need(row, "bid1Price", "bybit ticker"), "bid"),
            _dec(_need(row, "ask1Price", "bybit ticker"), "ask"),
        )
        if spread is not None:
            out.append(
                _obs(
                    "bybit",
                    symbol,
                    "spread_bps",
                    spread,
                    "basis points of mid",
                    url,
                    now,
                    venue_time,
                    True,
                )
            )
    return out


# ---------------------------------------------------------------------------
# OKX swaps (public)
# ---------------------------------------------------------------------------

OKX: Final = "https://www.okx.com"


async def collect_okx(fetcher: Fetcher, watch: Sequence[str], now: datetime) -> list[Observation]:
    out: list[Observation] = []
    url, tickers = await fetcher.get_json(f"{OKX}/api/v5/market/tickers", {"instType": "SWAP"})
    for row in _okx_rows(tickers):
        if row.get("instId") in watch:
            t = _ms(row.get("ts"))
            out.append(
                _obs(
                    "okx",
                    row["instId"],
                    "turnover_24h",
                    _dec(_need(row, "volCcy24h", "okx ticker"), "turnover"),
                    "contract currency",
                    url,
                    now,
                    t,
                )
            )
            spread = _spread_bps(
                _dec(_need(row, "bidPx", "okx ticker"), "bid"),
                _dec(_need(row, "askPx", "okx ticker"), "ask"),
            )
            if spread is not None:
                out.append(
                    _obs(
                        "okx",
                        row["instId"],
                        "spread_bps",
                        spread,
                        "basis points of mid",
                        url,
                        now,
                        t,
                        True,
                    )
                )
    url, oi = await fetcher.get_json(f"{OKX}/api/v5/public/open-interest", {"instType": "SWAP"})
    for row in _okx_rows(oi):
        if row.get("instId") in watch:
            out.append(
                _obs(
                    "okx",
                    row["instId"],
                    "open_interest",
                    _dec(_need(row, "oiCcy", "okx open-interest"), "oi"),
                    "contract currency",
                    url,
                    now,
                    _ms(row.get("ts")),
                )
            )
    for inst in watch:
        url, fr = await fetcher.get_json(f"{OKX}/api/v5/public/funding-rate", {"instId": inst})
        for row in _okx_rows(fr):
            out.append(
                _obs(
                    "okx",
                    inst,
                    "funding_rate",
                    _dec(_need(row, "fundingRate", "okx funding-rate"), "funding"),
                    "fraction per funding interval",
                    url,
                    now,
                    _ms(row.get("ts")),
                )
            )
    return out


# ---------------------------------------------------------------------------
# Delta Exchange India (public tickers). Internal use: user-facing copy never names it.
# ---------------------------------------------------------------------------

DELTA: Final = "https://api.india.delta.exchange"


async def collect_delta(fetcher: Fetcher, watch: Sequence[str], now: datetime) -> list[Observation]:
    url, payload = await fetcher.get_json(f"{DELTA}/v2/tickers")
    out: list[Observation] = []
    for row in _need(payload, "result", "delta"):
        symbol = row.get("symbol")
        if symbol not in watch:
            continue
        t = _us(row.get("timestamp"))
        if row.get("funding_rate") not in (None, ""):
            out.append(
                _obs(
                    "delta",
                    symbol,
                    "funding_rate",
                    _dec(row["funding_rate"], "funding"),
                    "as published by the venue",
                    url,
                    now,
                    t,
                )
            )
        out.append(
            _obs(
                "delta",
                symbol,
                "open_interest",
                _dec(_need(row, "oi", "delta ticker"), "oi"),
                "contracts",
                url,
                now,
                t,
            )
        )
        out.append(
            _obs(
                "delta",
                symbol,
                "volume_24h",
                _dec(_need(row, "volume", "delta ticker"), "volume"),
                "contracts",
                url,
                now,
                t,
            )
        )
        out.append(
            _obs(
                "delta",
                symbol,
                "turnover_24h",
                _dec(_need(row, "turnover_usd", "delta ticker"), "turnover"),
                "USD",
                url,
                now,
                t,
            )
        )
        quotes = row.get("quotes") or {}
        if quotes.get("best_bid") and quotes.get("best_ask"):
            spread = _spread_bps(_dec(quotes["best_bid"], "bid"), _dec(quotes["best_ask"], "ask"))
            if spread is not None:
                out.append(
                    _obs(
                        "delta",
                        symbol,
                        "spread_bps",
                        spread,
                        "basis points of mid",
                        url,
                        now,
                        t,
                        True,
                    )
                )
    return out


def _rows(payload: Any, where: str) -> list[Mapping[str, Any]]:
    if not isinstance(payload, list):
        raise ScanParseError(f"{where}: expected a list")
    return [r for r in payload if isinstance(r, Mapping)]


def _okx_rows(payload: Any) -> list[Mapping[str, Any]]:
    if not isinstance(payload, Mapping) or payload.get("code") != "0":
        raise ScanParseError("okx: code is not '0'")
    return _rows(payload.get("data"), "okx data")


__all__ = [
    "FetchError",
    "ScanParseError",
    "WatchList",
    "collect_binance",
    "collect_bybit",
    "collect_delta",
    "collect_okx",
]
