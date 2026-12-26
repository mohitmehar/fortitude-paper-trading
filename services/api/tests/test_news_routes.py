"""S16 news view and T9 research view, through the api, on the worker's own views."""

from __future__ import annotations

import re
from datetime import datetime

from api_helpers import World
from trader_helpers import trader

from fortitude_api.news_port import ANSWER_UNAVAILABLE, NEWS_UNAVAILABLE, WorkerNews
from fortitude_worker.research.cache import ResearchCache
from fortitude_worker.research.config import ResearchConfig
from fortitude_worker.research.edgar import FilingStore
from fortitude_worker.research.fred import MacroStore
from fortitude_worker.research.testing import (
    GOLD,
    NOW,
    gold_calendar,
    gold_market,
    gold_news,
)

DIRECTION = re.compile(r"\b(buy|sell|bullish|bearish|go long|go short)\b", re.I)


def wire(w: World) -> None:
    async def filings() -> FilingStore:
        return FilingStore()

    async def macro() -> MacroStore:
        return MacroStore()

    news = gold_news()
    news.successes[GOLD] = NOW
    w.ctx.news = WorkerNews(
        news,
        gold_market(),
        gold_calendar(),
        filings,
        macro,
        ResearchCache(lambda: NOW),
        ResearchConfig(),
    )
    w.ctx.clock = lambda: NOW  # type: ignore[assignment]


async def test_news_needs_a_signed_in_trader(world: World) -> None:
    assert (await world.client.get("/v1/news")).status_code == 401


async def test_unwired_news_says_so_in_a_sentence(world: World) -> None:
    client, _, _ = await trader(world)
    r = await client.get("/v1/news")
    assert r.status_code == 503
    assert NEWS_UNAVAILABLE in r.text


async def test_headlines_newest_first_with_move_since_and_no_direction(world: World) -> None:
    client, _, _ = await trader(world)
    wire(world)
    r = await client.get("/v1/news", params={"instrument": GOLD})
    assert r.status_code == 200, r.text
    body = r.json()
    rows = body["rows"]
    assert len(rows) == 2
    stamps = [datetime.fromisoformat(x["published"]["as_of"]) for x in rows]
    assert stamps == sorted(stamps, reverse=True)
    first = rows[0]
    assert first["domain"] == "news.test" and first["url"].startswith("https://")
    # A plain fact or absent (no bar at the publish minute here); never a verdict.
    assert "move_since" in first and "stale_price_note" in first
    assert first["trade_this"]["direction"] is None
    assert first["trade_this"]["route"].startswith(f"/trade/chart/{GOLD}")
    assert body["caption"] == "Move since published, not a cause"
    assert body["answer_note"] == ANSWER_UNAVAILABLE
    assert body["names"][GOLD]
    assert not DIRECTION.search(r.text)
    assert "delta" not in r.text.lower()


async def test_research_view_has_panels_and_unknown_is_404(world: World) -> None:
    client, _, _ = await trader(world)
    wire(world)
    r = await client.get(f"/v1/research/{GOLD}")
    assert r.status_code == 200, r.text
    names = [p["name"] for p in r.json()["panels"]]
    assert len(names) == 5
    assert not DIRECTION.search(r.text)
    assert (await client.get("/v1/research/NOPE")).status_code == 404
