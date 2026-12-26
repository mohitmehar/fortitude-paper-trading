"""The ingest against a real Postgres. The rows, not the intentions.

``make test-db``. Runs as ``fortitude_system`` - the role the engine actually
runs as - so forced RLS, the column grants and every CHECK are in play. The
in-memory assertions in ``tests/test_marketdata_ingest.py`` cannot tell you
that ``orderbook_snapshots_levels_match_the_arrays`` is satisfied or that a
``numeric(38,18)`` kept its last digit; that is what this suite is for.

**No network.** ``MARKET_DATA_FEED`` is ``fake`` for the cases that need all
eight instruments and a clock you can move, and ``recorded`` for the cases that
should go through the real adapter and its real parsing - the pack Module 1
left in ``packages/core-py/tests/fixtures/venue``. There are no venue
credentials in this environment and the IP is not whitelisted.

**Nothing is left behind.** One transaction per test, rolled back, like
``tests/pg/conftest.py``'s other suites: ``fortitude_system`` has no DELETE on
most of these tables, so a committed row could not be cleaned up afterwards.
And **no test here asserts on a row count across a whole table** - the lesson
of RECONCILE item 1d is that such an assertion is a claim about everything that
has ever touched the database.

**It applies no DDL.** The conftest skips when the schema it needs is missing.
Everything this writes landed in 0007, 0019, 0020 and 0023.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from fortitude_core.config import Settings
from fortitude_core.instruments import UnlistReason
from fortitude_core.testing.fake_venue import FakeVenueMarketData, as_market_data
from fortitude_core.venues.base import FeedState, PriceSnapshot, Resolution
from fortitude_engine.marketdata import MarketDataIngest, MarketDataStore

pytestmark = pytest.mark.db

D = Decimal
NOW = datetime(2026, 11, 7, 12, 0, 0, tzinfo=UTC)

#: A moment before any real market data exists. The database now holds real
#: candles for the same eight symbols (the market-data jobs have run against it),
#: and a series is keyed on its symbol, so a test that wrote bars "at NOW" and then
#: counted the series would count the venue's. Writing in 2019 and reading only
#: 2019 means a test asks about the rows it seeded and nothing else (RECONCILE 1d).
PAST = datetime(2019, 6, 3, 12, 0, 0, tzinfo=UTC)

#: The venue environment the specs are read from. ``instruments.env`` is the
#: one ``env`` column whose CHECK does not allow ``'paper'``.
ENV = "testnet"


def settings(**overrides: str) -> Settings:
    return Settings(
        {
            "FORTITUDE_ENV": "local",
            "SERVICE_NAME": "engine",
            "DATABASE_URL_SYSTEM": "postgresql+psycopg://fortitude_system:x@localhost/fortitude",
            "MARKET_DATA_FEED": "fake",
            "DELTA_ENV": ENV,
            **overrides,
        }
    )


@pytest.fixture
def fake() -> FakeVenueMarketData:
    return FakeVenueMarketData(now=NOW)


@pytest.fixture
def job(fake: FakeVenueMarketData) -> MarketDataIngest:
    return MarketDataIngest(as_market_data(fake), settings(), clock=lambda: NOW)


@pytest.fixture
def past_job() -> MarketDataIngest:
    """The same job, on a clock set before any real candle."""
    return MarketDataIngest(
        as_market_data(FakeVenueMarketData(now=PAST)), settings(), clock=lambda: PAST
    )


def store(conn: AsyncConnection) -> MarketDataStore:
    return MarketDataStore(conn, env=ENV)


async def one(conn: AsyncConnection, sql: str, **params: Any) -> Any:
    return (await conn.execute(text(sql), params)).one()


async def scalar(conn: AsyncConnection, sql: str, **params: Any) -> Any:
    return (await conn.execute(text(sql), params)).scalar()


async def catalogue(conn: AsyncConnection) -> dict[str, Any]:
    """``symbol -> updated_at`` for this venue environment.

    Used instead of a row count wherever a test needs "nothing changed". The
    api's Postgres suite commits instruments of its own under ``env =
    'testnet'`` - which is RECONCILE item 1d exactly - so an assertion that
    counted the table would pass alone and fail on the shuffle.
    """
    rows = await conn.execute(
        text("select symbol, updated_at from instruments where venue = 'delta_india' and env = :e"),
        {"e": ENV},
    )
    return {str(row.symbol): row.updated_at for row in rows}


# ---------------------------------------------------------------------------
# The instrument sync
# ---------------------------------------------------------------------------


class TestInstrumentSync:
    async def test_it_writes_the_catalogue(
        self, conn: AsyncConnection, job: MarketDataIngest
    ) -> None:
        report = await job.sync_instruments(conn)

        assert report.applied, report.reason
        assert len(report.written) == 8
        assert len(report.listed) == 8, report.unlisted

        row = await one(
            conn,
            "select display_name, market_hours_profile, listed, tick_size, "
            "       maintenance_margin_fraction, spread_bps_last, spread_checked_at "
            "  from instruments where venue = 'delta_india' and env = :env and symbol = 'XAUTUSD'",
            env=ENV,
        )
        # The display name and the calendar are product decisions, from
        # BETA_INSTRUMENTS and never from the product payload.
        assert row.display_name == "Gold"
        assert row.market_hours_profile == "gold_24x5"
        assert row.listed is True
        # numeric(38,18) round trip, exact. A float here would be the one
        # thing R10 forbids, and it would not announce itself.
        assert row.tick_size == D("0.01")
        assert row.maintenance_margin_fraction == D("0.01")
        assert row.spread_bps_last is not None
        assert row.spread_checked_at == NOW

    async def test_silver_follows_the_us_session_and_gold_does_not(
        self, conn: AsyncConnection, job: MarketDataIngest
    ) -> None:
        """Spec 01: silver and oil track American funds, so they stop when the
        fund stops. A wrong calendar lets an entry through when the market is
        shut, which is why it is code and not the venue's to say."""
        await job.sync_instruments(conn)
        profiles = dict(
            (row.symbol, row.market_hours_profile)
            for row in await conn.execute(
                text(
                    "select symbol, market_hours_profile from instruments "
                    " where env = :env and symbol in ('XAUTUSD', 'SLVONUSD', 'AAPLBUSD')"
                ),
                {"env": ENV},
            )
        )
        assert profiles == {
            "XAUTUSD": "gold_24x5",
            "SLVONUSD": "us_equity",
            "AAPLBUSD": "us_equity",
        }

    async def test_a_contract_we_replaced_is_unlisted_and_logged(
        self, conn: AsyncConnection, job: MarketDataIngest
    ) -> None:
        """The venue closed the xStock perpetuals. The old row must not stay
        on the markets list beside its replacement."""
        await job.sync_instruments(conn)
        await conn.execute(
            text(
                "update instruments set symbol = 'AAPLXUSD', product_id = 999999 "
                "where env = :e and symbol = 'AAPLBUSD'"
            ),
            {"e": ENV},
        )

        report = await job.sync_instruments(conn)

        assert report.applied and len(report.listed) == 8
        assert report.unlisted["AAPLXUSD"] is UnlistReason.NOT_IN_THE_CATALOGUE
        rows = dict(
            (r.symbol, r.listed)
            for r in await conn.execute(
                text(
                    "select symbol, listed from instruments where env = :e and symbol like 'AAPL%'"
                ),
                {"e": ENV},
            )
        )
        assert rows == {"AAPLXUSD": False, "AAPLBUSD": True}
        logged = await one(
            conn,
            "select l.field, l.old_value, l.new_value from instrument_spec_log l "
            "  join instruments i on i.id = l.instrument_id "
            " where i.env = :env and i.symbol = 'AAPLXUSD'",
            env=ENV,
        )
        assert (logged.field, logged.old_value, logged.new_value) == ("listed", "true", "false")
        # Once: the next sync has nothing left to retire.
        assert "AAPLXUSD" not in (await job.sync_instruments(conn)).unlisted

    async def test_a_first_sync_logs_no_changes(
        self, conn: AsyncConnection, job: MarketDataIngest
    ) -> None:
        """A first sight is not a change. Eighteen rows saying "was null, now
        the venue's value" would bury the one that matters later."""
        report = await job.sync_instruments(conn)
        assert report.changed == {}

        logged = await scalar(
            conn,
            "select count(*) from instrument_spec_log l "
            "  join instruments i on i.id = l.instrument_id "
            " where i.env = :env",
            env=ENV,
        )
        assert logged == 0

    async def test_a_moved_fee_is_logged_against_the_instrument(
        self, conn: AsyncConnection, fake: FakeVenueMarketData, job: MarketDataIngest
    ) -> None:
        """0020's whole reason: a fee that changed under us invalidates every
        rupee figure computed before it, so "what was this worth on Tuesday"
        has to be answerable."""
        await job.sync_instruments(conn)

        raised = [
            spec if spec.symbol != "XAUTUSD" else _with(spec, taker_fee_rate=D("0.0009"))
            for spec in await fake.product_specs()
        ]
        second = MarketDataIngest(
            as_market_data(FakeVenueMarketData(now=NOW, specs=raised)),
            settings(),
            clock=lambda: NOW,
        )
        report = await second.sync_instruments(conn)

        assert report.applied
        assert report.changed == {"XAUTUSD": ("taker_fee_rate",)}

        row = await one(
            conn,
            "select l.field, l.old_value, l.new_value, l.observed_by "
            "  from instrument_spec_log l join instruments i on i.id = l.instrument_id "
            " where i.env = :env and i.symbol = 'XAUTUSD'",
            env=ENV,
        )
        assert row.field == "taker_fee_rate"
        assert D(row.old_value) == D("0.0005")
        assert D(row.new_value) == D("0.0009")
        assert row.observed_by == "product_sync"

    async def test_a_wide_book_unlists_and_the_change_is_logged(
        self, conn: AsyncConnection, fake: FakeVenueMarketData, job: MarketDataIngest
    ) -> None:
        """Spec 01's acceptance test 4: above 30 bps unlists, below relists.
        Open positions are untouched either way - rule 11 blocks entries and
        never an exit."""
        await job.sync_instruments(conn)
        assert await scalar(
            conn,
            "select listed from instruments where env = :env and symbol = 'XAUTUSD'",
            env=ENV,
        )

        fake.set_spread_bps(D(120))
        report = await job.sync_instruments(conn)

        assert report.applied
        assert report.listed == ()
        assert report.unlisted["XAUTUSD"] is UnlistReason.SPREAD_TOO_WIDE
        assert "listed" in report.changed["XAUTUSD"]
        assert not await scalar(
            conn,
            "select listed from instruments where env = :env and symbol = 'XAUTUSD'",
            env=ENV,
        )

        fake.set_spread_bps(D(4))
        relisted = await job.sync_instruments(conn)
        assert relisted.listed and "XAUTUSD" in relisted.listed

    async def test_a_renamed_symbol_refuses_the_batch_and_keeps_the_old_specs(
        self, conn: AsyncConnection, fake: FakeVenueMarketData, job: MarketDataIngest
    ) -> None:
        """Spec 01's edge state, and the one that matters most: partial
        application is how the catalogue ends up in a state nobody designed."""
        await job.sync_instruments(conn)
        before = await scalar(
            conn,
            "select updated_at from instruments where env = :env and symbol = 'OILUSD'",
            env=ENV,
        )

        fake.rename("XAUTUSD", "XAUT2USD")
        report = await job.sync_instruments(conn)

        assert not report.applied
        assert report.plan is not None
        assert report.plan.missing == ("XAUTUSD",)
        # Seeing both the disappearance and the new name is what makes the
        # cause obvious in the log.
        assert "XAUT2USD" in report.plan.unexpected
        assert report.reason is not None and "XAUTUSD" in report.reason

        # Nothing moved - not even the seven it did find.
        assert (
            await scalar(
                conn,
                "select updated_at from instruments where env = :env and symbol = 'OILUSD'",
                env=ENV,
            )
            == before
        )
        assert "XAUT2USD" not in await catalogue(conn)

    async def test_a_misread_margin_refuses_the_batch_before_a_row_moves(
        self, conn: AsyncConnection, fake: FakeVenueMarketData
    ) -> None:
        """RECONCILE item 3's factor of 100, caught with a sentence instead of
        a constraint violation that aborts the transaction."""
        misread = [
            _with(spec, initial_margin_fraction=D(2), maintenance_margin_fraction=D(1))
            for spec in await fake.product_specs()
        ]
        job = MarketDataIngest(
            as_market_data(FakeVenueMarketData(now=NOW, specs=misread)),
            settings(),
            clock=lambda: NOW,
        )
        before = await catalogue(conn)
        report = await job.sync_instruments(conn)

        assert not report.applied
        assert report.refusal is not None and "RECONCILE item 3" in report.refusal
        # Scoped to what the catalogue held before, not to the table being
        # empty: the api's Postgres suite commits instruments of its own, which
        # is RECONCILE item 1d's whole lesson.
        assert await catalogue(conn) == before

    async def test_a_feed_that_is_down_refuses_rather_than_empties(
        self, conn: AsyncConnection, fake: FakeVenueMarketData, job: MarketDataIngest
    ) -> None:
        """An unreadable product list is not an empty one. ``plan_sync`` on
        nothing would report all eight missing, which is true but useless; the
        job says the list could not be read."""
        await job.sync_instruments(conn)
        fake.go_down()

        report = await job.sync_instruments(conn)
        assert not report.applied
        assert report.refusal is not None and "product list could not be read" in report.refusal

    async def test_the_real_adapter_over_the_recorded_pack(self, conn: AsyncConnection) -> None:
        """The one that proves the path, not the prices.

        ``recorded`` is the real ``DeltaMarketData``, its real ``_parse_*``
        functions and its real rate budget, over the responses Module 1 wrote
        to the shapes the venue documents. The pack covers two of the eight, so
        ``BETA_SYMBOLS`` narrows the catalogue to those two - which is also the
        config override spec 01 asks for, exercised.

        What this does not prove is the venue's field names (OPEN-QUESTIONS
        Q23). It proves everything up to the socket.
        """
        from fortitude_core.venues.factory import open_market_data

        config = settings(MARKET_DATA_FEED="recorded", BETA_SYMBOLS="XAUTUSD,OILUSD")
        async with open_market_data(config, clock=lambda: NOW) as feed:
            report = await MarketDataIngest(feed, config, clock=lambda: NOW).sync_instruments(conn)

        assert report.applied, report.reason
        assert set(report.written) == {"XAUTUSD", "OILUSD"}

        row = await one(
            conn,
            "select contract_value, initial_margin_fraction, maintenance_margin_fraction, "
            "       funding_interval_hours, listed "
            "  from instruments where env = :env and symbol = 'XAUTUSD'",
            env=ENV,
        )
        # `initial_margin: 2` in the fixture is a percentage, so 0.02 here.
        # That single division is RECONCILE item 3's whole risk.
        assert row.initial_margin_fraction == D("0.02")
        assert row.maintenance_margin_fraction == D("0.01")
        assert row.contract_value > 0
        assert row.funding_interval_hours == 8
        assert row.listed is True


