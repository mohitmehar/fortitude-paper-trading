"""The ingest's decisions, without a database. No network either.

What is worth testing here is everything that happens *before* the SQL, because
that is where this job can be wrong in a way that looks fine:

* a product whose margin figure the adapter has misread by a factor of 100 is
  written as a tradeable instrument, and every liquidation price moves with it;
* a batch that should have been refused is half applied, leaving seven
  instruments fresh and one stale with no record of which;
* a feed that is down reads as a feed that is quiet, so nothing blocks an
  entry and nothing says why;
* the ingest stops running and the only evidence is a price that is slightly
  old, which looks exactly like a quiet market.

The rows themselves are in ``tests/pg/test_marketdata_pg.py``, against a real
Postgres, because an in-memory store cannot tell you that a statement is
refused.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from fortitude_core.config import Settings
from fortitude_core.instruments import BY_SYMBOL
from fortitude_core.logging import find_secret
from fortitude_core.money import MONEY_CONTEXT
from fortitude_core.testing.fake_venue import FakeVenueMarketData, as_market_data, default_specs
from fortitude_core.venues.base import FeedState, PriceSnapshot, Resolution
from fortitude_engine.marketdata import JOBS, MarketDataIngest, SymbolFeed, run_job
from fortitude_engine.marketdata.ingest import (
    BARS,
    STORED_RESOLUTIONS,
    PriceIngest,
    spec_refusals,
)
from fortitude_engine.marketdata.jobs import (
    RECENT_CANDLE_BARS,
    RECENT_RESOLUTIONS,
)

D = Decimal
NOW = datetime(2026, 11, 7, 12, 0, 0, tzinfo=UTC)

BASE = {
    "FORTITUDE_ENV": "local",
    "SERVICE_NAME": "engine",
    "DATABASE_URL_SYSTEM": "postgresql+psycopg://fortitude_system:x@localhost/fortitude",
    "MARKET_DATA_FEED": "fake",
}


def settings(**overrides: str) -> Settings:
    return Settings({**BASE, **overrides})


def ingest(**overrides: str) -> MarketDataIngest:
    return MarketDataIngest(
        as_market_data(FakeVenueMarketData(now=NOW)), settings(**overrides), clock=lambda: NOW
    )


def gold() -> object:
    return next(spec for spec in default_specs() if spec.symbol == "XAUTUSD")


# ---------------------------------------------------------------------------
# The specs the sync will not write
# ---------------------------------------------------------------------------


class TestSpecRefusals:
    def test_the_fake_venue_s_eight_are_all_writable(self) -> None:
        """The happy path, first, so the refusals below mean something."""
        for spec in default_specs():
            assert spec_refusals(spec) == (), spec.symbol

    @pytest.mark.parametrize(
        ("field", "value", "expected"),
        [
            ("contract_value", D(0), "contract_value"),
            ("tick_size", D(0), "tick_size"),
            ("min_size_contracts", 0, "min_size_contracts"),
            ("max_leverage_venue", D("0.5"), "max_leverage_venue"),
            ("funding_interval_hours", 0, "funding_interval_hours"),
            ("liquidation_fee_rate", D("-0.001"), "liquidation_fee_rate"),
            ("max_leverage_notional", D(0), "max_leverage_notional"),
            ("impact_size_contracts", 0, "impact_size_contracts"),
        ],
    )
    def test_each_mirrors_a_constraint_on_instruments(
        self, field: str, value: object, expected: str
    ) -> None:
        """Checked in Python because a constraint violation aborts the whole
        transaction: one malformed product would lose the other seven, and
        report itself as a Postgres error naming a constraint."""
        refusals = spec_refusals(replace(gold(), **{field: value}))  # type: ignore[type-var]
        assert refusals
        assert any(expected in reason for reason in refusals)

    def test_a_margin_fraction_a_hundred_times_too_large(self) -> None:
        """The failure RECONCILE item 3 names, and the one that would hurt most.

        ``_fraction`` in the adapter divides the venue's margin figure by 100
        on the assumption that it is a percentage. If that is wrong, every
        margin is 100x out - and every liquidation price, every check-3
        verdict and every forced close moves with it, in the same direction,
        invisibly. 0019's ``CHECK (<= 1)`` is the backstop; this names the
        assumption instead.
        """
        misread = replace(
            gold(),  # type: ignore[type-var]
            initial_margin_fraction=D(2),
            maintenance_margin_fraction=D(1),
        )
        refusals = spec_refusals(misread)
        assert any("RECONCILE item 3" in reason for reason in refusals)

    def test_a_plausible_but_implausible_margin_is_also_refused(self) -> None:
        """0.6 is arithmetically fine and is not a margin tier anybody
        publishes. It is what 0.006 misread looks like."""
        assert spec_refusals(
            replace(  # type: ignore[type-var]
                gold(),
                initial_margin_fraction=D("0.6"),
                maintenance_margin_fraction=D("0.6"),
            )
        )

    def test_maintenance_above_initial(self) -> None:
        refusals = spec_refusals(
            replace(  # type: ignore[type-var]
                gold(),
                initial_margin_fraction=D("0.01"),
                maintenance_margin_fraction=D("0.02"),
            )
        )
        assert any("liquidatable the instant it opens" in reason for reason in refusals)

    def test_missing_margin_fields_are_not_a_refusal(self) -> None:
        """``None`` means "the venue did not tell us", which is different from
        a wrong number. The instrument is written and stays unlisted - 0019's
        ``instruments_listed_needs_margin_fields`` and ``listing_decision``
        both say so - rather than the whole batch being lost."""
        unknown = replace(
            gold(),  # type: ignore[type-var]
            initial_margin_fraction=None,
            maintenance_margin_fraction=None,
        )
        assert spec_refusals(unknown) == ()

    def test_a_symbol_outside_the_catalogue_is_refused(self) -> None:
        """It has no display name and no market-hours profile, and inventing
        either is worse than not listing it: a wrong calendar lets an entry
        through when the market is shut."""
        refusals = spec_refusals(replace(gold(), symbol="DOGEUSD"))  # type: ignore[type-var]
        assert any("BETA_INSTRUMENTS" in reason for reason in refusals)


# ---------------------------------------------------------------------------
# Feed state, which is rule 11
# ---------------------------------------------------------------------------


class TestFeedStateIsVisible:
    def test_the_thresholds_come_from_config_not_from_literals(self) -> None:
        job = ingest(STALE_PRICE_MARK_SECONDS="5", STALE_PRICE_BLOCK_SECONDS="9")
        fresh = PriceSnapshot("XAUTUSD", NOW - timedelta(seconds=1), mark=D("4120"))
        stale = PriceSnapshot("XAUTUSD", NOW - timedelta(seconds=6), mark=D("4120"))
        blocked = PriceSnapshot("XAUTUSD", NOW - timedelta(seconds=10), mark=D("4120"))

        assert job._state(fresh, NOW) is FeedState.FRESH
        assert job._state(stale, NOW) is FeedState.STALE
        assert job._state(blocked, NOW) is FeedState.BLOCKED

    def test_a_punctual_ticker_with_no_mark_is_down(self) -> None:
        """The case a plain age comparison reads as perfect."""
        job = ingest()
        assert job._state(PriceSnapshot("XAUTUSD", NOW, mark=None), NOW) is FeedState.DOWN

    def test_the_run_reports_the_worst_state_it_saw(self) -> None:
        """So the health panel can show one word without averaging eight."""
        result = PriceIngest(
            at=NOW,
            symbols=(
                SymbolFeed("XAUTUSD", FeedState.FRESH, age_seconds=D(1), wrote=True),
                SymbolFeed("OILUSD", FeedState.STALE, age_seconds=D(12), wrote=True),
                SymbolFeed("SPYBUSD", FeedState.BLOCKED, age_seconds=D(44), wrote=True),
            ),
        )
        assert result.worst is FeedState.BLOCKED
        assert result.blocked == ("SPYBUSD",)
        assert result.written == 3

    def test_a_run_that_saw_nothing_is_down_rather_than_fresh(self) -> None:
        """Fail closed. An empty run is the one a naive ``max`` reads as
        perfect, and a feed nobody polled is not a feed anyone should trade
        on."""
        assert PriceIngest(at=NOW).worst is FeedState.DOWN

    def test_stale_still_trades_and_blocked_does_not(self) -> None:
        """Rule 11 in one place. Refusing a 12-second-old gold price would
        block most of the night."""
        assert SymbolFeed("XAUTUSD", FeedState.STALE).allows_new_entries
        assert not SymbolFeed("XAUTUSD", FeedState.BLOCKED).allows_new_entries
        assert not SymbolFeed("XAUTUSD", FeedState.DOWN).allows_new_entries


class TestTheHeartbeatDetail:
    """The ingest's own staleness, which is the thing that was invisible."""

    def test_it_carries_the_state_and_the_age(self) -> None:
        detail = SymbolFeed(
            "XAUTUSD", FeedState.STALE, age_seconds=D("12.5"), wrote=True
        ).as_detail()
        assert detail["state"] == "stale"
        assert detail["age_seconds"] == "12.500"
        assert detail["wrote"] is True

    def test_an_error_is_a_type_name_and_never_a_message(self) -> None:
        """Rule 12. A venue error string can carry the URL it failed on, and a
        URL can carry a query string."""
        detail = SymbolFeed("XAUTUSD", FeedState.DOWN, error="VenueUnavailable").as_detail()
        assert detail["error"] == "VenueUnavailable"
        assert find_secret(detail) is None

    def test_an_exact_age_cannot_look_like_a_secret(self) -> None:
        """RECONCILE item 1c, in a payload that does not go through
        ``write_audit``. ``age_seconds`` is an exact ``Decimal`` subtraction,
        so it can carry enough digits to read as an opaque run - and nobody
        reads a heartbeat to the femtosecond."""
        exact = MONEY_CONTEXT.divide(D(100), D(3))
        assert find_secret({"age": str(exact)}) is not None, str(exact)
        detail = SymbolFeed("XAUTUSD", FeedState.STALE, age_seconds=exact).as_detail()
        assert find_secret(detail) is None


