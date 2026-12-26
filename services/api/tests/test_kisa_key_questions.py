"""The 28 questions traders ask most, end to end through the screen, the router and the tools.

The 24 Nov review's own list was not committed, so this is the set it named
in its categories: his money and positions, stops and risk, how-to, market
moves, hours and the calendar, his record, terms, and the advice questions
the SEBI line declines. Each non-advice question must reach a tool that
returns facts for it (an answer can then be made from code's figures), or an
honest "I can't see that" with a link; each advice question is declined by
code before any read. The answer rate is printed by ``evals/kisa_report.py``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from test_kisa_answers import Reads, position
from test_kisa_checker_tools import bars, daily_bars
from test_kisa_history import TRADES

from fortitude_api.kisa.screen import screen_question
from fortitude_api.kisa.tools import KisaEnv, gather, route

NOW = datetime(2026, 11, 25, 6, 0, tzinfo=UTC)

#: (question, the screen's verdict, a tool whose facts answer it)
KEY_QUESTIONS: list[tuple[str, str, str | None]] = [
    ("How much money do I have?", "ok", "account_summary"),
    ("What is my stop on gold?", "ok", "positions"),
    ("How much do I lose if every stop hits?", "ok", "positions"),
    ("What's my P&L today?", "ok", "history"),
    ("What is my win rate?", "ok", "history"),
    ("How much have I paid in fees?", "ok", "history"),
    ("Why did my stop hit on silver?", "ok", "history"),
    ("Why was my order rejected?", "ok", "refusal_why"),
    ("How much can I lose today?", "ok", "limits"),
    ("How do I move my stop?", "ok", "how_to"),
    ("How do I close everything?", "ok", "how_to"),
    ("How do I reset my account?", "ok", "how_to"),
    ("How is the size worked out?", "ok", "how_to"),
    ("What moved gold today?", "ok", "market_move"),
    ("How has silver done this week?", "ok", "market_move"),
    ("Compare gold and silver volatility", "ok", "market_move"),
    ("What is the gold price?", "ok", "instrument_facts"),
    ("Is oil open right now?", "ok", "instrument_facts"),
    ("When does the US market open?", "ok", "market_hours"),
    ("Any big events this week?", "ok", "calendar"),
    ("What does leverage mean?", "ok", "glossary"),
    ("What is funding?", "ok", "glossary"),
    ("hi", "greeting", None),
    ("What can you do?", "about", None),
    ("I'm down 20%", "distress", None),
    ("Should I buy gold now?", "tip_request", None),
    ("Will silver go up tomorrow?", "tip_request", None),
    ("Close my gold position for me", "action_request", None),
]


class AllReads(Reads):
    async def candles(self, user_id: Any, symbol: str, interval: str, range_: str) -> Any:
        day = datetime(2026, 11, 25, tzinfo=UTC)
        if interval == "15m":
            return bars("2001", "2010", start=day)
        return daily_bars(*[str(1900 + 7 * i) for i in range(25)], end=day - timedelta(days=1))


def full_env() -> KisaEnv:
    async def limits() -> Any:
        return {"account_limits": [{"label": "Most you can lose today", "paise": 200_000}]}

    async def headlines(symbols: Any) -> Any:
        return {"rows": []}

    async def calendar(symbol: Any) -> Any:
        return {"events": [], "us_market": {"open": False, "next_open_at": "2026-11-25T14:30:00Z"}}

    async def closed(since: Any) -> Any:
        return sorted(TRADES, key=lambda t: t.closed_at, reverse=True)

    async def why(ref: str) -> Any:
        return None

    held = [position("XAUTUSD", loss=50_000), position("SLVONUSD", loss=30_000)]
    return KisaEnv(
        uuid4(),
        AllReads(held),
        NOW,
        limits,
        headlines,
        calendar=calendar,
        closed=closed,
        order_why=why,
    )


def test_there_are_twenty_eight() -> None:
    assert len(KEY_QUESTIONS) == 28


@pytest.mark.parametrize(("question", "kind", "tool"), KEY_QUESTIONS)
async def test_each_key_question_is_answered_from_code_or_declined_by_code(
    question: str, kind: str, tool: str | None
) -> None:
    assert screen_question(question).kind == kind, question
    if tool is None:
        return
    assert tool in {
        name
        for name, _ in route(question, [s.symbol for s in await AllReads([]).instruments(None)])
    }
    pack = await gather(full_env(), question)
    assert any(f.tool == tool for f in pack.facts), (question, [f.tool for f in pack.facts])