# ---------------------------------------------------------------------------
# prices_latest, which is what rule 11 reads
# ---------------------------------------------------------------------------


class TestLatestPrices:
    async def test_it_writes_the_mark_and_the_venue_s_timestamp(
        self, conn: AsyncConnection, job: MarketDataIngest
    ) -> None:
        await job.sync_instruments(conn)
        result = await job.ingest_latest_prices(conn)

        assert result.written == 8
        assert result.worst is FeedState.FRESH
        assert result.blocked == ()

        row = await one(
            conn,
            "select p.mark, p.index_price, p.best_bid, p.best_ask, p.ts "
            "  from prices_latest p join instruments i on i.id = p.instrument_id "
            " where i.env = :env and i.symbol = 'XAUTUSD'",
            env=ENV,
        )
        assert row.mark == D("4120.00")
        assert row.best_bid < row.mark < row.best_ask
        # The venue's timestamp, never ours. The age of this row is what
        # blocks an entry, so our own clock would make every stale price fresh.
        assert row.ts == NOW

    async def test_an_older_message_never_moves_a_price_back(
        self, conn: AsyncConnection, job: MarketDataIngest
    ) -> None:
        """Spec 01's acceptance test 5. A REST poll that overtakes a socket
        message, or a retry that lands late, is a no-op."""
        await job.sync_instruments(conn)
        await job.ingest_latest_prices(conn)

        ids = await store(conn).instrument_ids()
        stale = PriceSnapshot(
            "XAUTUSD", NOW - timedelta(seconds=20), mark=D("1"), best_bid=D("1"), best_ask=D("2")
        )
        moved = await store(conn).write_price(ids["XAUTUSD"], stale)

        assert moved is False
        row = await one(
            conn,
            "select mark, ts from prices_latest where instrument_id = :i",
            i=ids["XAUTUSD"],
        )
        assert row.mark == D("4120.00")
        assert row.ts == NOW

    async def test_a_newer_message_does_move_it(
        self, conn: AsyncConnection, job: MarketDataIngest
    ) -> None:
        """Or the rule above would be indistinguishable from a broken upsert."""
        await job.sync_instruments(conn)
        await job.ingest_latest_prices(conn)

        ids = await store(conn).instrument_ids()
        fresher = PriceSnapshot("XAUTUSD", NOW + timedelta(seconds=2), mark=D("4125.50"))
        assert await store(conn).write_price(ids["XAUTUSD"], fresher) is True
        assert await scalar(
            conn, "select mark from prices_latest where instrument_id = :i", i=ids["XAUTUSD"]
        ) == D("4125.50")

    async def test_a_stale_price_is_written_and_reported_not_dropped(
        self, conn: AsyncConnection, fake: FakeVenueMarketData, job: MarketDataIngest
    ) -> None:
        """Rule 11 only works if the row is honest about its age.

        An old price written honestly is what makes ``blocked`` work; an old
        price silently skipped leaves the previous one looking current, which
        is the failure that cannot be allowed to be quiet.
        """
        await job.sync_instruments(conn)
        fake.advance(seconds=44)  # the clock moves and no price refreshes

        later = MarketDataIngest(as_market_data(fake), settings(), clock=lambda: fake.now)
        result = await later.ingest_latest_prices(conn)

        assert result.worst is FeedState.BLOCKED
        assert set(result.blocked) == {s.symbol for s in result.symbols}
        gold = next(s for s in result.symbols if s.symbol == "XAUTUSD")
        assert gold.state is FeedState.BLOCKED
        assert gold.age_seconds == D(44)
        assert not gold.allows_new_entries
        # Written, with its real timestamp.
        assert (
            await scalar(
                conn,
                "select p.ts from prices_latest p join instruments i on i.id = p.instrument_id "
                " where i.env = :env and i.symbol = 'XAUTUSD'",
                env=ENV,
            )
            == NOW
        )

    async def test_a_symbol_nobody_has_synced_is_down_rather_than_invented(
        self, conn: AsyncConnection, job: MarketDataIngest
    ) -> None:
        """A price for an instrument nobody has looked at is not a price
        anybody should act on, so the job records ``down`` and writes no row
        instead of inserting an instrument of its own."""
        result = await job.ingest_latest_prices(conn)

        assert result.written == 0
        assert result.worst is FeedState.DOWN
        assert {s.error for s in result.symbols} == {"not_synced"}

    async def test_a_feed_that_is_down_is_down_per_symbol(
        self, conn: AsyncConnection, fake: FakeVenueMarketData, job: MarketDataIngest
    ) -> None:
        await job.sync_instruments(conn)
        fake.go_down()

        result = await job.ingest_latest_prices(conn)
        assert result.worst is FeedState.DOWN
        assert {s.error for s in result.symbols} == {"FakeVenueDown"}
        assert len(result.blocked) == 8