# ---------------------------------------------------------------------------
# The jobs, as a scheduler sees them
# ---------------------------------------------------------------------------


class TestFeedRecovered:
    """Spec 01's fourth feed event, and the one that is only a comparison.

    Captured rather than inspected for absence of an exception: a test that
    only asserted ``_log_recovery`` did not raise would pass with an empty
    body, which is the shape of test this branch exists to replace.
    """

    def events(self, feed: SymbolFeed, *, was: str | None) -> list[str]:
        from structlog.testing import capture_logs

        from fortitude_engine.marketdata.ingest import _log_recovery

        with capture_logs() as captured:
            _log_recovery(feed, was=was)
        return [str(line.get("event")) for line in captured]

    def test_it_is_logged_when_a_blocked_feed_takes_entries_again(self) -> None:
        fresh = SymbolFeed("XAUTUSD", FeedState.FRESH, age_seconds=D(1), wrote=True)
        assert self.events(fresh, was="blocked") == ["feed.recovered"]

    def test_a_stale_feed_counts_as_recovered_because_it_trades(self) -> None:
        """Rule 11 is the test: ``stale`` allows new entries, so coming back to
        stale from blocked is the moment trading resumed."""
        stale = SymbolFeed("XAUTUSD", FeedState.STALE, age_seconds=D(12), wrote=True)
        assert self.events(stale, was="down") == ["feed.recovered"]

    @pytest.mark.parametrize("was", [None, "fresh", "stale"])
    def test_nothing_is_logged_for_a_feed_that_was_already_trading(self, was: str | None) -> None:
        """A first sight is not a recovery, and neither is a feed that was fine."""
        fresh = SymbolFeed("XAUTUSD", FeedState.FRESH, age_seconds=D(1), wrote=True)
        assert self.events(fresh, was=was) == []

    @pytest.mark.parametrize("state", [FeedState.BLOCKED, FeedState.DOWN])
    def test_a_feed_that_is_still_refusing_entries_has_not_recovered(
        self, state: FeedState
    ) -> None:
        still = SymbolFeed("XAUTUSD", state, age_seconds=D(44))
        assert self.events(still, was="down") == []


