"""The public market-data adapter, against sample responses in the venue's shape.

``make test`` never calls the network (CLAUDE.md, Testing), so the classes
above the last section go through ``httpx.MockTransport`` over the files in
``fixtures/venue/sample/``, which are invented values in the documented shape (see
``make_sample.py`` beside them). The last section, ``TestLiveFeed``, is marked
``network`` and reaches the venue's public feed; run it with
``pytest -m network``.

What is actually being tested is the **parsing and the budget**, because those
are the two places this adapter can be wrong in a way that looks fine:

* a price read as a float instead of a Decimal still renders;
* a margin percentage read as a fraction is a hundred times too small, and
  nothing downstream objects until a liquidation price is shown;
* candles returned newest-first produce a plausible chart and a wrong backtest;
* a rate budget that sheds at or above its limit never sheds, and the first
  sign is the venue rate-limiting the feed.

Where a test says "Discrepancy", the documented shape differed from what the
live public endpoint returned when the adapter was written (OPEN-QUESTIONS Q23).
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar

import httpx
import pytest

from fortitude_core.venues.base import FeedState, Resolution, VenueMarketData, VenueName
from fortitude_core.venues.delta.market_data import (
    DEFAULT_WEIGHT,
    PUBLISHED_WEIGHTS,
    DeltaMarketData,
    DeltaPaths,
    RateBudget,
    VenueBadResponse,
    VenueRateLimited,
    VenueUnavailable,
    _fraction,
    _timestamp,
)

FIXTURES = Path(__file__).parent / "fixtures" / "venue" / "sample"

# An arbitrary fixed clock for the tests that are about time, not about data.
FIXTURE_TIME = datetime(2026, 11, 7, 12, 0, 0, tzinfo=UTC)
PATHS = DeltaPaths()


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def sample(name: str) -> Any:
    """A sample response, parsed. Floats stay floats here; tests that care
    about exactness compare through ``repr``."""
    return json.loads(fixture(name))


# The instant the sample ticker says it was true, so an age is computed from
# the data and not from a date written in this file.
TICKER_TIME = datetime.fromtimestamp(
    sample("ticker_xautusd.json")["result"]["timestamp"] / 1_000_000, tz=UTC
) + timedelta(seconds=2)


def transport(routes: dict[str, object], *, status: int = 200) -> httpx.MockTransport:
    """Serve ``routes`` (path -> fixture name or raw body) and 404 anything else.

    404 rather than a default body, so a test that asks for a path nobody wired
    up fails loudly instead of silently reading someone else's fixture.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        for path, body in routes.items():
            if request.url.path.startswith(path):
                if isinstance(body, str):
                    return httpx.Response(status, content=fixture(body))
                return httpx.Response(status, json=body)
        return httpx.Response(404, json={"success": False, "error": "no such route"})

    return httpx.MockTransport(handler)


def adapter(
    routes: dict[str, object],
    *,
    status: int = 200,
    budget: RateBudget | None = None,
    clock: Callable[[], datetime] | None = None,
) -> DeltaMarketData:
    client = httpx.AsyncClient(
        transport=transport(routes, status=status), base_url="https://venue.test"
    )
    return DeltaMarketData(
        client, paths=PATHS, budget=budget, clock=clock or (lambda: FIXTURE_TIME)
    )


# ---------------------------------------------------------------------------
# The seam
# ---------------------------------------------------------------------------


def test_the_adapter_satisfies_the_seam() -> None:
    feed = adapter({})
    assert isinstance(feed, VenueMarketData)
    assert feed.venue is VenueName.DELTA_INDIA


def test_it_declares_no_credential_taking_method() -> None:
    """The protocol has none, so neither may the implementation add one.

    A `sign` or `api_key` attribute here would mean the adapter had quietly
    stopped being safe to hand to anything that only reads prices.
    """
    for name in dir(DeltaMarketData):
        if name.startswith("_"):
            continue
        for word in ("key", "secret", "sign", "token", "credential"):
            assert word not in name.lower(), name


# ---------------------------------------------------------------------------
# Products
# ---------------------------------------------------------------------------