# ---------------------------------------------------------------------------
# The ingest's own staleness
# ---------------------------------------------------------------------------


class TestHeartbeats:
    async def test_every_symbol_gets_a_feed_row(
        self, conn: AsyncConnection, job: MarketDataIngest
    ) -> None:
        """Spec 06 names ``feed:<symbol>``, and this is what fills it.

        It matters more than it looks: without it an ingest that has stopped
        running and a venue that has stopped quoting are the same thing - an
        old ``prices_latest.ts`` - and the health panel can say "price 40
        minutes old" with nothing to say why.
        """
        await job.sync_instruments(conn)
        await job.ingest_latest_prices(conn)

        row = await one(
            conn,
            "select beat_at, detail from service_heartbeats where service = 'feed:XAUTUSD'",
        )
        assert row.beat_at == NOW
        assert row.detail["state"] == "fresh"
        assert row.detail["wrote"] is True
        assert row.detail["error"] is None

    async def test_the_run_itself_beats_with_what_is_blocked(
        self, conn: AsyncConnection, fake: FakeVenueMarketData, job: MarketDataIngest
    ) -> None:
        await job.sync_instruments(conn)
        fake.advance(seconds=44)
        later = MarketDataIngest(as_market_data(fake), settings(), clock=lambda: fake.now)
        await later.ingest_latest_prices(conn)

        detail = await scalar(
            conn, "select detail from service_heartbeats where service = 'marketdata:prices'"
        )
        assert detail["worst_state"] == "blocked"
        assert "XAUTUSD" in detail["blocked"]

    async def test_a_recovery_is_told_from_a_feed_that_was_always_fine(
        self, conn: AsyncConnection, fake: FakeVenueMarketData, job: MarketDataIngest
    ) -> None:
        """Spec 01 names ``feed.recovered``, and a recovery only exists as a
        comparison with the run before. A stateless job body cannot make it -
        the heartbeat row is the only thing that remembers, which is the other
        reason it is worth writing.
        """
        await job.sync_instruments(conn)
        fake.advance(seconds=44)
        blocked_at = fake.now
        blocked = MarketDataIngest(as_market_data(fake), settings(), clock=lambda: blocked_at)
        await blocked.ingest_latest_prices(conn)

        assert await store(conn).feed_states() == dict.fromkeys(job.symbols, "blocked")

        fake.recover()
        recovered_at = fake.now
        back = MarketDataIngest(as_market_data(fake), settings(), clock=lambda: recovered_at)
        result = await back.ingest_latest_prices(conn)

        assert result.worst is FeedState.FRESH
        assert await store(conn).feed_states() == dict.fromkeys(job.symbols, "fresh")

    async def test_a_refused_sync_still_beats(
        self, conn: AsyncConnection, fake: FakeVenueMarketData, job: MarketDataIngest
    ) -> None:
        """A job that failed silently is the case the heartbeat exists for. A
        refusal that wrote no rows *and* no heartbeat is indistinguishable from
        a job nobody scheduled."""
        fake.rename("XAUTUSD", "XAUT2USD")
        await job.sync_instruments(conn)

        row = await one(
            conn,
            "select beat_at, detail from service_heartbeats "
            " where service = 'marketdata:instruments'",
        )
        assert row.beat_at == NOW
        assert row.detail["applied"] is False
        assert "XAUTUSD" in row.detail["missing"]

    async def test_every_job_beats_under_its_own_name(
        self, conn: AsyncConnection, job: MarketDataIngest
    ) -> None:
        await job.sync_instruments(conn)
        await job.ingest_latest_prices(conn)
        await job.snapshot_order_books(conn)
        await job.ingest_candles(conn, resolutions=[Resolution.HOUR], bars=3)
        await job.ingest_funding(conn, hours=24)
        await job.ingest_fx_rate(conn)
        await job.sweep_orderbook_snapshots(conn)

        result = await conn.execute(
            text("select service from service_heartbeats where service like 'marketdata:%'")
        )
        services = set(result.scalars())
        assert services == {
            "marketdata:instruments",
            "marketdata:prices",
            "marketdata:orderbooks",
            "marketdata:candles",
            "marketdata:funding",
            "marketdata:fx",
            "marketdata:orderbook_sweep",
        }


