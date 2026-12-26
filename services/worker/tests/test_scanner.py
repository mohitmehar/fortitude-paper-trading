"""The desk's scanning job, against recorded-shape fixtures. The network is never touched."""

from __future__ import annotations

import socket
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from fortitude_worker.jobs.market_scan import run_idea_scout, run_market_scan
from fortitude_worker.scanner.evidence import funding_by_venue, spreads
from fortitude_worker.scanner.fetch import (
    FetchError,
    FixtureFetcher,
    HttpPublicFetcher,
    check_public_url,
)
from fortitude_worker.scanner.ideas import FeedMapping, looks_like_code, one_line, parse_idea_feed
from fortitude_worker.scanner.models import IdeaRecord, InMemorySink
from fortitude_worker.scanner.venues import ScanParseError, WatchList, collect_bybit

FIXTURES = Path(__file__).parent / "fixtures" / "scan"
NOW = datetime(2026, 11, 7, 3, 0, tzinfo=UTC)
WATCH = WatchList(
    binance=("BTCUSDT", "ETHUSDT"),
    bybit=("BTCUSDT", "ETHUSDT"),
    okx=("BTC-USDT-SWAP", "ETH-USDT-SWAP"),
    delta=("BTCUSD", "ETHUSD"),
)
ROUTES = {
    "fapi.binance.com/fapi/v1/premiumIndex": "binance_premiumIndex.json",
    "fapi.binance.com/fapi/v1/ticker/24hr": "binance_ticker24hr.json",
    "fapi.binance.com/fapi/v1/ticker/bookTicker": "binance_bookTicker.json",
    "fapi.binance.com/fapi/v1/openInterest?BTCUSDT": "binance_openInterest_BTCUSDT.json",
    "fapi.binance.com/fapi/v1/openInterest?ETHUSDT": "binance_openInterest_ETHUSDT.json",
    "fapi.binance.com/fapi/v1/exchangeInfo": "binance_exchangeInfo.json",
    "api.bybit.com/v5/market/tickers": "bybit_tickers.json",
    "www.okx.com/api/v5/market/tickers": "okx_tickers.json",
    "www.okx.com/api/v5/public/open-interest": "okx_open-interest.json",
    "www.okx.com/api/v5/public/funding-rate?BTC-USDT-SWAP": "okx_funding-rate_BTC.json",
    "www.okx.com/api/v5/public/funding-rate?ETH-USDT-SWAP": "okx_funding-rate_ETH.json",
    "api.india.delta.exchange/v2/tickers": "delta_tickers.json",
}


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Belt and braces: any socket a test opens is a bug."""

    def refuse(*_a: object, **_k: object) -> None:
        raise AssertionError("the scanner tests must not open a socket")

    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


async def scan(only: list[str] | None = None) -> tuple[InMemorySink, FixtureFetcher]:
    fetcher = FixtureFetcher(FIXTURES, ROUTES)
    sink = InMemorySink()
    report = await run_market_scan(fetcher, sink, now=NOW, watch=WATCH, only=only)
    assert report.failures == [], report.failures
    return sink, fetcher


async def test_every_observation_carries_its_source_and_time() -> None:
    sink, _ = await scan()
    assert sink.observations
    for o in sink.observations:
        assert o.source_url.startswith("https://")
        assert o.fetched_at == NOW
        assert isinstance(o.value, Decimal)


async def test_what_is_collected_is_public_market_data_only() -> None:
    sink, _ = await scan()
    assert {o.metric for o in sink.observations} == {
        "funding_rate",
        "open_interest",
        "volume_24h",
        "turnover_24h",
        "spread_bps",
        "tick_size",
    }
    # One venue, by the owner's decision of 12 Nov 2026. The assertion is kept
    # as an equality rather than a membership check on purpose: if a second
    # venue is ever wired back in, this should fail and make someone say so.
    assert {o.venue for o in sink.observations} == {"binance"}
    # Only watched symbols are kept.
    assert not {o.symbol for o in sink.observations} & {"XRPUSDT", "DOGEUSDT"}


async def test_values_are_exact_decimals_with_the_venue_timestamp() -> None:
    sink, _ = await scan(["binance"])
    funding = next(
        o for o in sink.observations if o.symbol == "BTCUSDT" and o.metric == "funding_rate"
    )
    assert funding.value == Decimal("0.00010000")
    assert funding.venue_time == datetime.fromtimestamp(1762500000, tz=UTC)
    assert "premiumIndex" in funding.source_url
    spread = next(
        o for o in sink.observations if o.symbol == "BTCUSDT" and o.metric == "spread_bps"
    )
    assert spread.derived is True
    # (100100.10 - 100100.00) / 100100.05 x 10,000 = 0.0099905...
    assert spread.value.quantize(Decimal("0.0001")) == Decimal("0.0100")
    tick = next(o for o in sink.observations if o.metric == "tick_size" and o.symbol == "ETHUSDT")
    assert tick.value == Decimal("0.01")


async def test_open_interest_is_read_per_symbol_with_the_symbol_in_the_url() -> None:
    _, fetcher = await scan(["binance"])
    assert any("openInterest?symbol=BTCUSDT" in url for url in fetcher.requested)


async def test_a_source_with_an_unknown_shape_is_reported_and_writes_nothing() -> None:
    """A source whose shape we do not recognise writes no rows at all.

    This used to break bybit and assert that binance carried on, which is the
    stronger claim. It cannot be made any more: since 12 Nov 2026 there is one
    source, so there is no second one to survive. What still holds, and still
    matters, is that a source we cannot parse writes NOTHING rather than a
    partial set of rows that look like measurements.
    """

    class Broken(FixtureFetcher):
        async def get_json(self, url, params=None):  # type: ignore[no-untyped-def]
            if "binance" in url:
                return url, {"unexpected": []}
            return await super().get_json(url, params)

    sink = InMemorySink()
    report = await run_market_scan(Broken(FIXTURES, ROUTES), sink, now=NOW, watch=WATCH)
    assert [name for name, _ in report.failures] == ["binance"]
    assert sink.observations == []


async def test_a_failed_response_code_is_a_parse_error_not_a_number() -> None:
    class Refused(FixtureFetcher):
        async def get_json(self, url, params=None):  # type: ignore[no-untyped-def]
            return url, {"retCode": 10001, "result": {}}

    with pytest.raises(ScanParseError):
        await collect_bybit(Refused(FIXTURES, {}), ("BTCUSDT",), NOW)


async def test_the_cross_venue_funding_line_cannot_be_produced_from_one_venue() -> None:
    """A cost of the 12 Nov 2026 decision, pinned here rather than left to be found.

    ``funding_by_venue`` emits a line only where an asset was read on two or more
    venues - that comparison IS the evidence. With Binance as the only source it
    can never emit anything, so one of the desk's two kinds of evidence is gone
    until a second venue returns. The function is left exactly as it is, correct
    and dormant, rather than reworded to state a single figure: a lone number is
    a different claim from a comparison, and quietly swapping one for the other
    is how evidence stops meaning anything.
    """
    sink, _ = await scan()
    assert funding_by_venue(sink.observations) == []


async def test_evidence_lines_describe_what_was_read_and_never_what_to_do() -> None:
    sink, _ = await scan()
    lines = spreads(sink.observations)
    assert lines
    assert all(url.startswith("https://") for line in lines for url, _ in line.sources), (
        "every figure keeps the public URL it came from"
    )
    for line in lines:
        lowered = line.text.lower()
        assert not any(w in lowered for w in ("buy", "sell", "should", "opportunity", "profit"))


# -- fetch rules ------------------------------------------------------------


def test_only_allow_listed_https_hosts_without_credentials() -> None:
    check_public_url("https://fapi.binance.com/fapi/v1/premiumIndex", None)
    for url in (
        "http://fapi.binance.com/fapi/v1/premiumIndex",
        "https://evil.example.com/x",
        "https://user:pw@fapi.binance.com/x",
    ):
        with pytest.raises(FetchError):
            check_public_url(url, None)


@pytest.mark.parametrize("name", ["signature", "apiKey", "api_key", "token", "secret"])
def test_a_request_that_needs_a_credential_is_refused(name: str) -> None:
    with pytest.raises(FetchError, match="authenticated"):
        check_public_url("https://fapi.binance.com/fapi/v1/account", {name: "x"})
    with pytest.raises(FetchError, match="authenticated"):
        check_public_url(f"https://fapi.binance.com/fapi/v1/account?{name}=x", None)


async def test_the_real_fetcher_sends_no_credentials_and_does_not_follow_redirects() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/redirect":
            return httpx.Response(302, headers={"location": "https://evil.example.com/"})
        return httpx.Response(200, json=[{"ok": 1}])

    fetcher = HttpPublicFetcher(transport=httpx.MockTransport(handler), requests_per_second=100)
    url, data = await fetcher.get_json("https://fapi.binance.com/fapi/v1/premiumIndex")
    assert data == [{"ok": 1}] and url.endswith("premiumIndex")
    headers = {k.lower() for k in seen[0].headers}
    assert not headers & {"authorization", "x-mbx-apikey", "cookie", "ok-access-key"}
    with pytest.raises(FetchError, match="HTTP 302"):
        await fetcher.get_json("https://fapi.binance.com/redirect")
    with pytest.raises(FetchError, match="allow-list"):
        await fetcher.get_json("https://evil.example.com/")
    await fetcher.aclose()


# -- ideas -----------------------------------------------------------------

MAPPING = FeedMapping(
    source_name="Example marketplace (test)",
    list_path=("data", "strategies"),
    title_key="name",
    summary_key="blurb",
    url_key="link",
)


async def test_ideas_are_pointers_with_no_code() -> None:
    import json

    payload = json.loads((FIXTURES / "ideas_feed.json").read_text())
    ideas = parse_idea_feed(payload, MAPPING, found_on=NOW)
    assert [i.title for i in ideas] == ["Trend rider", "Grid bot", "Long one"]  # http link dropped
    assert ideas[0].one_liner.startswith("Buys breakouts above a 20-day high")
    assert ideas[1].one_liner == ""  # looked like code: dropped, a person must read the source
    assert len(ideas[2].one_liner) <= 160
    assert all(i.licence == "unknown" and i.state == "scouted" for i in ideas)
    # No field of the record can hold code or a rule file.
    assert set(IdeaRecord.__slots__) == {  # type: ignore[attr-defined]
        "source_name",
        "source_url",
        "title",
        "one_liner",
        "found_on",
        "licence",
        "state",
    }
    assert "secret sauce" not in repr(ideas)


def test_code_detection_and_one_liner_limits() -> None:
    assert looks_like_code("def run(self): pass")
    assert looks_like_code("```python\nx = 1\n```")
    assert not looks_like_code("Buys dips in the Nasdaq when the trend is up.")
    assert len(one_line("word " * 100)) <= 160


async def test_the_idea_scout_does_nothing_until_a_feed_is_configured() -> None:
    sink = InMemorySink()
    report = await run_idea_scout(FixtureFetcher(FIXTURES, {}), sink, [], now=NOW)
    assert report.ideas == 0 and sink.ideas == []


async def test_the_idea_scout_reads_a_configured_feed_through_the_same_fetcher_rules() -> None:
    host = frozenset({"example-marketplace.test"})
    fetcher = FixtureFetcher(
        FIXTURES, {"example-marketplace.test/api/strategies": "ideas_feed.json"}, host
    )
    sink = InMemorySink()
    report = await run_idea_scout(
        fetcher, sink, [("https://example-marketplace.test/api/strategies", MAPPING)], now=NOW
    )
    assert report.ideas == 3 and len(sink.ideas) == 3
    blocked = await run_idea_scout(
        FixtureFetcher(FIXTURES, {}),
        InMemorySink(),
        [("https://example-marketplace.test/api/strategies", MAPPING)],
        now=NOW,
    )
    assert blocked.failures and blocked.ideas == 0  # not on the production allow-list