class TestProductSpecs:
    ROUTES: ClassVar[dict[str, object]] = {PATHS.products: "products.json"}

    async def test_only_perpetuals_come_back(self) -> None:
        """The sample list also holds a spot pair, a call, a put and a "move"
        option. An option parsed as a perp has no funding
        interval and a strike nobody read."""
        raw = sample("products.json")["result"]
        assert {row["contract_type"] for row in raw} > {"perpetual_futures", "spot", "call_options"}

        specs = await adapter(self.ROUTES).product_specs()
        assert {spec.symbol for spec in specs} == {
            row["symbol"] for row in raw if row["contract_type"] == "perpetual_futures"
        }

    async def test_gold_maps_field_by_field(self) -> None:
        specs = await adapter(self.ROUTES).product_specs()
        gold = next(spec for spec in specs if spec.symbol == "XAUTUSD")
        row = next(r for r in sample("products.json")["result"] if r["symbol"] == "XAUTUSD")

        assert gold.product_id == row["id"]
        assert gold.contract_value == Decimal(row["contract_value"])
        assert gold.tick_size == Decimal(row["tick_size"])
        assert gold.maker_fee_rate == Decimal(row["maker_commission_rate"])
        assert gold.taker_fee_rate == Decimal(row["taker_commission_rate"])
        assert gold.quoting_asset == "USD"
        assert gold.settling_asset == "USD"
        assert gold.underlying_symbol == "XAUT"
        assert gold.contract_unit == "XAUT"
        assert gold.max_leverage_notional == Decimal(row["max_leverage_notional"])
        assert gold.impact_size_contracts == row["impact_size"]
        # `min_size` is not published, so this is the assumed default.
        assert "min_size" not in row
        assert gold.min_size_contracts == 1

    async def test_the_funding_interval_is_read_from_the_product_specs_in_seconds(self) -> None:
        """Discrepancy. There is no `funding_interval_hours`; gold settles every
        4 hours (14,400 s), not the 8 the adapter first assumed."""
        specs = {spec.symbol: spec for spec in await adapter(self.ROUTES).product_specs()}
        raw = {r["symbol"]: r for r in sample("products.json")["result"]}

        assert "funding_interval_hours" not in raw["XAUTUSD"]
        assert raw["XAUTUSD"]["product_specs"]["rate_exchange_interval"] == 14_400
        assert specs["XAUTUSD"].funding_interval_hours == 4
        assert specs["BTCUSD"].funding_interval_hours == 8
        assert specs["OILUSD"].funding_interval_hours == 8

    async def test_leverage_is_the_default_leverage_not_a_notional(self) -> None:
        """Discrepancy. `max_leverage_notional` is a USD ceiling (gold: 50000);
        reading it as a leverage would be 50,000x."""
        specs = {spec.symbol: spec for spec in await adapter(self.ROUTES).product_specs()}
        for spec in specs.values():
            assert Decimal(1) <= spec.max_leverage_venue <= Decimal(500), spec.symbol
        # And it is consistent with the margin: leverage = 100 / initial margin %.
        gold = specs["XAUTUSD"]
        assert gold.initial_margin_fraction is not None
        assert gold.max_leverage_venue * gold.initial_margin_fraction == Decimal(1)

    async def test_a_margin_percentage_becomes_a_fraction(self) -> None:
        """Verified: the venue sends percentages ("1" for gold, at 100x).

        Read as a fraction that is a margin of 100% and every figure a hundred
        times too large; 0019's CHECK (<= 1) would catch "2" but not "1".
        """
        specs = {spec.symbol: spec for spec in await adapter(self.ROUTES).product_specs()}
        raw = {r["symbol"]: r for r in sample("products.json")["result"]}
        assert raw["XAUTUSD"]["initial_margin"] == "1"
        assert specs["XAUTUSD"].initial_margin_fraction == Decimal("0.01")
        assert specs["XAUTUSD"].maintenance_margin_fraction == Decimal("0.005")
        assert specs["XAUTUSD"].has_margin_fields

    async def test_the_fractions_stay_inside_what_the_schema_accepts(self) -> None:
        """0019 refuses anything above 1."""
        for spec in await adapter(self.ROUTES).product_specs():
            for fraction in (spec.initial_margin_fraction, spec.maintenance_margin_fraction):
                assert fraction is not None
                assert Decimal(0) < fraction <= Decimal(1), spec.symbol

    async def test_maintenance_is_below_initial_for_every_product(self) -> None:
        """0019's other constraint. The reverse means liquidation on entry."""
        for spec in await adapter(self.ROUTES).product_specs():
            assert spec.initial_margin_fraction is not None
            assert spec.maintenance_margin_fraction is not None
            assert spec.maintenance_margin_fraction <= spec.initial_margin_fraction

    async def test_the_liquidation_penalty_factor_is_not_read_as_a_fee_rate(self) -> None:
        """Discrepancy. It is a factor (0.2 for gold); as a fee rate that is 20%."""
        for spec in await adapter(self.ROUTES).product_specs():
            assert spec.liquidation_fee_rate is None

    async def test_every_product_in_the_list_parses(self) -> None:
        """The whole list, not just gold."""
        specs = await adapter(self.ROUTES).product_specs()
        assert len(specs) == 9

    async def test_a_second_page_is_followed(self) -> None:
        """`meta.after` is a cursor; stopping at the first page would make the
        sync report everything beyond it as no longer listed."""
        page1 = sample("products_page1.json")
        assert page1["meta"]["after"]
        full = sample("products.json")["result"]
        second = [row for row in full if row["symbol"] in {"OILUSD", "BTCUSD"}]
        seen: list[str | None] = []

        def handler(request: httpx.Request) -> httpx.Response:
            after = request.url.params.get("after")
            seen.append(after)
            if after is None:
                return httpx.Response(200, json=page1)
            return httpx.Response(
                200, json={"success": True, "meta": {"after": None}, "result": second}
            )

        client = httpx.AsyncClient(
            transport=httpx.MockTransport(handler), base_url="https://venue.test"
        )
        feed = DeltaMarketData(client, paths=PATHS, clock=lambda: FIXTURE_TIME)
        specs = await feed.product_specs()

        assert seen == [None, page1["meta"]["after"]]
        assert len(specs) == len(page1["result"]) + 2

    async def test_a_product_with_no_symbol_is_refused(self) -> None:
        feed = adapter({PATHS.products: {"success": True, "result": [{"id": 1}]}})
        with pytest.raises(VenueBadResponse, match="no symbol"):
            await feed.product_specs()

    async def test_a_product_list_that_is_not_a_list_is_refused(self) -> None:
        feed = adapter({PATHS.products: {"success": True, "result": {"symbol": "X"}}})
        with pytest.raises(VenueBadResponse, match="did not return a list"):
            await feed.product_specs()


