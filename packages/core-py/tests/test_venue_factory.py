"""``fortitude_core.venues.factory``: the seam owns construction.

Module 1 left ``plan_sync`` as a pure function and no job body, because no
caller outside ``fortitude_core.venues`` may import ``DeltaMarketData`` or hold
an ``httpx`` client - two import-linter contracts, both right. The factory is
the half that was missing. What is tested here is that it hands back the
*protocol* and nothing else, that the offline feeds really are offline, and
that the one feed which can reach a network is the only one prod will accept.

CI never calls the network, so neither does this file: ``recorded`` replays the
pack in ``fixtures/venue`` through a ``MockTransport`` built inside the seam,
and the only test that would open a socket is marked ``network`` and skipped
with a reason.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from fortitude_core.config import ConfigError, Settings
from fortitude_core.instruments import plan_sync
from fortitude_core.venues.base import Resolution, VenueMarketData, VenueName
from fortitude_core.venues.factory import DEFAULT_FIXTURES, open_market_data

NOW = datetime(2026, 11, 7, 12, 0, 0, tzinfo=UTC)
SAMPLE = DEFAULT_FIXTURES.parent / "sample"

BASE = {
    "FORTITUDE_ENV": "local",
    "SERVICE_NAME": "engine",
    "DATABASE_URL_SYSTEM": "postgresql+psycopg://fortitude_system:x@localhost/fortitude",
}


def settings(**overrides: str) -> Settings:
    return Settings({**BASE, **overrides})


def clock() -> datetime:
    return NOW


# ---------------------------------------------------------------------------
# What the caller gets
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("feed", ["delta", "fake", "recorded"])
async def test_every_feed_satisfies_the_seam(feed: str) -> None:
    """The point of the factory: one return type, whatever is behind it.

    ``delta`` is included and opens no socket - constructing the adapter does
    not call anything, and the context manager is exited without a request.
    """
    async with open_market_data(settings(MARKET_DATA_FEED=feed), clock=clock) as market_data:
        assert isinstance(market_data, VenueMarketData)


@pytest.mark.parametrize("feed", ["delta", "fake", "recorded"])
async def test_no_feed_exposes_anything_that_could_take_a_credential(feed: str) -> None:
    """The same assertion the adapter's own suite makes, at the factory.

    A caller holding one of these cannot sign anything, because there is
    nothing on it to sign with. That is what makes it safe to hand a feed to
    anything that only reads prices.
    """
    async with open_market_data(settings(MARKET_DATA_FEED=feed)) as market_data:
        for name in dir(market_data):
            if name.startswith("_"):
                continue
            for word in ("key", "secret", "sign", "token", "credential", "place", "order_send"):
                assert word not in name.lower(), (feed, name)


async def test_the_caller_never_names_a_concrete_class() -> None:
    """Stated as a test because it is the whole reason this module exists.

    The factory's public surface is the two ``open_*`` entry points, the backup
    plan, and two fixture helpers. If a concrete adapter ever appears in it, the
    contract that keeps every service away from the venue has been reduced to a
    convention.

    The explicit list is the point: this file is allowed to import
    ``DeltaMarketData`` and ``BinanceHistory``, and it is the only one that is,
    so an accidental re-export here would hand every service the thing the
    import-linter spent three contracts fencing off.
    """
    from fortitude_core.venues import factory

    assert factory.__all__ == [
        "DEFAULT_FIXTURES",
        "backup_history_plan",
        "open_backup_history",
        "open_backup_history_for",
        "open_market_data",
        # Review R6a: the daily USD/INR reference rate. Yields the
        # ReferenceRates protocol, never the concrete FrankfurterRates.
        "open_reference_rates",
        "recorded_fixtures_path",
    ]
    # Belt and braces, and the half that survives someone adding to the list
    # above without thinking: no concrete adapter, by name or by type.
    for name in factory.__all__:
        exported = getattr(factory, name)
        assert not isinstance(exported, type), (name, "a class in the factory's surface")
    for banned in ("Delta", "Binance", "Mapping", "Market"):
        assert not [n for n in factory.__all__ if banned in n], banned


# ---------------------------------------------------------------------------
# The recorded pack: the real adapter, the real parsing, no socket
# ---------------------------------------------------------------------------


class TestTheRecordedFeed:
    async def test_it_reads_the_pack_module_1_left(self) -> None:
        assert DEFAULT_FIXTURES.is_dir(), DEFAULT_FIXTURES
        async with open_market_data(settings(MARKET_DATA_FEED="recorded"), clock=clock) as feed:
            specs = {spec.symbol: spec for spec in await feed.product_specs()}

        # products.json carries two perpetuals and one option, and the option
        # must be skipped rather than parsed as a perp.
        assert set(specs) == {"XAUTUSD", "OILUSD"}
        # And the parsing is the real thing: `initial_margin: 2` is a
        # percentage, so the fraction is 0.02 (RECONCILE item 3's factor of 100).
        assert specs["XAUTUSD"].initial_margin_fraction == Decimal("0.02")

    async def test_a_pack_that_does_not_cover_the_catalogue_fails_the_sync(self) -> None:
        """Which is the right answer, and worth having as a test.

        Spec 01's edge state is "symbol renamed in product list -> sync fails;
        old specs kept". A fixture pack with two of the eight is
        indistinguishable from a venue that has delisted six, and ``plan_sync``
        refuses both the same way.
        """
        async with open_market_data(settings(MARKET_DATA_FEED="recorded"), clock=clock) as feed:
            plan = plan_sync(await feed.product_specs())

        assert not plan.ok
        assert "SLVONUSD" in plan.missing
        assert plan.failure is not None

    async def test_every_shape_in_the_sample_pack_round_trips(self) -> None:
        """One assertion per ``_parse_*`` function, over the REAL responses."""
        config = settings(MARKET_DATA_FEED="recorded", MARKET_DATA_FIXTURES=str(SAMPLE))
        raw = json.loads((SAMPLE / "candles_xautusd_1m.json").read_text(encoding="utf-8"))
        times = [row["time"] for row in raw["result"]]
        start = datetime.fromtimestamp(min(times), tz=UTC)
        end = datetime.fromtimestamp(max(times) + 1, tz=UTC)
        async with open_market_data(config, clock=lambda: end) as feed:
            specs = await feed.product_specs()
            price = await feed.latest_price("XAUTUSD")
            book = await feed.order_book("XAUTUSD", levels=20)
            candles = await feed.candles("XAUTUSD", Resolution.MINUTE, start, end)
            funding = await feed.funding("XAUTUSD", start - timedelta(hours=12), end)

        assert {spec.symbol for spec in specs} >= {"XAUTUSD", "BTCUSD"}
        assert isinstance(price.mark, Decimal)
        assert book.best_bid is not None and book.best_ask is not None
        assert book.best_bid < book.best_ask
        assert [c.ts for c in candles.candles] == sorted(c.ts for c in candles.candles)
        assert candles.source == "delta"
        assert not candles.is_backup
        # Gold settles every 4 hours; the funding route is a candle series.
        assert funding and {rate.interval_hours for rate in funding} == {4}

    async def test_a_symbol_with_no_recording_is_served_the_recorded_shape(self) -> None:
        """Honest about what this proves and what it does not.

        The pack holds one ticker and one book. A job that ingests eight
        instruments needs eight answers, so a symbol with no file of its own is
        served the recorded shape - which exercises the whole path and the
        parsing for that symbol, and tells you nothing about its prices. A
        per-symbol recording, when one is captured, is picked up by name with
        no code change.
        """
        async with open_market_data(settings(MARKET_DATA_FEED="recorded"), clock=clock) as feed:
            price = await feed.latest_price("NVDABUSD")
        assert price.symbol == "NVDABUSD"
        assert price.mark is not None

    async def test_a_shape_nobody_recorded_is_a_404_rather_than_an_empty_success(self) -> None:
        """So a job that asks for something the pack has not got fails visibly
        instead of quietly ingesting nothing."""
        from fortitude_core.venues.base import VenueError

        empty = Path(DEFAULT_FIXTURES).parent  # a real directory with no fixtures in it
        with pytest.raises(VenueError):
            async with open_market_data(
                settings(MARKET_DATA_FEED="recorded", MARKET_DATA_FIXTURES=str(empty)),
                clock=clock,
            ) as feed:
                await feed.product_specs()

    async def test_a_missing_pack_says_so_at_the_factory(self) -> None:
        with pytest.raises(FileNotFoundError, match="MARKET_DATA_FIXTURES"):
            async with open_market_data(
                settings(MARKET_DATA_FEED="recorded", MARKET_DATA_FIXTURES="no/such/pack")
            ):
                pass  # pragma: no cover - the factory raises before the body


# ---------------------------------------------------------------------------
# Config: which host, and what prod will accept
# ---------------------------------------------------------------------------


class TestTheConfiguredHost:
    def test_delta_env_picks_the_host(self) -> None:
        """One property rather than a choice per call site: a caller that
        picked for itself could read testnet prices while the rest of the
        process believed it was live."""
        testnet = settings(DELTA_ENV="testnet")
        assert testnet.delta_rest_url == testnet.delta_testnet_rest_url

        live = settings(
            DELTA_ENV="live",
            LIVE_TRADING_ENABLED="true",
            LIVE_TRADING_ALLOWED_USER_IDS="3f2504e0-4f89-11d3-9a0c-0305e82c3301",
        )
        assert live.delta_rest_url == live.delta_live_rest_url

    def test_an_unknown_feed_is_refused_at_start_up(self) -> None:
        with pytest.raises(ConfigError, match="MARKET_DATA_FEED"):
            settings(MARKET_DATA_FEED="whatever")

    @pytest.mark.parametrize("feed", ["fake", "recorded"])
    def test_an_offline_feed_is_refused_in_prod(self, feed: str) -> None:
        """The one rule that is not a preference. A production feed answering
        from memory would invent every price, stop and paper fill."""
        with pytest.raises(ConfigError, match="MARKET_DATA_FEED"):
            Settings(
                {
                    **BASE,
                    "FORTITUDE_ENV": "prod",
                    "MARKET_DATA_FEED": feed,
                    "APP_ORIGIN": "https://app.fortitude.example",
                    "SESSION_COOKIE_DOMAIN": "app.fortitude.example",
                }
            )

    def test_a_plaintext_host_is_refused(self) -> None:
        with pytest.raises(ConfigError, match="https"):
            settings(DELTA_TESTNET_REST_URL="http://api.example.test")

    def test_an_empty_host_is_refused(self) -> None:
        with pytest.raises(ConfigError, match="REST_URL"):
            settings(DELTA_TESTNET_REST_URL="")

    def test_the_rate_budget_reaches_the_adapter(self) -> None:
        """Spec 01's acceptance test 3 is about shedding at 8,000 of 10,000.
        A factory that dropped the configured budget on the floor would leave
        the adapter on its defaults, which happen to be the same numbers - so
        this asserts the wiring with different ones."""
        configured = settings(
            MARKET_DATA_FEED="recorded",
            DELTA_RATE_BUDGET_PER_5MIN_GLOBAL="500",
            DELTA_RATE_SHED_AT_WEIGHT="400",
            DELTA_RATE_WEIGHTS_JSON='{"/v2/tickers": 2}',
        )
        assert configured.delta_rate_weights == {"/v2/tickers": 2}

    async def test_the_adapter_is_built_with_that_budget(self) -> None:
        async with open_market_data(
            settings(
                MARKET_DATA_FEED="recorded",
                DELTA_RATE_BUDGET_PER_5MIN_GLOBAL="500",
                DELTA_RATE_SHED_AT_WEIGHT="400",
            ),
            clock=clock,
        ) as feed:
            budget = feed.budget  # type: ignore[attr-defined]
            assert budget.budget == 500
            assert budget.shed_at == 400

    def test_a_malformed_weight_table_is_refused(self) -> None:
        with pytest.raises(ConfigError, match="DELTA_RATE_WEIGHTS_JSON"):
            settings(DELTA_RATE_WEIGHTS_JSON="not json")
        with pytest.raises(ConfigError, match="DELTA_RATE_WEIGHTS_JSON"):
            settings(DELTA_RATE_WEIGHTS_JSON='{"/v2/tickers": "ten"}')


# ---------------------------------------------------------------------------
# The fake, for the cases a venue cannot be asked to produce
# ---------------------------------------------------------------------------


async def test_the_fake_covers_the_whole_catalogue() -> None:
    """Which is what the ingest's happy path needs, and the recorded pack
    cannot give: two recorded products against eight beta instruments."""
    async with open_market_data(settings(MARKET_DATA_FEED="fake"), clock=clock) as feed:
        plan = plan_sync(await feed.product_specs())
    assert plan.ok
    assert len(plan.specs) == 8
    assert all(spec.has_margin_fields for spec in plan.specs.values())


async def test_the_fake_reports_the_venue_it_is_pretending_to_be() -> None:
    async with open_market_data(settings(MARKET_DATA_FEED="fake")) as feed:
        assert feed.venue is VenueName.DELTA_INDIA


@pytest.mark.network
async def test_the_live_public_feed_answers() -> None:
    """Spec 01's acceptance gate 1, through the factory.

    **Finding.** The factory's ``delta`` feed reads ``Settings.delta_rest_url``,
    which under the default ``DELTA_ENV=testnet`` is the venue's *testnet* host.
    That host lists 17 perpetuals and is missing three of the eight beta
    instruments (oil, Tesla, Apple), so the real production market data lives on
    the host the config calls "live" - a name that also gates real-money trading,
    which this repo never enables. This test therefore points the *testnet* URL
    setting at the public data host rather than setting ``DELTA_ENV=live``.
    """
    config = settings(
        MARKET_DATA_FEED="delta", DELTA_TESTNET_REST_URL="https://api.india.delta.exchange"
    )
    assert config.delta_env == "testnet"
    assert not config.is_live
    async with open_market_data(config) as feed:
        plan = plan_sync(await feed.product_specs())
        price = await feed.latest_price("XAUTUSD")
    assert plan.ok, plan.failure
    assert len(plan.specs) == 8
    assert price.mark is not None