# ---------------------------------------------------------------------------
# Order books (D7)
# ---------------------------------------------------------------------------


class TestOrderBookSnapshots:
    async def test_it_records_the_book_shape_and_the_counts_agree(
        self, conn: AsyncConnection, job: MarketDataIngest
    ) -> None:
        """0019 refuses a count that disagrees with its array, and it is right
        to: a replay that treated a 6-level book as a 20-level one would model
        fills that could not have happened."""
        await job.sync_instruments(conn)
        result = await job.snapshot_order_books(conn)

        assert result.written == 8
        assert result.failed == {}

        row = await one(
            conn,
            "select s.bids, s.asks, s.bid_levels, s.ask_levels, s.ts, s.venue_sequence "
            "  from orderbook_snapshots s join instruments i on i.id = s.instrument_id "
            " where i.env = :env and i.symbol = 'XAUTUSD'",
            env=ENV,
        )
        assert row.bid_levels == 20
        assert len(row.bids) == row.bid_levels
        assert len(row.asks) == row.ask_levels
        # Prices and sizes are strings because they are Decimal: a JSON number
        # is a float, and a float in the book is a float in the fill price.
        assert all(isinstance(part, str) for level in row.bids for part in level)
        assert D(row.bids[0][0]) < D(row.asks[0][0])
        assert row.ts == NOW

    async def test_the_depth_comes_from_config(
        self, conn: AsyncConnection, fake: FakeVenueMarketData
    ) -> None:
        config = settings(ORDERBOOK_SNAPSHOT_LEVELS="5")
        job = MarketDataIngest(as_market_data(fake), config, clock=lambda: NOW)
        await job.sync_instruments(conn)
        await job.snapshot_order_books(conn)

        assert (
            await scalar(
                conn,
                "select s.bid_levels from orderbook_snapshots s "
                "  join instruments i on i.id = s.instrument_id "
                " where i.env = :env and i.symbol = 'XAUTUSD'",
                env=ENV,
            )
            == 5
        )

    async def test_the_retention_sweep_drops_only_what_is_past_the_window(
        self, conn: AsyncConnection, job: MarketDataIngest
    ) -> None:
        """D7's other half (Assumption: 30 days, Q10). Scoped to the rows this
        test seeded, so it says the same thing whatever else is in the table."""
        await job.sync_instruments(conn)
        ids = await store(conn).instrument_ids()
        gold = ids["XAUTUSD"]

        from fortitude_core.venues.base import OrderBook, OrderBookLevel

        old_ts = NOW - timedelta(days=40)
        await store(conn).write_book(
            gold,
            OrderBook(
                symbol="XAUTUSD",
                ts=old_ts,
                bids=(OrderBookLevel(price=D("4000"), size=D(1)),),
                asks=(OrderBookLevel(price=D("4001"), size=D(1)),),
            ),
        )
        await job.snapshot_order_books(conn)

        assert (
            await scalar(
                conn,
                "select count(*) from orderbook_snapshots where instrument_id = :i",
                i=gold,
            )
            == 2
        )

        result = await job.sweep_orderbook_snapshots(conn)
        assert result.deleted >= 1
        assert result.before == NOW - timedelta(days=30)

        rows = await conn.execute(
            text("select ts from orderbook_snapshots where instrument_id = :i"), {"i": gold}
        )
        remaining = list(rows.scalars())
        assert remaining == [NOW]


