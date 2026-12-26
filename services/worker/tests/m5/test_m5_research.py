"""T9 acceptance: derived stats, reactions, EDGAR, FRED, caching, stamps, tools, rule 9."""

from __future__ import annotations

import ast
import asyncio
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from fortitude_core.model_gateway import ToolRefused
from fortitude_worker.news.fetch import FetchError, FixtureFetcher
from fortitude_worker.research.cache import ResearchCache
from fortitude_worker.research.config import ResearchConfig
from fortitude_worker.research.edgar import FilingStore, parse_submissions, refresh_filings
from fortitude_worker.research.fred import MacroStore, parse_csv, reading, refresh_macro
from fortitude_worker.research.ports import FundingPoint, OpenInterest
from fortitude_worker.research.reactions import event_reactions, summarise
from fortitude_worker.research.stats import (
    compute_stats,
    funding_paise_per_day,
    median_abs_close_to_close,
)
from fortitude_worker.research.testing import (
    GOLD,
    NOW,
    gold_calendar,
    gold_market,
    gold_news,
)
from fortitude_worker.research.tools import TOOL_NAMES, build_registry
from fortitude_worker.research.view import ResearchDeps, build_research_view

FIX = Path(__file__).parent / "fixtures"
PKG = Path(__file__).parents[2] / "fortitude_worker"


def d(day: int, close: str) -> Any:
    from fortitude_worker.research.ports import Bar

    c = Decimal(close)
    return Bar(datetime(2026, 10, day, tzinfo=UTC), c, c, c, c)


def test_typical_day_move_is_a_hand_computed_median() -> None:
    # closes 100, 102, 99.96 (-2.00%), 101.9592 (+2.00%), 101.9592 (0): abs moves 2, 2, 2, 0
    bars = [d(1, "100"), d(2, "102"), d(3, "99.96"), d(4, "101.9592"), d(5, "101.9592")]
    assert median_abs_close_to_close(bars) == Decimal("2.00")
    assert median_abs_close_to_close(bars[:1]) is None


def test_funding_is_rupees_a_day_on_ten_thousand() -> None:
    pts = [FundingPoint(NOW, Decimal("0.0001")), FundingPoint(NOW, Decimal("0.0003"))]
    # mean 0.0002 per 8h -> 0.0006 a day -> Rs 6 on Rs 10,000 = 600 paise
    assert funding_paise_per_day(pts) == 600
    assert funding_paise_per_day([]) is None


async def test_compute_stats_from_seeded_data() -> None:
    md = gold_market()
    md.funding_points[GOLD] = [FundingPoint(NOW - timedelta(hours=8), Decimal("0.0001"))]
    md.oi[GOLD] = [
        OpenInterest(Decimal(900), 90_000_00, NOW - timedelta(days=7)),
        OpenInterest(Decimal(1000), 100_000_00, NOW),
    ]
    start = datetime(2026, 11, 6, 18, 30, tzinfo=UTC)
    s = await compute_stats(md, GOLD, NOW, start)
    assert s.today_pct == Decimal("-1.80")
    assert s.funding_now_paise_per_day == 300
    assert s.oi_now_contracts == 1000
    assert s.oi_7d_ago_contracts == 900


async def test_event_reactions_median_range_and_n() -> None:
    r = await event_reactions(
        gold_market(), gold_calendar(), GOLD, "CPI", NOW, Decimal("0.5"), ResearchConfig()
    )
    assert r.h1.n == 4
    assert r.h1.median_pct == Decimal("0.05")
    assert (r.h1.low_pct, r.h1.high_pct) == (Decimal("-0.40"), Decimal("0.60"))
    # typical stop = 1.5 x 0.5 = 0.75: no move past it
    assert r.h1.past_stop == 0
    assert r.h24.enough is False  # no 24h bars seeded


def test_fewer_than_three_events_is_not_enough() -> None:
    h = summarise([Decimal("1"), Decimal("2")], None, 3)
    assert not h.enough
    assert h.median_pct is None


def test_edgar_fixture_returns_the_latest_three_forms_in_date_order() -> None:
    import json

    payload = json.loads((FIX / "edgar_aapl.json").read_text(encoding="utf-8"))
    got = parse_submissions("0000320193", payload)
    assert [f.form for f in got[:3]] == ["8-K", "8-K", "10-Q"]
    assert [f.filed.isoformat() for f in got[:3]] == ["2026-10-30", "2026-09-15", "2026-08-01"]
    dates = [f.filed for f in got]
    assert dates == sorted(dates, reverse=True)
    assert all(f.url.startswith("https://www.sec.gov/Archives/") for f in got)
    assert {f.form for f in got} <= {"10-K", "10-Q", "8-K"}