def test_a_margin_fraction_of_none_stays_none() -> None:
    """ "The venue did not tell us" is not zero. 0019 stops a null being listed."""
    assert _fraction(None) is None
    assert _fraction("") is None


# ---------------------------------------------------------------------------
# Prices
# ---------------------------------------------------------------------------


class TestLatestPrice:
    async def test_the_prices_come_through_as_decimals(self) -> None:
        feed = adapter({PATHS.tickers: "ticker_xautusd.json"})
        price = await feed.latest_price("XAUTUSD")
        raw = sample("ticker_xautusd.json")["result"]

        assert price.mark == Decimal(raw["mark_price"])
        assert price.index_price == Decimal(raw["spot_price"])
        # Nested under `quotes` in the real payload, which is the shape worth pinning.
        assert price.best_bid == Decimal(raw["quotes"]["best_bid"])
        assert price.best_ask == Decimal(raw["quotes"]["best_ask"])
        assert all(
            isinstance(value, Decimal)
            for value in (price.mark, price.index_price, price.best_bid, price.best_ask, price.last)
        )

    async def test_last_is_exact_although_the_venue_sends_it_as_a_json_number(self) -> None:
        """Discrepancy. `close` is a JSON number where the other prices are
        strings. Read through a binary float it can carry error into a Decimal;
        the adapter parses fractions as Decimal in the first place."""
        raw_text = (FIXTURES / "ticker_xautusd.json").read_text(encoding="utf-8")
        assert '"close": ' in raw_text and '"close": "' not in raw_text
        price = await adapter({PATHS.tickers: "ticker_xautusd.json"}).latest_price("XAUTUSD")
        written = sample("ticker_xautusd.json")["result"]["close"]
        assert price.last == Decimal(repr(written))

    async def test_the_venue_timestamp_is_used_not_our_clock(self) -> None:
        """Staleness is measured from when the venue says the price was true.
        Stamping it with our own clock on arrival would make every price look
        fresh, which is rule 11 defeated by its own data path."""
        raw = sample("ticker_xautusd.json")["result"]
        feed = adapter({PATHS.tickers: "ticker_xautusd.json"}, clock=lambda: TICKER_TIME)
        price = await feed.latest_price("XAUTUSD")
        assert price.ts == datetime.fromtimestamp(raw["timestamp"] / 1_000_000, tz=UTC)
        assert price.ts != TICKER_TIME

    async def test_the_window_start_is_not_mistaken_for_the_timestamp(self) -> None:
        """Discrepancy. `time` is the start of the 24-hour statistics window,
        which is 14 hours before `timestamp` in the sample. Using it would make
        every price look stale (or, worse, a clock bug look like a stale price)."""
        raw = sample("ticker_xautusd.json")["result"]
        price = await adapter({PATHS.tickers: "ticker_xautusd.json"}).latest_price("XAUTUSD")
        window = datetime.fromisoformat(raw["time"].replace("Z", "+00:00"))
        assert price.ts != window

    @pytest.mark.parametrize(
        "symbol",
        ["XAUTUSD", "SLVONUSD", "OILUSD", "QQQBUSD", "SPYBUSD", "NVDABUSD", "TSLABUSD", "AAPLBUSD"],
    )
    async def test_all_eight_tickers_parse_with_a_mark(self, symbol: str) -> None:
        feed = adapter({PATHS.tickers: f"ticker_{symbol.lower()}.json"}, clock=lambda: TICKER_TIME)
        price = await feed.latest_price(symbol)
        assert price.mark is not None and price.mark > 0
        assert price.best_bid is not None and price.best_ask is not None
        assert price.best_bid < price.best_ask

    async def test_an_unlisted_symbol_is_a_bad_response(self) -> None:
        """Discrepancy. The venue answers HTTP 200 with `result: null` for a
        symbol it does not list (the repo's default FX symbol, USDINR, is one),
        not a 404. A caller must see that as a failure, not an empty price."""
        assert sample("ticker_unknown_symbol.json") == {"success": True, "result": None}
        feed = adapter({PATHS.tickers: "ticker_unknown_symbol.json"})
        with pytest.raises(VenueBadResponse, match="not an object"):
            await feed.latest_price("USDINR")

    async def test_a_ticker_with_no_mark_price_reads_as_down(self) -> None:
        """A product whose index has not started. Built from a sample ticker with
        the mark removed."""
        raw = sample("ticker_slvonusd.json")
        del raw["result"]["mark_price"]
        feed = adapter({PATHS.tickers: raw})
        price = await feed.latest_price("SLVONUSD")

        assert price.mark is None
        assert price.best_bid is not None
        state = price.state(price.ts, stale_after_s=10, blocked_after_s=30)
        assert state is FeedState.DOWN
        assert not state.allows_new_entries

    async def test_an_unparseable_price_is_absent_rather_than_fatal(self) -> None:
        """One bad field must not take the whole snapshot out."""
        feed = adapter(
            {
                PATHS.tickers: {
                    "success": True,
                    "result": {"mark_price": "not-a-number", "close": "4120.50"},
                }
            }
        )
        price = await feed.latest_price("XAUTUSD")
        assert price.mark is None
        assert price.last == Decimal("4120.50")