# ---------------------------------------------------------------------------
# Candles and funding
# ---------------------------------------------------------------------------


class TestCandles:
    async def test_it_writes_one_series_per_instrument_and_bars_under_it(
        self, conn: AsyncConnection, past_job: MarketDataIngest
    ) -> None:
        await past_job.sync_instruments(conn)
        result = await past_job.ingest_candles(conn, resolutions=[Resolution.HOUR], bars=5)

        assert result.written == 8 * 5
        assert result.refused == 0
        assert result.failed == {}

        series = await one(
            conn,
            "select s.id, s.source, s.licence_tag from series s "
            "  join instruments i on i.id = s.instrument_id "
            " where i.env = :env and i.symbol = 'XAUTUSD'",
            env=ENV,
        )
        assert series.source == "delta"
        # The venue's own data is what the chart shows. Nothing here can write
        # an `internal` series, and a backup row claiming to be showable would
        # be a licence breach rather than a bug (R16).
        assert series.licence_tag == "displayable"

        # Only the bars this test wrote: the series also holds the real ones.
        bars = await one(
            conn,
            "select count(*) as n, min(ts) as first, max(ts) as last from candles "
            " where series_id = :s and resolution = '1h' and ts <= :past",
            s=series.id,
            past=PAST,
        )
        assert bars.n == 5
        assert bars.last < PAST

    async def test_a_re_run_loads_nothing_twice(
        self, conn: AsyncConnection, job: MarketDataIngest
    ) -> None:
        """Spec 01's acceptance test 2."""
        await job.sync_instruments(conn)
        await job.ingest_candles(conn, resolutions=[Resolution.DAY], bars=4)
        before = await scalar(conn, "select count(*) from candles")

        await job.ingest_candles(conn, resolutions=[Resolution.DAY], bars=4)
        assert await scalar(conn, "select count(*) from candles") == before

    async def test_all_four_stored_resolutions(
        self, conn: AsyncConnection, job: MarketDataIngest
    ) -> None:
        """1m, 15m, 1h and 1d are stored; anything else is built on read."""
        await job.sync_instruments(conn)
        await job.ingest_candles(conn, symbols=["XAUTUSD"], bars=3)

        rows = await conn.execute(
            text(
                "select distinct c.resolution from candles c "
                "  join series s on s.id = c.series_id "
                "  join instruments i on i.id = s.instrument_id "
                " where i.env = :env and i.symbol = 'XAUTUSD'"
            ),
            {"env": ENV},
        )
        resolutions = set(rows.scalars())
        assert resolutions == {"1m", "15m", "1h", "1d"}

    async def test_a_bar_whose_high_is_below_its_low_is_refused_not_written(
        self, conn: AsyncConnection, past_job: MarketDataIngest
    ) -> None:
        """``candles_high_is_highest`` would reject the whole batch for it,
        correctly - and one bad bar is not a reason to lose the other 499."""
        from fortitude_core.venues.base import Candle

        await past_job.sync_instruments(conn)
        ids = await store(conn).instrument_ids()
        series_id = await store(conn).ensure_series(ids["XAUTUSD"], "XAUTUSD")

        outcome = await store(conn).write_candles(
            series_id,
            Resolution.HOUR,
            [
                Candle(ts=PAST, open=D(1), high=D(2), low=D(1), close=D(2)),
                Candle(ts=PAST + timedelta(hours=1), open=D(1), high=D(1), low=D(9), close=D(1)),
            ],
        )
        assert outcome.written == 1
        assert len(outcome.refused) == 1
        assert (
            await scalar(
                conn,
                "select count(*) from candles "
                " where series_id = :s and resolution = '1h' and ts <= :past",
                s=series_id,
                past=PAST + timedelta(hours=1),
            )
            == 1
        )


