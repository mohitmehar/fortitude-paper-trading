"""Follow-ups from his own previous question, tools read at the same time, honest abstentions.

* 'and silver?' after 'what is my stop on gold?' asks about silver's stop;
  'what about this week?' after 'what is my P&L today?' keeps the topic. Only
  his own words are joined: nothing Kisa wrote is sent back (rule 3).
* The tools run at the same time and the facts still come out in the plan's
  order, so ids and the cap's priority never depend on timing.
* An abstention says where he can look himself.
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from test_kisa_answers import SYMBOLS, Reads, env, position, tools

from fortitude_api.kisa.followup import is_follow_up, resolve_follow_up
from fortitude_api.kisa.service import answer_question
from fortitude_api.kisa.tools import FactPack, KisaEnv, aliases_for, gather, instruments_named
from fortitude_core.model_gateway import RecordingProvider, Tier

NOW = datetime(2026, 11, 25, 6, 0, tzinfo=UTC)


def resolve(question: str, previous: str | None) -> str:
    return resolve_follow_up(question, previous, SYMBOLS, instruments_named, aliases_for)


def test_what_counts_as_a_follow_up() -> None:
    for q in ("and silver?", "What about this week?", "how about oil", "silver?", "this week"):
        assert is_follow_up(q), q
    for q in ("hi", "What is my stop on gold?", "How do I move my stop?", "thanks"):
        assert not is_follow_up(q), q


def test_the_instrument_is_swapped_and_the_topic_carries_over() -> None:
    joined = resolve("and silver?", "What is my stop on gold?")
    assert "gold" not in joined.lower() and "silver" in joined and "stop" in joined
    assert ("positions", "SLVONUSD") in tools(joined)


def test_the_timeframe_carries_over() -> None:
    joined = resolve("what about this week?", "What's my P&L today?")
    assert "P&L" in joined and "this week" in joined
    assert "history" in {n for n, _ in tools(joined)}


def test_a_question_that_stands_alone_is_not_joined() -> None:
    assert resolve("What is funding?", "What is my stop on gold?") == "What is funding?"
    assert resolve("and silver?", None) == "and silver?"
    assert resolve("and silver?", "   ") == "and silver?"


async def test_a_follow_up_to_a_tip_request_is_still_declined_by_code() -> None:
    provider = RecordingProvider(replies=[])

    async def facts() -> FactPack:
        raise AssertionError("declined before any read")

    doc, records = await answer_question(
        resolve("and silver?", "Should I buy gold now?"),
        facts,
        provider=provider,
        model_ids={Tier.SMALL: "s", Tier.LARGE: "l"},
        spent_today_paise=0,
        now=NOW,
        asked="and silver?",
    )
    assert doc["reason"] == "tip_request" and records == [] and provider.requests == []


async def test_a_greeting_after_a_question_is_a_greeting() -> None:
    async def facts() -> FactPack:
        raise AssertionError("a fixed reply reads nothing")

    doc, _ = await answer_question(
        "thanks",
        facts,
        provider=RecordingProvider(replies=[]),
        model_ids={Tier.SMALL: "s", Tier.LARGE: "l"},
        spent_today_paise=0,
        now=NOW,
        asked="thanks",
    )
    assert doc["status"] == "answered" and "Kisa" in doc["sentences"][0]["text"]


# --- parallel reads, deterministic order ---------------------------------------------


class SlowReads(Reads):
    DELAY = 0.05

    async def account(self, user_id: Any) -> Any:
        await asyncio.sleep(self.DELAY)
        return await super().account(user_id)

    async def positions(self, user_id: Any) -> list[Any]:
        await asyncio.sleep(self.DELAY)
        return await super().positions(user_id)

    async def orders(self, user_id: Any, limit: int) -> list[Any]:
        await asyncio.sleep(self.DELAY)
        return []


async def test_tools_read_at_the_same_time_and_facts_keep_the_plan_order() -> None:
    question = "How much money do I have, what are my positions and my orders on gold?"
    held = [position("XAUTUSD", loss=50_000)]
    fast = await gather(env(held), question)

    async def none(*_: Any) -> Any:
        return None

    slow_env = KisaEnv(uuid4(), SlowReads(held), NOW, none, none)
    started = time.perf_counter()
    slow = await gather(slow_env, question)
    took = time.perf_counter() - started
    assert [(f.id, f.label) for f in slow.facts] == [(f.id, f.label) for f in fast.facts]
    # account + positions (+ its account read) + orders, one after another, is 4 x 50 ms.
    assert took < 4 * SlowReads.DELAY, took


# --- honest abstentions ---------------------------------------------------------------


async def test_an_abstention_says_where_he_can_look() -> None:
    async def nothing() -> FactPack:
        return FactPack()

    doc, _ = await answer_question(
        "what is the weather",
        nothing,
        provider=RecordingProvider(replies=[]),
        model_ids={Tier.SMALL: "s", Tier.LARGE: "l"},
        spent_today_paise=0,
        now=NOW,
    )
    assert doc["status"] == "abstained" and doc["links"]

    pack = FactPack()
    pack.add("account_summary", "Equity", "₹1.00")

    async def some() -> FactPack:
        return pack

    reply = {"verdict": "cannot_answer", "sentences": [], "links": []}
    doc, _ = await answer_question(
        "what is the weather",
        some,
        provider=RecordingProvider(replies=[json.dumps(reply)]),
        model_ids={Tier.SMALL: "s", Tier.LARGE: "l"},
        spent_today_paise=0,
        now=NOW,
    )
    assert doc["status"] == "abstained" and doc["links"]