# ---------------------------------------------------------------------------
# Order books
# ---------------------------------------------------------------------------


class TestOrderBook:
    ROUTES: ClassVar[dict[str, object]] = {PATHS.orderbook: "orderbook_xautusd.json"}

    async def test_both_sides_parse_best_first(self) -> None:
        book = await adapter(self.ROUTES).order_book("XAUTUSD", levels=20)
        raw = sample("orderbook_xautusd.json")["result"]

        assert len(book.bids) == len(book.asks) == 20
        assert book.best_bid == Decimal(raw["buy"][0]["price"])
        assert book.best_ask == Decimal(raw["sell"][0]["price"])
        assert [level.price for level in book.bids] == sorted(
            (level.price for level in book.bids), reverse=True
        )
        assert [level.price for level in book.asks] == sorted(level.price for level in book.asks)
        assert book.best_bid < book.best_ask

    async def test_the_time_is_last_updated_at_in_microseconds(self) -> None:
        """Discrepancy. There is no `timestamp` and no `sequence_no`."""
        raw = sample("orderbook_xautusd.json")["result"]
        assert "timestamp" not in raw and "sequence_no" not in raw
        book = await adapter(self.ROUTES).order_book("XAUTUSD", levels=20)
        assert book.ts == datetime.fromtimestamp(raw["last_updated_at"] / 1_000_000, tz=UTC)
        assert book.venue_sequence is None

    async def test_sizes_are_whole_contracts(self) -> None:
        book = await adapter(self.ROUTES).order_book("XAUTUSD", levels=20)
        assert all(level.size == level.size.to_integral_value() for level in book.bids)

    async def test_the_spread_is_computable_from_it(self) -> None:
        book = await adapter(self.ROUTES).order_book("XAUTUSD", levels=20)
        spread = book.spread_bps
        assert spread is not None
        assert Decimal(0) < spread < Decimal(50)

    async def test_it_truncates_to_the_levels_asked_for(self) -> None:
        """The venue may send more than asked (it does, with no `depth`).
        Recording 50 levels where the schema says 20 fails 0019's constraint at
        insert time, which is a much worse place to find out."""
        book = await adapter(self.ROUTES).order_book("XAUTUSD", levels=2)
        raw = sample("orderbook_xautusd.json")["result"]
        assert len(book.bids) == len(book.asks) == 2
        assert book.bids[0].price == Decimal(raw["buy"][0]["price"])

    async def test_an_unlisted_symbol_is_a_bad_response_not_an_outage(self) -> None:
        """Verified: HTTP 400 with `{"error": {"code": "invalid_contract"}}`."""
        assert sample("orderbook_unknown_symbol.json")["error"]["code"] == "invalid_contract"
        body = sample("orderbook_unknown_symbol.json")
        feed = adapter({PATHS.orderbook: body}, status=400)
        with pytest.raises(VenueBadResponse, match="400"):
            await feed.order_book("NOPEUSD", levels=5)

    async def test_a_book_side_that_is_not_a_list_is_refused(self) -> None:
        feed = adapter({PATHS.orderbook: {"success": True, "result": {"buy": "nope", "sell": []}}})
        with pytest.raises(VenueBadResponse, match="not a list"):
            await feed.order_book("XAUTUSD", levels=20)


# ---------------------------------------------------------------------------
# Candles
# ---------------------------------------------------------------------------


def candle_window(name: str) -> tuple[datetime, datetime, list[dict[str, Any]]]:
    """The sample's own range, as the arguments that would ask for it."""
    rows = sample(name)["result"]
    times = [row["time"] for row in rows]
    return (
        datetime.fromtimestamp(min(times), tz=UTC),
        datetime.fromtimestamp(max(times) + 1, tz=UTC),
        rows,
    )