class TestFunding:
    async def test_it_writes_settled_and_predicted(
        self, conn: AsyncConnection, job: MarketDataIngest
    ) -> None:
        await job.sync_instruments(conn)
        result = await job.ingest_funding(conn, symbols=["XAUTUSD"], hours=24)

        assert result.written == 3  # 24 h at an 8-hour interval
        rows = await one(
            conn,
            "select count(*) as n, min(rate) as low from funding_rates f "
            "  join instruments i on i.id = f.instrument_id "
            " where i.env = :env and i.symbol = 'XAUTUSD'",
            env=ENV,
        )
        assert rows.n == 3
        assert rows.low == D("0.0001")

    async def test_a_prediction_never_overwrites_a_settlement(
        self, conn: AsyncConnection, job: MarketDataIngest
    ) -> None:
        """0007 keys the table on ``(instrument_id, ts)``, so the predicted
        rate for a window and the rate it actually settled at collide. "What
        did it cost me" has to win, or a backtest marks its own homework.
        """
        from fortitude_core.venues.base import FundingRate

        await job.sync_instruments(conn)
        ids = await store(conn).instrument_ids()
        gold = ids["XAUTUSD"]

        settled = FundingRate(ts=NOW, rate=D("0.00012"), interval_hours=8, predicted=False)
        predicted = FundingRate(ts=NOW, rate=D("0.00099"), interval_hours=8, predicted=True)

        assert await store(conn).write_funding(gold, [settled]) == 1
        assert await store(conn).write_funding(gold, [predicted]) == 0

        row = await one(
            conn,
            "select rate, predicted from funding_rates where instrument_id = :i and ts = :ts",
            i=gold,
            ts=NOW,
        )
        assert row.rate == D("0.00012")
        assert row.predicted is False

    async def test_a_settlement_does_replace_a_prediction(
        self, conn: AsyncConnection, job: MarketDataIngest
    ) -> None:
        """The other direction, which has to work or the rule above is just a
        table that never updates."""
        from fortitude_core.venues.base import FundingRate

        await job.sync_instruments(conn)
        gold = (await store(conn).instrument_ids())["XAUTUSD"]

        await store(conn).write_funding(
            gold, [FundingRate(ts=NOW, rate=D("0.00099"), interval_hours=8, predicted=True)]
        )
        await store(conn).write_funding(
            gold, [FundingRate(ts=NOW, rate=D("0.00012"), interval_hours=8, predicted=False)]
        )

        row = await one(
            conn,
            "select rate, predicted from funding_rates where instrument_id = :i and ts = :ts",
            i=gold,
            ts=NOW,
        )
        assert row.rate == D("0.00012")
        assert row.predicted is False


