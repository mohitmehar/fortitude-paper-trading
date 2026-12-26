"""Write ``sample/``: invented venue responses in the shape the adapters parse.

Every price, size, volume and id here is made up from a fixed seed. Only the
*shape* follows the public API documentation: which fields are strings, which are
numbers, the order rows arrive in, and the units of each timestamp. That shape is
what the adapter tests check. Nothing here is market data.

    python packages/core-py/tests/fixtures/venue/make_sample.py
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

OUT = Path(__file__).parent / "sample"
RNG = random.Random(20260101)
#: 2 Nov 2026 18:00 UTC, an arbitrary instant on an 8-hour-plus-2 boundary.
NOW = 1_793_642_400

# symbol: price, contract value, initial margin %, funding interval (s), underlying, unit
PERPS: dict[str, tuple[float, str, str, int, str]] = {
    "XAUTUSD": (4000.0, "0.001", "1", 14_400, "XAUT"),
    "SLVONUSD": (50.0, "0.1", "2", 28_800, "SLVON"),
    "OILUSD": (120.0, "0.1", "4", 28_800, "OIL"),
    "QQQBUSD": (600.0, "0.01", "1", 28_800, "QQQB"),
    "SPYBUSD": (650.0, "0.01", "1", 28_800, "SPYB"),
    "NVDABUSD": (200.0, "0.01", "1", 28_800, "NVDAB"),
    "TSLABUSD": (400.0, "0.01", "1", 28_800, "TSLAB"),
    "AAPLBUSD": (250.0, "0.01", "1", 28_800, "AAPLB"),
    "BTCUSD": (100_000.0, "0.001", "0.5", 28_800, "BTC"),
}


def write(name: str, body: object) -> None:
    (OUT / name).write_text(json.dumps(body, indent=1) + "\n", encoding="utf-8")


def ok(result: object) -> dict[str, Any]:
    return {"success": True, "result": result}


def product(symbol: str, number: int) -> dict[str, Any]:
    _price, value, margin, interval, underlying = PERPS[symbol]
    metal = symbol in {"XAUTUSD", "SLVONUSD"}
    fee = "0.0001" if metal else "0.0002"
    return {
        "id": 9_000 + number,
        "symbol": symbol,
        "description": f"{underlying} sample perpetual",
        "contract_type": "perpetual_futures",
        "state": "live",
        "trading_status": "operational",
        "contract_value": value,
        "contract_unit_currency": underlying,
        "tick_size": "0.01",
        "maker_commission_rate": fee,
        "taker_commission_rate": fee,
        "initial_margin": margin,
        "maintenance_margin": str(float(margin) / 2).removesuffix(".0"),
        "default_leverage": f"{100 / float(margin):.18f}",
        "max_leverage_notional": "50000",
        "impact_size": 1_000,
        "liquidation_penalty_factor": "0.2",
        "quoting_asset": {"symbol": "USD"},
        "settling_asset": {"symbol": "USD"},
        "underlying_asset": {"symbol": underlying},
        "product_specs": {"rate_exchange_interval": interval},
    }


def not_a_perp(symbol: str, kind: str, number: int) -> dict[str, Any]:
    return {**product("XAUTUSD", number), "symbol": symbol, "contract_type": kind}


def ticker(symbol: str) -> dict[str, Any]:
    price = PERPS[symbol][0]
    mark = price * (1 + RNG.uniform(-0.01, 0.01))
    return {
        "symbol": symbol,
        "product_id": 9_000 + list(PERPS).index(symbol),
        "contract_type": "perpetual_futures",
        "contract_value": PERPS[symbol][1],
        "tick_size": "0.01",
        "mark_price": f"{mark:.8f}",
        "spot_price": f"{mark * 0.999:.3f}",
        # A JSON number, where the other prices are strings.
        "close": round(mark, 2),
        "open": round(mark * 1.01, 2),
        "high": round(mark * 1.02, 2),
        "low": round(mark * 0.99, 2),
        "quotes": {
            "best_bid": f"{mark - 0.01:.2f}",
            "best_ask": f"{mark + 0.01:.2f}",
            "bid_size": str(RNG.randint(500, 5_000)),
            "ask_size": str(RNG.randint(500, 5_000)),
        },
        "funding_rate": "0.005",
        "volume": round(RNG.uniform(1_000, 90_000), 3),
        # The start of the 24-hour window, not the time of the price.
        "time": "2026-11-02T04:00:00.000000Z",
        "timestamp": NOW * 1_000_000,
    }


def path(start: float, count: int, swing: float) -> list[tuple[float, float, float, float]]:
    """OHLC rows, oldest first, each opening where the last one closed."""
    rows = []
    last = start
    for _ in range(count):
        close = last * (1 + RNG.uniform(-swing, swing))
        high = max(last, close) * (1 + RNG.uniform(0.0001, swing / 2))
        low = min(last, close) * (1 - RNG.uniform(0.0001, swing / 2))
        rows.append((round(last, 2), round(high, 2), round(low, 2), round(close, 2)))
        last = close
    return rows


def candles(symbol: str, step: int, count: int, swing: float) -> dict[str, Any]:
    newest = NOW // step * step
    rows = [
        {"open": o, "high": h, "low": low, "close": c, "volume": float(RNG.randint(1_000, 90_000)),
         "time": newest - (count - 1 - i) * step}
        for i, (o, h, low, c) in enumerate(path(PERPS[symbol][0], count, swing))
    ]  # fmt: skip
    return ok(rows[::-1])  # newest first, as the endpoint sends them


def funding(symbol: str, hours: int, rates: tuple[float, ...]) -> dict[str, Any]:
    interval = PERPS[symbol][3]
    out = []
    for i in range(hours):
        at = NOW - i * 3_600
        rate = rates[(at // interval) % len(rates)]
        out.append(
            {"open": rate, "high": rate, "low": rate, "close": rate, "time": at, "volume": None}
        )
    return ok(out)


def klines(price: float, step: int, count: int, swing: float) -> list[list[Any]]:
    """Positional 12-element rows, oldest first, prices as strings, times in ms."""
    newest = NOW // step * step
    rows: list[list[Any]] = []
    for i, bar in enumerate(path(price, count, swing)):
        at = (newest - (count - 1 - i) * step) * 1_000
        volume = f"{RNG.uniform(10, 9_000):.8f}"
        rows.append(
            [at, *(f"{p:.8f}" for p in bar), volume, at + step * 1_000 - 1, "0", 100, "0", "0", "0"]
        )
    return rows


def main() -> None:
    OUT.mkdir(exist_ok=True)
    perps = [product(symbol, i) for i, symbol in enumerate(PERPS)]
    others = [
        not_a_perp("ABC_INR", "spot", 50),
        not_a_perp("C-XAUT-4000-011226", "call_options", 51),
        not_a_perp("P-XAUT-4000-011226", "put_options", 52),
        not_a_perp("MV-XAUT-4000-011226", "move_options", 53),
    ]
    whole = {"after": None, "before": None, "limit": 3_000, "total_count": 13}
    write("products.json", {**ok(perps + others), "meta": whole})
    first_page = [row for row in perps if row["symbol"] in {"XAUTUSD", "SLVONUSD"}]
    write("products_page1.json", {**ok(first_page), "meta": {**whole, "after": "sample-cursor"}})
    for symbol in ("XAUTUSD", "BTCUSD"):
        write(f"product_{symbol.lower()}.json", ok(product(symbol, list(PERPS).index(symbol))))
    for symbol in PERPS:
        if symbol != "BTCUSD":
            write(f"ticker_{symbol.lower()}.json", ok(ticker(symbol)))
    write("ticker_unknown_symbol.json", ok(None))

    mark = 4_000.0
    sides: dict[str, list[dict[str, Any]]] = {}
    for side, sign in (("buy", -1), ("sell", 1)):
        depth = 0
        sides[side] = []
        for i in range(20):
            size = RNG.randint(500, 9_000)
            depth += size
            price = f"{mark + sign * 0.01 * (i + 1):.2f}"
            sides[side].append({"price": price, "size": size, "depth": str(depth)})
    write(
        "orderbook_xautusd.json",
        ok({"symbol": "XAUTUSD", **sides, "last_updated_at": NOW * 1_000_000}),
    )
    write(
        "orderbook_unknown_symbol.json", {"success": False, "error": {"code": "invalid_contract"}}
    )

    write("candles_xautusd_1m.json", candles("XAUTUSD", 60, 60, 0.0005))
    write("candles_xautusd_15m.json", candles("XAUTUSD", 900, 40, 0.002))
    write("candles_xautusd_1h.json", candles("XAUTUSD", 3_600, 48, 0.004))
    write("candles_xautusd_1d.json", candles("XAUTUSD", 86_400, 30, 0.015))
    write("candles_oilusd_1d.json", candles("OILUSD", 86_400, 30, 0.03))
    write("funding_xautusd_1h.json", funding("XAUTUSD", 11, (0.005,)))
    write("funding_btcusd_1h.json", funding("BTCUSD", 27, (0.01, 0.004, 0.007)))
    write("funding_documented_path_404.json", {"_non_json_body": "Not Found"})

    write("binance_klines_xautusdt_1m.json", klines(4_000.0, 60, 60, 0.0005))
    write("binance_klines_xautusdt_1d.json", klines(4_000.0, 86_400, 30, 0.015))
    write("binance_klines_nvdabusdt_1d.json", klines(200.0, 86_400, 30, 0.02))
    write("binance_klines_unknown_symbol.json", {"code": -1121, "msg": "Invalid symbol."})
    for name, price in (
        ("xautusdt", 4_000.0),
        ("nvdabusdt", 200.0),
        ("tslabusdt", 400.0),
        ("qqqbusdt", 600.0),
        ("spybusdt", 650.0),
        ("aaplbusdt", 250.0),
    ):
        write(f"binance_first_day_{name}.json", klines(price, 86_400, 1, 0.02))
    info = {"symbol": "XAUTUSDT", "status": "TRADING", "baseAsset": "XAUT", "quoteAsset": "USDT"}
    write("binance_exchangeinfo_xautusdt.json", {"timezone": "UTC", "symbols": [info]})


if __name__ == "__main__":
    main()