class TestCandles:
    ROUTES: ClassVar[dict[str, object]] = {PATHS.candles: "candles_xautusd_1m.json"}

    async def test_they_come_back_oldest_first(self) -> None:
        """Verified: the venue sends newest first. Every consumer assumes
        ascending, and a reversed series produces a plausible-looking wrong
        answer rather than an error."""
        start, end, rows = candle_window("candles_xautusd_1m.json")
        assert rows[0]["time"] > rows[-1]["time"]

        series = await adapter(self.ROUTES).candles("XAUTUSD", Resolution.MINUTE, start, end)
        stamps = [candle.ts for candle in series.candles]
        assert stamps == sorted(stamps)
        assert len(stamps) == len(rows)

    async def test_the_time_is_in_seconds_and_is_the_bar_open(self) -> None:
        start, end, _rows = candle_window("candles_xautusd_1m.json")
        series = await adapter(self.ROUTES).candles("XAUTUSD", Resolution.MINUTE, start, end)
        assert series.candles[0].ts == start
        assert series.candles[1].ts - series.candles[0].ts == timedelta(minutes=1)

    async def test_the_fields_map_across_as_decimals(self) -> None:
        start, end, rows = candle_window("candles_xautusd_1m.json")
        series = await adapter(self.ROUTES).candles("XAUTUSD", Resolution.MINUTE, start, end)
        oldest = min(rows, key=lambda row: row["time"])
        first = series.candles[0]
        assert first.open == Decimal(repr(oldest["open"]))
        assert first.high == Decimal(repr(oldest["high"]))
        assert first.low == Decimal(repr(oldest["low"]))
        assert first.close == Decimal(repr(oldest["close"]))
        assert first.volume == Decimal(repr(oldest["volume"]))
        assert first.low <= first.open <= first.high

    async def test_the_source_is_labelled_and_is_not_backup(self) -> None:
        start, end, _ = candle_window("candles_xautusd_1m.json")
        series = await adapter(self.ROUTES).candles("XAUTUSD", Resolution.MINUTE, start, end)
        assert series.source == "delta"
        assert not series.is_backup

    async def test_the_end_is_exclusive_although_the_venue_includes_it(self) -> None:
        """Discrepancy. The venue returns a bar that opens exactly at `end`.
        The protocol says [start, end); two pages meeting at a boundary would
        otherwise count that bar twice."""
        start, _end, rows = candle_window("candles_xautusd_1m.json")
        newest = datetime.fromtimestamp(max(row["time"] for row in rows), tz=UTC)
        series = await adapter(self.ROUTES).candles("XAUTUSD", Resolution.MINUTE, start, newest)
        assert series.candles[-1].ts < newest
        assert len(series.candles) == len(rows) - 1

    @pytest.mark.parametrize(
        ("name", "resolution"),
        [
            ("candles_xautusd_15m.json", Resolution.QUARTER_HOUR),
            ("candles_xautusd_1h.json", Resolution.HOUR),
            ("candles_xautusd_1d.json", Resolution.DAY),
            ("candles_oilusd_1d.json", Resolution.DAY),
        ],
    )
    async def test_every_stored_resolution_parses(self, name: str, resolution: Resolution) -> None:
        start, end, rows = candle_window(name)
        series = await adapter({PATHS.candles: name}).candles("XAUTUSD", resolution, start, end)
        assert len(series.candles) == len(rows)

    async def test_a_long_request_is_paged_because_the_venue_cuts_silently(self) -> None:
        """Discrepancy. Five days of 1-minute bars (7,200) came back as 4,000,
        newest first, with success true and no marker: the oldest 3,200 were
        simply absent. The adapter must not make one request for that."""
        asked: list[tuple[int, int]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            first = int(request.url.params["start"])
            last = int(request.url.params["end"])
            asked.append((first, last))
            rows = [
                {"time": t, "open": "1.5", "high": "2.5", "low": "1.0", "close": "2.0", "volume": 1}
                for t in range(first - first % 60 + 60 * (first % 60 > 0), last + 1, 60)
            ]
            rows.reverse()
            return httpx.Response(200, json={"success": True, "result": rows})

        client = httpx.AsyncClient(
            transport=httpx.MockTransport(handler), base_url="https://venue.test"
        )
        feed = DeltaMarketData(client, paths=PATHS, clock=lambda: FIXTURE_TIME)
        end = FIXTURE_TIME
        series = await feed.candles("XAUTUSD", Resolution.MINUTE, end - timedelta(days=5), end)

        assert len(asked) >= 4
        assert all((last - first) / 60 < 4_000 for first, last in asked)
        assert len(series.candles) == 5 * 24 * 60
        stamps = [candle.ts for candle in series.candles]
        assert stamps == sorted(set(stamps))

    async def test_an_unknown_symbol_is_an_empty_series_not_an_error(self) -> None:
        """Verified: HTTP 200 with an empty list. A caller that cannot tell this
        from "no trading in the window" has to check the product list first."""
        feed = adapter({PATHS.candles: {"success": True, "result": []}})
        series = await feed.candles(
            "NOPEUSD", Resolution.MINUTE, FIXTURE_TIME, FIXTURE_TIME + timedelta(hours=1)
        )
        assert series.candles == ()


# ---------------------------------------------------------------------------
# Funding
# ---------------------------------------------------------------------------


def funding_routes(symbol: str, resolution: str = "1h") -> dict[str, object]:
    """Funding is a candle series on FUNDING:<symbol>; the interval comes from
    the symbol's own product record. More specific route first."""
    return {
        f"{PATHS.products}/": f"product_{symbol.lower()}.json",
        PATHS.candles: f"funding_{symbol.lower()}_{resolution}.json",
    }


class TestFunding:
    async def test_the_documented_funding_path_does_not_exist(self) -> None:
        """Discrepancy, the headline one. `/v2/history/funding` is a 404."""
        assert sample("funding_documented_path_404.json") == {"_non_json_body": "Not Found"}
        assert not hasattr(PATHS, "funding")

    async def test_it_asks_the_candles_endpoint_for_the_funding_symbol(self) -> None:
        asked: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            asked.append(request)
            if request.url.path.startswith(PATHS.products):
                return httpx.Response(200, content=fixture("product_xautusd.json"))
            return httpx.Response(200, content=fixture("funding_xautusd_1h.json"))

        client = httpx.AsyncClient(
            transport=httpx.MockTransport(handler), base_url="https://venue.test"
        )
        feed = DeltaMarketData(client, paths=PATHS, clock=lambda: FIXTURE_TIME)
        start, end, _ = candle_window("funding_xautusd_1h.json")
        await feed.funding("XAUTUSD", start, end)

        candle_calls = [r for r in asked if r.url.path == PATHS.candles]
        assert candle_calls
        assert all(r.url.params["symbol"] == "FUNDING:XAUTUSD" for r in candle_calls)

    async def test_the_rate_is_a_percentage_turned_into_a_fraction(self) -> None:
        """Discrepancy. The venue sends 0.01 meaning 0.01%; the funding_rates
        table stores a fraction of notional. Unconverted, funding is read a
        hundred times too large."""
        start, end, rows = candle_window("funding_btcusd_1h.json")
        rates = await adapter(funding_routes("BTCUSD")).funding("BTCUSD", start, end)

        sent = {Decimal(repr(row["close"])) for row in rows}
        assert {rate.rate * 100 for rate in rates} <= sent
        assert all(abs(rate.rate) < Decimal("0.001") for rate in rates)

    async def test_one_observation_per_settlement_window(self) -> None:
        """The series is hourly but the rate only changes every interval, so
        one bar per window is kept: BTC settles every 8 hours, gold every 4."""
        start, end, _ = candle_window("funding_btcusd_1h.json")
        btc = await adapter(funding_routes("BTCUSD")).funding("BTCUSD", start, end)
        assert all(rate.interval_hours == 8 for rate in btc)
        assert all(rate.ts.hour % 8 == 0 and rate.ts.minute == 0 for rate in btc)

        start, end, _ = candle_window("funding_xautusd_1h.json")
        gold = await adapter(funding_routes("XAUTUSD")).funding("XAUTUSD", start, end)
        assert all(rate.interval_hours == 4 for rate in gold)
        assert all(rate.ts.hour % 4 == 0 for rate in gold)
        assert [rate.ts for rate in gold] == sorted(rate.ts for rate in gold)

    async def test_a_window_still_running_is_predicted_and_a_finished_one_is_not(self) -> None:
        start, end, rows = candle_window("funding_btcusd_1h.json")
        newest = datetime.fromtimestamp(max(row["time"] for row in rows), tz=UTC)

        during = adapter(funding_routes("BTCUSD"), clock=lambda: newest + timedelta(minutes=30))
        rates = await during.funding("BTCUSD", start, end)
        assert rates[-1].predicted
        assert not any(rate.predicted for rate in rates[:-1])

        later = adapter(funding_routes("BTCUSD"), clock=lambda: newest + timedelta(days=2))
        assert not any(rate.predicted for rate in await later.funding("BTCUSD", start, end))

    async def test_the_interval_is_asked_for_once_per_symbol(self) -> None:
        start, end, _ = candle_window("funding_btcusd_1h.json")
        calls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request.url.path)
            name = (
                "product_btcusd.json"
                if request.url.path.startswith(PATHS.products)
                else "funding_btcusd_1h.json"
            )
            return httpx.Response(200, content=fixture(name))

        client = httpx.AsyncClient(
            transport=httpx.MockTransport(handler), base_url="https://venue.test"
        )
        feed = DeltaMarketData(client, paths=PATHS, clock=lambda: FIXTURE_TIME)
        await feed.funding("BTCUSD", start, end)
        await feed.funding("BTCUSD", start, end)
        assert sum(path.startswith(PATHS.products) for path in calls) == 1