# ---------------------------------------------------------------------------
# The rupee rate
# ---------------------------------------------------------------------------


class TestTheRupeeRate:
    async def test_it_writes_one_when_the_venue_quotes_the_pair(
        self, conn: AsyncConnection, fake: FakeVenueMarketData
    ) -> None:
        """Read as an ordinary ticker through ``VenueMarketData``, so no second
        route to the venue is opened for it.

        The fake does not list a USDINR product by default, so the symbol is
        pointed at one it does list. What is being tested is the write and the
        recorded source, not the price.
        """
        config = settings(FX_USDINR_VENUE_SYMBOL="XAUTUSD", USD_INR_SOURCE="venue_public")
        job = MarketDataIngest(as_market_data(fake), config, clock=lambda: NOW)

        result = await job.ingest_fx_rate(conn)

        assert result.ok
        assert result.rate == D("4120.00")
        row = await one(
            conn,
            "select rate, source, source_ref, ts from fx_rates  where pair = 'USDINR' and ts = :ts",
            ts=NOW,
        )
        assert row.rate == D("4120.00")
        # Recorded per row because which source a rupee figure came from
        # cannot be reconstructed from config after the fact.
        assert row.source == "venue_public"
        assert row.source_ref == "XAUTUSD"

    async def test_an_absent_pair_writes_nothing_and_says_why(
        self, conn: AsyncConnection, job: MarketDataIngest
    ) -> None:
        """The honest outcome in this environment, and the fail-closed one.

        It is not known whether the venue lists the pair at all - there are no
        credentials here and the IP is not whitelisted. Nothing is invented: a
        rate older than ``FX_RATE_MAX_AGE_HOURS`` blocks sizing, which is rule
        11 doing its job rather than every rupee figure on the card being
        multiplied by a guess.
        """
        result = await job.ingest_fx_rate(conn)

        assert not result.ok
        assert result.reason is not None
        assert "FX_RATE_MAX_AGE_HOURS" in result.reason
        assert await scalar(conn, "select count(*) from fx_rates where ts = :ts", ts=NOW) == 0

        detail = await scalar(
            conn, "select detail from service_heartbeats where service = 'marketdata:fx'"
        )
        assert detail["ok"] is False


