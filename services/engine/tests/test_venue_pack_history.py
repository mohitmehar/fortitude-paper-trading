"""The browser gate's fixture history, judged by the engine that reads it.

The leverage ladder (S09, variant D) shows "N of 90 days reached the stop", and
``count_stop_odds`` refuses to answer at all when there are fewer than 90 stored
days or the newest is over a week old - correctly, because an invented count is
worse than none. The browser suite asserts a real count on all four rungs, so
the pack's history has to be long enough, recent enough and lively enough to
produce one.

That is a property of the pack (``fortitude_core.testing.venue_pack``) and of
the engine's counting together, which is why it is tested here rather than in
the core suite: this is the only place both can be imported.

No socket is opened: the ``recorded`` feed replays the pack through a
``MockTransport`` built inside the seam.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from fortitude_core.config import Settings
from fortitude_core.testing.venue_pack import write_pack
from fortitude_core.venues.base import Resolution
from fortitude_core.venues.factory import open_market_data
from fortitude_engine.trading.stopodds import DailyBar, count_stop_odds

SETTINGS = {
    "FORTITUDE_ENV": "local",
    "SERVICE_NAME": "engine",
    "DATABASE_URL_SYSTEM": "postgresql+psycopg://fortitude_system:x@localhost/fortitude",
    "MARKET_DATA_FEED": "recorded",
}


@pytest.fixture(scope="module")
def pack(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return write_pack(tmp_path_factory.mktemp("venue-pack"))


async def _bars(pack: Path, symbol: str, days: int) -> list[DailyBar]:
    now = datetime.now(UTC)
    settings = Settings({**SETTINGS, "MARKET_DATA_FIXTURES": str(pack)})
    async with open_market_data(settings) as feed:
        series = await feed.candles(symbol, Resolution.DAY, now - timedelta(days=days), now)
    return [DailyBar(ts=c.ts, open=c.open, high=c.high, low=c.low) for c in series.candles]


@pytest.mark.parametrize("stop_pct", ["0.25", "0.50", "1.00", "2.00"])
async def test_the_ladder_gets_a_count_not_not_known_yet(pack: Path, stop_pct: str) -> None:
    """Every rung the ladder draws, over the four stop distances it shows."""
    odds = count_stop_odds(
        await _bars(pack, "XAUTUSD", 200),
        stop_pct=Decimal(stop_pct),
        days=90,
        now=datetime.now(UTC),
    )
    assert odds.status == "ok", odds.reason
    assert odds.days_found >= 90
    assert odds.hit_long is not None and odds.hit_short is not None


async def test_a_tighter_stop_is_reached_on_more_days_than_a_wider_one(pack: Path) -> None:
    """The series is a path, not noise: the counts have to order correctly.

    A generator that produced independent daily ranges could pass the test
    above and still give a ladder whose rungs argue nothing. This is the cheap
    check that the history behaves like prices.
    """
    bars = await _bars(pack, "XAUTUSD", 200)
    now = datetime.now(UTC)
    counts = [
        count_stop_odds(bars, stop_pct=Decimal(pct), days=90, now=now).hit_long
        for pct in ("0.25", "0.50", "1.00", "2.00")
    ]
    assert all(count is not None for count in counts)
    assert counts == sorted(counts, reverse=True), counts
    # And the middle of the ladder is a real count rather than 0 of 90 or 90 of
    # 90, either of which draws four bars that say nothing.
    assert 0 < (counts[1] or 0) < 90, counts