# ---------------------------------------------------------------------------
# Timestamps
# ---------------------------------------------------------------------------


class TestTimestampHandling:
    """The venue mixes seconds and microseconds between payloads."""

    def test_microseconds_are_recognised(self) -> None:
        assert _timestamp(1_794_052_800_000_000, "t") == FIXTURE_TIME

    def test_seconds_are_recognised(self) -> None:
        assert _timestamp(1_794_052_800, "t") == FIXTURE_TIME

    def test_the_two_agree(self) -> None:
        """The whole point: the same instant, written two ways."""
        assert _timestamp(1_794_052_800, "t") == _timestamp(1_794_052_800_000_000, "t")

    def test_every_timestamp_is_aware(self) -> None:
        """A naive one would be compared against an aware now and raise, or
        worse, be assumed local and read five hours out."""
        assert _timestamp(1_794_052_800, "t").tzinfo is not None

    def test_nonsense_is_refused(self) -> None:
        with pytest.raises(VenueBadResponse):
            _timestamp("tomorrow", "t")


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class TestErrorMapping:
    async def test_a_500_is_unavailable_and_retryable(self) -> None:
        feed = adapter({PATHS.products: {"result": []}}, status=503)
        with pytest.raises(VenueUnavailable, match="503"):
            await feed.product_specs()

    async def test_a_429_is_rate_limited(self) -> None:
        feed = adapter({PATHS.products: {"result": []}}, status=429)
        with pytest.raises(VenueRateLimited):
            await feed.product_specs()

    async def test_a_404_is_a_bad_response_not_an_outage(self) -> None:
        """An outage is transient and a wrong path is not. Retrying the second
        forever is how a feed looks busy while delivering nothing."""
        feed = adapter({})
        with pytest.raises(VenueBadResponse, match="404"):
            await feed.product_specs()

    async def test_a_body_that_is_not_json_is_a_bad_response(self) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=b"<html>maintenance</html>")

        client = httpx.AsyncClient(
            transport=httpx.MockTransport(handler), base_url="https://venue.test"
        )
        feed = DeltaMarketData(client, paths=PATHS, clock=lambda: FIXTURE_TIME)
        with pytest.raises(VenueBadResponse, match="not JSON"):
            await feed.product_specs()

    async def test_success_false_is_reported_with_the_venues_reason(self) -> None:
        feed = adapter({PATHS.products: {"success": False, "error": {"code": "bad_symbol"}}})
        with pytest.raises(VenueBadResponse, match="reported failure"):
            await feed.product_specs()

    async def test_a_transport_failure_is_unavailable(self) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectTimeout("no route to host")

        client = httpx.AsyncClient(
            transport=httpx.MockTransport(handler), base_url="https://venue.test"
        )
        feed = DeltaMarketData(client, paths=PATHS, clock=lambda: FIXTURE_TIME)
        with pytest.raises(VenueUnavailable, match="failed"):
            await feed.product_specs()