class TestTheJobTable:
    def test_every_job_has_an_interval_from_config(self) -> None:
        """RECONCILE item 6b: job bodies that no scheduler calls. Each entry
        carries its own interval so the schedule and the body cannot drift."""
        config = settings()
        for kind, spec in JOBS.items():
            assert spec.kind == kind
            interval = spec.interval_seconds(config)
            assert interval > 0, kind
            assert spec.why.strip(), kind

    def test_the_price_poll_is_well_inside_the_stale_threshold(self) -> None:
        """Or every quiet moment reads as stale. 2 s against 10 s."""
        config = settings()
        poll = JOBS["marketdata.prices"].interval_seconds(config)
        assert poll * 2 < config.stale_price_mark_seconds

    def test_the_book_snapshot_interval_is_d7_s(self) -> None:
        assert JOBS["marketdata.orderbooks"].interval_seconds(settings()) == 30

    def test_the_product_sync_is_hourly(self) -> None:
        assert JOBS["marketdata.instrument_sync"].interval_seconds(settings()) == 3600

    def test_the_jobs_cover_every_table_the_brief_names(self) -> None:
        assert set(JOBS) == {
            "marketdata.instrument_sync",
            "marketdata.prices",
            "marketdata.orderbooks",
            "marketdata.candles",
            "marketdata.candles_recent",
            "marketdata.funding",
            "marketdata.fx",
            "marketdata.orderbook_sweep",
        }

    def test_the_live_end_of_the_chart_is_refreshed_every_minute_by_the_engine(self) -> None:
        # Platform review, 26 Nov 2026: the hourly backfill left the newest 1m bar
        # up to an hour old. The recent pass is the engine's, so it costs no queue
        # rows. The daily bar is in it so a daily strategy sees the day close within
        # a minute rather than an hour (ADR 0015).
        spec = JOBS["marketdata.candles_recent"]
        assert spec.home == "engine"
        assert spec.interval_seconds(settings()) == 60
        assert Resolution.DAY in RECENT_RESOLUTIONS
        assert set(RECENT_RESOLUTIONS) <= set(STORED_RESOLUTIONS)
        assert 1 <= RECENT_CANDLE_BARS <= 5

    async def test_an_unknown_kind_names_the_ones_there_are(self) -> None:
        with pytest.raises(KeyError, match=r"marketdata\.prices"):
            await run_job("marketdata.nonsense", settings=settings(), engine=None)  # type: ignore[arg-type]


