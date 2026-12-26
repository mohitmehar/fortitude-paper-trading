"""The backup daily series: what gets fetched, how it is labelled, what is refused.

The rows-in-Postgres half of this is in ``tests/pg/test_backup_history_pg.py``;
these are the parts that need no database. Between them they cover the thing
this feature must not get wrong, which is not "are the bars there" but "can a
stand-in series ever be mistaken for the venue's own".
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from fortitude_core.config import Settings
from fortitude_core.venues.base import (
    BackupHistory,
    BackupSeriesPlan,
    Candle,
    CandleSeries,
    Resolution,
)
from fortitude_core.venues.binance.symbol_map import BinanceMarket
from fortitude_core.venues.factory import (
    backup_history_plan,
    open_backup_history,
    open_backup_history_for,
)
from fortitude_engine.marketdata.backup_history import (
    MAX_BARS_PER_PAGE,
    MAX_PAGES,
    BackupHistoryIngest,
)

NOW = datetime(2026, 11, 14, 6, 0, tzinfo=UTC)

pytestmark = pytest.mark.anyio


def settings(**env: str) -> Settings:
    return Settings(
        {
            "SERVICE_NAME": "engine",
            "DATABASE_URL_SYSTEM": "postgresql+psycopg://u:p@localhost/db",
            "MARKET_DATA_FEED": "delta",
            **env,
        }
    )


def plan(**over: Any) -> BackupSeriesPlan:
    base: dict[str, Any] = {
        "symbol": "OILUSD",
        "source_symbol": "CLUSDT",
        "series_source": "binance",
        "licence_tag": "internal",
        "levels_track": False,
    }
    return BackupSeriesPlan(**{**base, **over})


class StubHistory:
    """A backup feed that answers from a list, and records what it was asked."""

    def __init__(self, candles: tuple[Candle, ...] = (), *, source: str = "binance") -> None:
        self._candles = candles
        self._source = source
        self.asked: list[tuple[str, Resolution, datetime, datetime, int]] = []

    async def candles(
        self,
        symbol: str,
        resolution: Resolution,
        start: datetime,
        end: datetime,
        *,
        limit: int = 1000,
    ) -> CandleSeries:
        self.asked.append((symbol, resolution, start, end, limit))
        return CandleSeries(
            symbol=symbol, resolution=resolution, candles=self._candles, source=self._source
        )


def ingest(history: StubHistory, *, plans: tuple[BackupSeriesPlan, ...] = (), **env: str) -> Any:
    @asynccontextmanager
    async def opener(_plan: BackupSeriesPlan) -> AsyncIterator[BackupHistory]:
        yield history

    return BackupHistoryIngest(
        settings(**env), open_history=opener, plans=plans or (plan(),), clock=lambda: NOW
    )


# ---------------------------------------------------------------------------
# The plan: what the seam hands over, and what it refuses to describe
# ---------------------------------------------------------------------------


class TestThePlan:
    def test_the_plan_covers_gold_and_oil_and_names_no_third_party_type(self) -> None:
        """The engine gets data, not the symbol map's own rows.

        It may not import ``fortitude_core.venues.binance`` at all, so a plan
        that leaked a ``BinanceMapping`` would be an import-linter failure
        waiting for the first caller to annotate it.
        """
        plans = backup_history_plan(settings())
        assert sorted(p.symbol for p in plans) == ["OILUSD", "XAUTUSD"]
        # Gold's daily series is Paxos gold, for depth (ADR 0009): XAUT's history
        # starts in March 2026, no longer than the venue's own.
        assert {p.source_symbol for p in plans} == {"CLUSDT", "PAXGUSDT"}
        assert {type(p).__name__ for p in plans} == {"BackupSeriesPlan"}

    def test_no_plan_claims_to_be_the_venues_own(self) -> None:
        for p in backup_history_plan(settings()):
            assert p.series_source != "delta", p.symbol

    def test_no_backup_daily_series_is_displayable(self) -> None:
        """Oil's is not a judgement call: its levels sit about 60% below the
        venue's, so a chart drawn from it would be wrong by that much whatever
        the licence says. Gold's daily series is a *different* token chosen for
        depth (PAXGUSDT, ADR 0009), so it is a stand-in for the desk's figures
        and never something to draw: the plan says ``internal`` although the
        like-for-like XAUT mapping keeps its own ``displayable`` Assumption.
        """
        tags = {p.symbol: p.licence_tag for p in backup_history_plan(settings())}
        assert tags == {"XAUTUSD": "internal", "OILUSD": "internal"}

    def test_only_the_series_the_desk_reads_loads_years(self) -> None:
        plans = {p.symbol: p for p in backup_history_plan(settings())}
        assert plans["XAUTUSD"].history_days == 2_400
        assert plans["OILUSD"].history_days is None
        deeper = backup_history_plan(settings(BINANCE_DESK_HISTORY_DAYS_1D="3000"))
        assert {p.symbol: p.history_days for p in deeper}["XAUTUSD"] == 3_000

    def test_a_plan_cannot_ask_for_no_days(self) -> None:
        with pytest.raises(ValueError, match="history_days must be positive"):
            plan(history_days=0)

    def test_oils_plan_says_its_levels_do_not_track_and_golds_says_they_do(self) -> None:
        plans = {p.symbol: p for p in backup_history_plan(settings())}
        assert not plans["OILUSD"].levels_track
        assert plans["XAUTUSD"].levels_track

    def test_a_plan_cannot_claim_the_venues_own_source(self) -> None:
        with pytest.raises(ValueError, match="cannot claim to be the venue's own"):
            plan(series_source="delta")

    def test_a_plan_whose_levels_do_not_track_cannot_be_displayable(self) -> None:
        with pytest.raises(ValueError, match="cannot be displayable"):
            plan(licence_tag="displayable")


# ---------------------------------------------------------------------------
# The window
# ---------------------------------------------------------------------------


class TestTheWindow:
    async def test_the_window_comes_from_config_and_covers_the_ninety_days_asked(self) -> None:
        start, end = ingest(StubHistory()).window(NOW)
        assert (NOW - start).days == 400
        assert (end - NOW).days == 1

    async def test_a_narrower_window_is_configurable(self) -> None:
        job = ingest(StubHistory(), BINANCE_BACKUP_HISTORY_DAYS_1D="120")
        start, _ = job.window(NOW)
        assert (NOW - start).days == 120

    async def test_the_end_reaches_past_now_so_todays_bar_is_not_dropped(self) -> None:
        """``[start, end)`` is half-open and ``count_stop_odds`` refuses an
        answer whose newest day is over a week old, so losing the newest bar on
        every run is the one gap that would matter."""
        _, end = ingest(StubHistory()).window(NOW)
        assert end > NOW

    async def test_the_default_window_fits_in_one_page(self) -> None:
        start, end = ingest(StubHistory()).window(NOW)
        assert (end - start).days < MAX_BARS_PER_PAGE

    async def test_a_plan_the_desk_reads_carries_its_own_longer_window(self) -> None:
        start, _ = ingest(StubHistory()).window(NOW, plan(history_days=2_400))
        assert (NOW - start).days == 2_400
        start, _ = ingest(StubHistory()).window(NOW, plan())
        assert (NOW - start).days == 400


# ---------------------------------------------------------------------------
# The fetch
# ---------------------------------------------------------------------------


def bar(day: int, *, open_: str = "87", high: str = "88", low: str = "86") -> Candle:
    return Candle(
        ts=datetime(2026, 11, day, tzinfo=UTC),
        open=Decimal(open_),
        high=Decimal(high),
        low=Decimal(low),
        close=Decimal(open_),
        volume=Decimal(1),
    )


class TestTheFetch:
    async def test_it_asks_for_daily_bars_under_the_sources_symbol(self) -> None:
        history = StubHistory((bar(1),))
        job = ingest(history)
        await job._fetch(plan(), *job.window(NOW))
        symbol, resolution, _start, _end, limit = history.asked[0]
        # CLUSDT, not OILUSD: the source's spelling, which is also what keeps a
        # re-run idempotent against `series`' unique (source, symbol).
        assert symbol == "CLUSDT"
        assert resolution is Resolution.DAY
        assert limit == MAX_BARS_PER_PAGE

    async def test_a_feed_that_labels_itself_the_venues_own_is_refused(self) -> None:
        """Defence against a mis-wired factory. Without it the caller would
        store these bars as ``delta`` and every oil price would be 60% wrong."""
        job = ingest(StubHistory((bar(1),), source="delta"))
        with pytest.raises(RuntimeError, match="labelled itself the venue's own"):
            await job._fetch(plan(), *job.window(NOW))

    async def test_an_empty_answer_is_not_an_error(self) -> None:
        job = ingest(StubHistory(()))
        assert await job._fetch(plan(), *job.window(NOW)) == ()

    async def test_a_window_longer_than_a_page_is_walked_forward_page_by_page(self) -> None:
        """Gold's 2,400-day window is three pages. Each page starts the day
        after the last bar of the one before, and a short page ends the walk."""
        first = datetime(2020, 8, 28, tzinfo=UTC)
        days = [first + timedelta(days=i) for i in range(2_265)]  # to 2026-11-10
        history = PagedHistory(days)
        job = ingest(history)  # type: ignore[arg-type]
        deep = plan(history_days=2_400)
        got = await job._fetch(deep, *job.window(NOW, deep))
        assert len(got) == 2_265 and [c.ts for c in got] == days
        starts = [s for s, _ in history.asked]
        assert starts[1] == days[999] + timedelta(days=1)
        assert starts[2] == days[1999] + timedelta(days=1)
        assert len(starts) == 3

    async def test_a_source_that_ignores_the_start_cannot_loop_for_ever(self) -> None:
        """A full page that never moves forward ends the walk, not the process."""
        days = [datetime(2020, 1, 1, tzinfo=UTC) + timedelta(days=i) for i in range(1_000)]
        history = PagedHistory(days, ignore_start=True)
        job = ingest(history)  # type: ignore[arg-type]
        got = await job._fetch(plan(history_days=2_400), datetime(2020, 1, 1, tzinfo=UTC), NOW)
        assert len(got) == 1_000 and len(history.asked) <= MAX_PAGES


class PagedHistory:
    """Answers like Binance: up to ``limit`` bars from ``start``, in order."""

    def __init__(self, days: list[datetime], *, ignore_start: bool = False) -> None:
        self._days = days
        self._ignore_start = ignore_start
        self.asked: list[tuple[datetime, datetime]] = []

    async def candles(
        self,
        symbol: str,
        resolution: Resolution,
        start: datetime,
        end: datetime,
        *,
        limit: int = 1000,
    ) -> CandleSeries:
        self.asked.append((start, end))
        picked = [d for d in self._days if self._ignore_start or start <= d < end][:limit]
        candles = tuple(
            Candle(
                ts=d, open=Decimal(1), high=Decimal(2), low=Decimal(1), close=Decimal(1),
                volume=Decimal(1),
            )
            for d in picked
        )  # fmt: skip
        return CandleSeries(symbol=symbol, resolution=resolution, candles=candles, source="binance")


# ---------------------------------------------------------------------------
# The factory: two hosts, and no socket where there must be none
# ---------------------------------------------------------------------------


class TestTheFactory:
    async def test_oil_is_opened_against_the_futures_host_and_path(self) -> None:
        """The distinction that hid oil for a week: CLUSDT is not on spot."""
        async with open_backup_history_for(settings(), plan()) as history:
            client = history._client  # type: ignore[attr-defined]
            assert str(client.base_url) == "https://fapi.binance.com"
            assert history._path == "/fapi/v1/klines"  # type: ignore[attr-defined]

    async def test_gold_is_opened_against_the_spot_host(self) -> None:
        gold = plan(symbol="XAUTUSD", source_symbol="XAUTUSDT", levels_track=True)
        async with open_backup_history_for(settings(), gold) as history:
            client = history._client  # type: ignore[attr-defined]
            assert str(client.base_url) == "https://api.binance.com"
            assert history._path == "/api/v3/klines"  # type: ignore[attr-defined]

    async def test_the_host_is_configurable(self) -> None:
        async with open_backup_history(
            settings(BINANCE_FUTURES_REST_URL="https://fapi.example.test"),
            market=BinanceMarket.FUTURES,
        ) as history:
            assert str(history._client.base_url) == "https://fapi.example.test"  # type: ignore[attr-defined]

    @pytest.mark.parametrize("feed", ["fake", "recorded"])
    async def test_a_feed_with_no_network_returns_no_bars_rather_than_inventing_them(
        self, feed: str
    ) -> None:
        """CI never calls the network and there is no recorded Binance pack.

        An invented oil history would feed the stop-odds count and produce a
        number a trader would act on, so the answer is nothing - and nothing
        with no exception, so a local ``make dev`` does not crash-loop one job.
        """
        async with open_backup_history(settings(MARKET_DATA_FEED=feed)) as history:
            series = await history.candles("CLUSDT", Resolution.DAY, NOW - timedelta(days=90), NOW)
        assert series.candles == ()
        assert series.is_backup

    @pytest.mark.parametrize("feed", ["fake", "recorded"])
    async def test_nothing_on_a_backup_feed_can_place_or_sign(self, feed: str) -> None:
        """The protocol has one method on purpose: there is no price on it to
        mistake for the venue's, and nothing to pass a credential to."""
        async with open_backup_history(settings(MARKET_DATA_FEED=feed)) as history:
            public = [n for n in dir(history) if not n.startswith("_")]
            assert public == ["candles"]

    async def test_the_real_client_sends_only_what_identifies_us(self) -> None:
        """An allow-list, not a deny-list.

        Stated as "these and nothing else" rather than as a list of banned
        header names, because a deny-list is only as good as the spellings
        somebody thought of - and because `scripts/check_no_order_calls.sh`
        rightly refuses to let those spellings appear in a non-guard file at
        all. The request is a symbol, an interval and two timestamps; there is
        no key in this product to send.
        """
        async with open_backup_history_for(settings(), plan()) as history:
            headers = history._client.headers  # type: ignore[attr-defined]
        assert set(headers) <= {"user-agent", "accept", "accept-encoding", "connection"}


# ---------------------------------------------------------------------------
# The protocol
# ---------------------------------------------------------------------------


def test_the_stub_and_the_real_client_both_satisfy_the_seam() -> None:
    from fortitude_core.venues.binance.history import BinanceHistory

    assert isinstance(StubHistory(), BackupHistory)
    assert issubclass(BinanceHistory, BackupHistory)