# ---------------------------------------------------------------------------
# The rate budget
# ---------------------------------------------------------------------------


UNKNOWN = "/v2/something-new"
"""An endpoint with no published weight, so it counts the default 10."""


class TestTheRateBudget:
    """Spec 01 acceptance test 3: weight stays under budget, shedding at 8,000."""

    def test_an_unknown_endpoint_counts_ten(self) -> None:
        """A guess that is too high is safe; too low is a rate limit."""
        budget = RateBudget()
        assert budget.weight_for("/v2/something-new") == DEFAULT_WEIGHT
        assert DEFAULT_WEIGHT == 10

    def test_a_known_endpoint_uses_its_weight(self) -> None:
        budget = RateBudget(weights={"/v2/products": 50})
        assert budget.weight_for("/v2/products") == 50

    def test_a_path_below_a_known_endpoint_uses_that_endpoints_weight(self) -> None:
        """One market's ticker is read at ``/v2/tickers/<symbol>``."""
        budget = RateBudget()
        assert budget.weight_for("/v2/tickers") == PUBLISHED_WEIGHTS["/v2/tickers"] == 3
        assert budget.weight_for("/v2/tickers/XAUTUSD") == 3
        assert budget.weight_for("/v2/l2orderbook/XAUTUSD") == 3
        assert budget.weight_for("/v2/tickers-archive") == DEFAULT_WEIGHT

    def test_a_configured_weight_goes_over_the_published_one(self) -> None:
        budget = RateBudget(weights={"/v2/tickers": 7})
        assert budget.weight_for("/v2/tickers/XAUTUSD") == 7
        assert budget.weight_for("/v2/products") == 3

    def test_polling_every_market_never_uses_up_the_default_budget(self) -> None:
        """Eight tickers every 2 s, as the engine reads them, for ten minutes.

        Counted at 10 each this refused prices for up to 30 s in every five
        minutes, and a price that old blocks new trades (25 Dec 2026).
        """
        budget = RateBudget()
        for tick in range(300):
            now = FIXTURE_TIME + timedelta(seconds=2 * tick)
            for market in range(8):
                path = f"/v2/tickers/MARKET{market}"
                assert not budget.would_exceed(path, now)
                budget.charge(path, now)
            assert not budget.should_shed(now)

    def test_spending_accumulates(self) -> None:
        budget = RateBudget()
        for _ in range(5):
            budget.charge(UNKNOWN, FIXTURE_TIME)
        assert budget.spent(FIXTURE_TIME) == 50

    def test_shedding_starts_at_eight_thousand(self) -> None:
        budget = RateBudget(budget=10_000, shed_at=8_000)
        for _ in range(799):  # 7,990
            budget.charge(UNKNOWN, FIXTURE_TIME)
        assert not budget.should_shed(FIXTURE_TIME)

        budget.charge(UNKNOWN, FIXTURE_TIME)  # 8,000
        assert budget.should_shed(FIXTURE_TIME)

    def test_the_window_rolls_rather_than_resetting(self) -> None:
        """A counter reset every five minutes allows a double-rate burst across
        the boundary — which is exactly when a reconnect storm happens."""
        budget = RateBudget(window_seconds=300)
        for _ in range(100):
            budget.charge(UNKNOWN, FIXTURE_TIME)
        assert budget.spent(FIXTURE_TIME) == 1_000

        # Four minutes on: still inside the window.
        assert budget.spent(FIXTURE_TIME + timedelta(minutes=4)) == 1_000
        # Six minutes on: drained.
        assert budget.spent(FIXTURE_TIME + timedelta(minutes=6)) == 0

    def test_the_budget_refuses_a_request_that_would_exceed_it(self) -> None:
        budget = RateBudget(budget=20)
        budget.charge(UNKNOWN, FIXTURE_TIME)
        assert not budget.would_exceed(UNKNOWN, FIXTURE_TIME)
        budget.charge(UNKNOWN, FIXTURE_TIME)
        assert budget.would_exceed(UNKNOWN, FIXTURE_TIME)

    async def test_the_adapter_refuses_rather_than_overspending(self) -> None:
        budget = RateBudget(budget=3)
        feed = adapter({PATHS.products: "products.json"}, budget=budget)

        await feed.product_specs()  # spends the lot
        with pytest.raises(VenueRateLimited, match="budget"):
            await feed.product_specs()

    async def test_the_budget_frees_up_as_the_window_moves(self) -> None:
        clock = {"now": FIXTURE_TIME}
        budget = RateBudget(budget=3, window_seconds=300)
        feed = adapter({PATHS.products: "products.json"}, budget=budget, clock=lambda: clock["now"])

        await feed.product_specs()
        clock["now"] = FIXTURE_TIME + timedelta(minutes=6)
        # No exception: the earlier spend has aged out.
        await feed.product_specs()

    def test_shedding_is_below_the_budget_or_it_never_happens(self) -> None:
        """Pinned here as well as in the config validator, because the two
        numbers travel together and only the pair is meaningful."""
        budget = RateBudget()
        assert budget.shed_at < budget.budget