class TestTheStoredResolutions:
    def test_spec_01_s_four(self) -> None:
        assert set(STORED_RESOLUTIONS) == {
            Resolution.MINUTE,
            Resolution.QUARTER_HOUR,
            Resolution.HOUR,
            Resolution.DAY,
        }

    def test_every_resolution_has_a_bar_length(self) -> None:
        """A resolution added to the seam without one here would silently get
        no backfill window at all."""
        for resolution in Resolution:
            assert resolution in BARS, resolution

    def test_the_backfill_window_is_bars_wide_not_a_fixed_span(self) -> None:
        """500 daily bars and 500 minute bars are not the same question, and
        one window for both would either starve the chart or re-fetch two
        years of minutes every run."""
        bars = settings().candle_backfill_bars
        assert BARS[Resolution.DAY] * bars > BARS[Resolution.MINUTE] * bars


class TestTheSymbolsItAsksFor:
    def test_the_catalogue_by_default(self) -> None:
        assert set(ingest().symbols) == set(BY_SYMBOL)

    def test_beta_symbols_overrides_it(self) -> None:
        """Spec 01 marks the eight [confirm], so they are correctable without
        a release; ``plan_sync`` turns a wrong one into a failed sync rather
        than a missing instrument."""
        assert ingest(BETA_SYMBOLS="XAUTUSD,OILUSD").symbols == ("XAUTUSD", "OILUSD")