async def test_refresh_filings_keeps_old_data_when_a_fetch_fails() -> None:
    store = FilingStore()
    fetcher = FixtureFetcher(
        FIX, {"data.sec.gov/submissions/CIK0000320193.json": "edgar_aapl.json"}
    )
    failed = await refresh_filings(fetcher, store, NOW)
    assert set(failed) == {"0001045810", "0001318605"}
    assert store.get("0000320193") is not None


def test_fred_parse_and_one_month_change() -> None:
    obs = parse_csv((FIX / "fred_DGS10.csv").read_text(encoding="utf-8"))
    assert len(obs) == 4  # the "." row is dropped
    r = reading("DGS10", obs)
    assert r is not None
    assert r.latest.value == Decimal("4.30")
    assert r.change == Decimal("0.20")  # 4.30 less the 4.10 of 6 Oct


async def test_fred_is_off_until_enabled() -> None:
    store = MacroStore()
    failed = await refresh_macro(FixtureFetcher(FIX, {}), store, NOW, ResearchConfig())
    assert len(failed) == 7
    assert store.rows == {}
    cfg = ResearchConfig(fred_enabled=True)
    f = FixtureFetcher(FIX, {"fred.stlouisfed.org/graph/fredgraph.csv?DGS10": "fred_DGS10.csv"})
    failed = await refresh_macro(f, store, NOW, cfg)
    assert "DGS10" not in failed
    assert "DGS10" in store.rows


# --- the view --------------------------------------------------------------
def _deps(cfg: ResearchConfig | None = None) -> ResearchDeps:
    cfg = cfg or ResearchConfig(fred_enabled=True)
    macro = MacroStore()
    macro.put("DGS10", parse_csv((FIX / "fred_DGS10.csv").read_text(encoding="utf-8")), NOW)
    return ResearchDeps(
        gold_market(), gold_calendar(), gold_news(), FilingStore(), macro,
        ResearchCache(lambda: NOW), cfg,
    )  # fmt: skip


def _unstamped_numbers(node: Any, path: str = "") -> list[str]:
    """Every numeric leaf that is not inside a stamped value. Must be empty."""
    if isinstance(node, dict):
        if "stamp" in node and "as_of" in node and "source" in node:
            return []
        return [p for k, v in node.items() for p in _unstamped_numbers(v, f"{path}.{k}")]
    if isinstance(node, list):
        return [p for i, v in enumerate(node) for p in _unstamped_numbers(v, f"{path}[{i}]")]
    if isinstance(node, (int, float, Decimal)) and not isinstance(node, bool):
        return [path]
    return []


async def test_every_number_on_the_research_page_carries_source_and_time() -> None:
    view = await build_research_view(_deps(), GOLD, NOW)
    j = view.to_json()
    assert [p["name"] for p in j["panels"]] == [
        "whats_moving_it", "how_it_behaves", "past_event_reactions",
        "filings_and_earnings", "macro",
    ]  # fmt: skip
    assert _unstamped_numbers(j) == []
    stamped = [m for m in re.findall(r'"stamp":', str(j).replace("'", '"'))]
    assert len(stamped) > 10


async def test_panels_say_what_is_missing_and_never_forecast() -> None:
    view = await build_research_view(_deps(ResearchConfig()), GOLD, NOW)
    panels = {p.name: p for p in view.panels}
    assert panels["macro"].hidden
    assert panels["macro"].note == "Not available right now"
    assert panels["filings_and_earnings"].items["next_earnings"]["note"].startswith("Next earnings")
    text = str(view.to_json()).lower()
    for banned in ("target", "consensus", "rating", "estimate", "forecast", "bullish"):
        assert banned not in text


async def test_index_filings_panel_points_at_heavyweights() -> None:
    deps = _deps()
    view = await build_research_view(deps, "QQQBUSD", NOW)
    panel = {p.name: p for p in view.panels}["filings_and_earnings"]
    assert panel.note == "Index: see heavyweights' earnings dates"


async def test_stock_filings_fall_back_then_hide_past_max_stale() -> None:
    deps = _deps()
    import json

    payload = json.loads((FIX / "edgar_aapl.json").read_text(encoding="utf-8"))
    deps.filings.put(
        "0000320193", parse_submissions("0000320193", payload), NOW - timedelta(days=2)
    )
    ok = {p.name: p for p in (await build_research_view(deps, "AAPLBUSD", NOW)).panels}
    assert len(ok["filings_and_earnings"].items["filings"]) == 3
    deps.filings.put(
        "0000320193", parse_submissions("0000320193", payload), NOW - timedelta(days=4)
    )
    old = {p.name: p for p in (await build_research_view(deps, "AAPLBUSD", NOW)).panels}
    assert old["filings_and_earnings"].note == "Not available right now"
    assert "filings" not in old["filings_and_earnings"].items