# ---------------------------------------------------------------------------
# The live feed (pytest -m network)
# ---------------------------------------------------------------------------


BETA = ("XAUTUSD", "SLVONUSD", "OILUSD", "QQQBUSD", "SPYBUSD", "NVDABUSD", "TSLABUSD", "AAPLBUSD")


@pytest.fixture
async def live() -> AsyncIterator[DeltaMarketData]:
    """The real adapter on the real public host. No header but a user agent."""
    async with httpx.AsyncClient(
        base_url="https://api.india.delta.exchange",
        timeout=httpx.Timeout(20.0),
        headers={"user-agent": "fortitude-network-tests/1", "accept": "application/json"},
    ) as client:
        yield DeltaMarketData(client)


@pytest.mark.network
class TestLiveFeed:
    """Spec 01's gate, and the check that the fixtures above still describe the
    venue. Public, unauthenticated reads only. If a test here goes red and the
    fixture tests stay green, the venue has changed shape: update
    ``fixtures/venue/make_sample.py`` to match."""

    async def test_all_eight_beta_products_are_listed_with_usable_numbers(
        self, live: DeltaMarketData
    ) -> None:
        specs = {spec.symbol: spec for spec in await live.product_specs()}
        for symbol in BETA:
            spec = specs[symbol]
            assert spec.has_margin_fields, symbol
            assert spec.initial_margin_fraction is not None
            assert spec.maintenance_margin_fraction is not None
            assert Decimal(0) < spec.maintenance_margin_fraction < spec.initial_margin_fraction <= 1
            assert spec.contract_value > 0 and spec.tick_size > 0
            assert spec.funding_interval_hours in {1, 2, 4, 8}
            assert spec.max_leverage_venue * spec.initial_margin_fraction == Decimal(1)

    async def test_all_eight_show_a_fresh_mark_and_a_twenty_level_book(
        self, live: DeltaMarketData
    ) -> None:
        now = datetime.now(UTC)
        for symbol in BETA:
            price = await live.latest_price(symbol)
            assert price.mark is not None and price.mark > 0, symbol
            assert price.state(now, stale_after_s=10, blocked_after_s=30) is not FeedState.DOWN
            book = await live.order_book(symbol, levels=20)
            assert len(book.bids) == len(book.asks) == 20, symbol
            assert book.best_bid is not None and book.best_ask is not None
            assert book.best_bid < book.best_ask, symbol

    async def test_candles_come_back_ascending_inside_the_asked_range(
        self, live: DeltaMarketData
    ) -> None:
        end = datetime.now(UTC)
        start = end - timedelta(hours=2)
        series = await live.candles("XAUTUSD", Resolution.MINUTE, start, end)
        stamps = [candle.ts for candle in series.candles]
        assert len(stamps) > 60
        assert stamps == sorted(set(stamps))
        assert all(start <= stamp < end for stamp in stamps)

    async def test_a_long_candle_request_is_not_silently_cut_short(
        self, live: DeltaMarketData
    ) -> None:
        """Five days of 1-minute bars is more than the venue returns in one
        reply. Gold trades 24x5, so allow for the weekend gap but not for 3,000
        missing bars."""
        end = datetime.now(UTC)
        series = await live.candles("XAUTUSD", Resolution.MINUTE, end - timedelta(days=5), end)
        assert len(series.candles) > 4_000

    async def test_funding_is_a_small_fraction_on_the_settlement_grid(
        self, live: DeltaMarketData
    ) -> None:
        end = datetime.now(UTC)
        rates = await live.funding("XAUTUSD", end - timedelta(days=2), end)
        assert len(rates) >= 6
        assert all(abs(rate.rate) < Decimal("0.01") for rate in rates)
        assert {rate.interval_hours for rate in rates} == {rates[0].interval_hours}
        assert rates[-1].predicted

    async def test_the_documented_funding_path_is_still_absent(self, live: DeltaMarketData) -> None:
        """If this ever starts answering, the funding design should be revisited."""
        response = await live._client.get("/v2/history/funding", params={"symbol": "XAUTUSD"})
        assert response.status_code == httpx.codes.NOT_FOUND