def _reference(answer: Any = None, *, status: int = 200) -> Any:
    """Open a reference-rate source over a canned answer: real parser, no socket."""
    import httpx

    from fortitude_core.venues.factory import open_reference_rates

    body = (
        answer
        if answer is not None
        else {"base": "USD", "date": "2026-11-06", "rates": {"INR": 84.37}}
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["base"] == "USD"
        return httpx.Response(status, json=body)

    config = settings(USD_INR_SOURCE="reference_daily")
    return config, lambda: open_reference_rates(config, transport=httpx.MockTransport(handler))


class TestTheReferenceRate:
    """Review R6a: a real daily rate, with the constant only as the fallback."""

    async def test_it_writes_the_days_reference_rate(
        self, conn: AsyncConnection, fake: FakeVenueMarketData
    ) -> None:
        config, opener = _reference()
        job = MarketDataIngest(
            as_market_data(fake), config, clock=lambda: NOW, reference_rates=opener
        )
        result = await job.ingest_fx_rate(conn)
        assert result.ok and result.rate == D("84.37") and result.source == "reference_daily"
        row = await one(
            conn, "select rate, source, source_ref from fx_rates where ts = :ts", ts=NOW
        )
        assert row.rate == D("84.37") and row.source == "reference_daily"
        assert "2026-11-06" in row.source_ref

    async def test_an_outage_keeps_a_recent_reference_rate_and_writes_nothing(
        self, conn: AsyncConnection, fake: FakeVenueMarketData
    ) -> None:
        config, good = _reference()
        await MarketDataIngest(
            as_market_data(fake), config, clock=lambda: NOW, reference_rates=good
        ).ingest_fx_rate(conn)
        _, down = _reference(status=503)
        later = NOW + timedelta(hours=5)
        result = await MarketDataIngest(
            as_market_data(fake), config, clock=lambda: later, reference_rates=down
        ).ingest_fx_rate(conn)
        assert result.rate is None and result.reason is not None
        assert await scalar(conn, "select count(*) from fx_rates where ts = :ts", ts=later) == 0

    async def test_with_no_reference_rate_in_force_the_constant_is_the_fallback(
        self, conn: AsyncConnection, fake: FakeVenueMarketData
    ) -> None:
        _, down = _reference(status=503)
        config = settings(USD_INR_SOURCE="reference_daily", USD_INR_FIXED_RATE="90")
        result = await MarketDataIngest(
            as_market_data(fake), config, clock=lambda: NOW, reference_rates=down
        ).ingest_fx_rate(conn)
        assert result.rate == D("90") and result.source == "fixed_config"
        row = await one(conn, "select rate, source from fx_rates where ts = :ts", ts=NOW)
        assert row.rate == D("90") and row.source == "fixed_config"

    async def test_an_absurd_rate_is_not_written(
        self, conn: AsyncConnection, fake: FakeVenueMarketData
    ) -> None:
        config, wrong = _reference({"base": "USD", "date": "2026-11-06", "rates": {"INR": 8437}})
        result = await MarketDataIngest(
            as_market_data(fake), config, clock=lambda: NOW, reference_rates=wrong
        ).ingest_fx_rate(conn)
        assert result.source == "fixed_config"  # the band refused it; the constant stands in
        assert (
            await scalar(conn, "select count(*) from fx_rates where source = 'reference_daily'")
            == 0
        )


def _with(spec: Any, **changes: Any) -> Any:
    from dataclasses import replace

    return replace(spec, **changes)