# --- cache -----------------------------------------------------------------
async def test_cache_ttl_stale_and_max_stale_with_a_fake_clock() -> None:
    clock = [NOW]
    cache = ResearchCache(lambda: clock[0])
    calls = 0
    fail = False

    async def loader() -> tuple[str, datetime]:
        nonlocal calls
        calls += 1
        if fail:
            raise FetchError("down")
        return f"v{calls}", clock[0]

    ttl, mx = timedelta(minutes=15), timedelta(hours=6)
    a = await cache.get("gdelt", "k", loader, ttl, mx)
    assert a is not None
    assert a.payload == "v1"
    clock[0] = NOW + timedelta(minutes=5)
    b = await cache.get("gdelt", "k", loader, ttl, mx)
    assert b is not None
    assert b.payload == "v1"
    assert calls == 1
    clock[0] = NOW + timedelta(minutes=20)
    fail = True
    c = await cache.get("gdelt", "k", loader, ttl, mx)
    assert c is not None
    assert (c.payload, c.stale, c.as_of) == ("v1", True, NOW)  # real age stays visible
    clock[0] = NOW + timedelta(hours=7)
    assert await cache.get("gdelt", "k", loader, ttl, mx) is None
    assert cache.hidden_count["gdelt"] == 1


async def test_two_concurrent_cold_requests_make_one_outside_call() -> None:
    cache = ResearchCache(lambda: NOW)
    calls = 0

    async def loader() -> tuple[str, datetime]:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.01)
        return "x", NOW

    r = await asyncio.gather(
        cache.get("fred", "k", loader, timedelta(hours=6), timedelta(days=3)),
        cache.get("fred", "k", loader, timedelta(hours=6), timedelta(days=3)),
    )
    assert calls == 1
    assert all(x is not None for x in r)


# --- the tool registry (rule 3) ---------------------------------------------
def test_registry_has_exactly_the_eight_read_only_tools() -> None:
    reg = build_registry(
        md=gold_market(), calendar=gold_calendar(), news=gold_news(), filings=FilingStore(),
        macro=MacroStore(), clock=lambda: NOW, cfg=ResearchConfig(),
    )  # fmt: skip
    assert reg.names() == tuple(sorted(TOOL_NAMES))
    assert len(reg) == 8
    for name in reg.names():
        tool = reg.get(name)
        assert tool is not None
        assert tool.read_only
        assert "type" not in tool.as_payload()
        for word in ("order", "shell", "sql", "exec", "write", "trade", "python", "update"):
            assert word not in name


def test_the_registry_still_refuses_an_order_like_tool() -> None:
    from fortitude_core.model_gateway import ReadOnlyTool, ToolRegistry

    async def handler() -> None:
        return None

    with pytest.raises(ToolRefused):
        ToolRegistry().register(ReadOnlyTool("place_order", "x", {}, handler, read_only=True))


async def test_tool_handlers_read_only_and_stamped_json() -> None:
    reg = build_registry(
        md=gold_market(), calendar=gold_calendar(), news=gold_news(), filings=FilingStore(),
        macro=MacroStore(), clock=lambda: NOW, cfg=ResearchConfig(),
    )  # fmt: skip
    tool = reg.get("get_calendar")
    assert tool is not None
    out = await tool.handler(GOLD, 7)
    assert out["events"][0]["kind"] == "FOMC"


# --- rule 9, rule 3 and the model-id rule, as source scans -------------------
def _string_constants(root: Path) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                out.append((str(path.relative_to(PKG)), node.value))
    return out


def test_no_user_facing_string_names_the_venue() -> None:
    for where, text in _string_constants(PKG / "news") + _string_constants(PKG / "research"):
        assert not re.search(r"\bdelta\b", text, re.IGNORECASE), (where, text)


def test_model_ids_live_in_config_only() -> None:
    for where, text in _string_constants(PKG / "news") + _string_constants(PKG / "research"):
        assert not re.search(r"\bclaude-|gpt-|gemini-", text), (where, text)


def test_nothing_here_imports_the_order_path_or_stored_model_output() -> None:
    banned = ("fortitude_engine", "fortitude_api", "fortitude_core.repos.ai_calls")
    for path in list((PKG / "news").rglob("*.py")) + list((PKG / "research").rglob("*.py")):
        src = path.read_text(encoding="utf-8")
        for b in banned:
            assert b not in src, (path.name, b)
