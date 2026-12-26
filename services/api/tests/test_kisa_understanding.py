"""More ways of asking: Hindi words, a missing market, a market that is not here, a topic."""

from __future__ import annotations

import json
from typing import Any

import pytest
from api_helpers import World, world  # noqa: F401
from test_kisa import FakeModel
from test_kisa_answers import SYMBOLS
from test_kisa_overview import NOW, AllMarkets
from test_kisa_overview import ask as ask_overview
from test_trade_routes import FakeTrading
from trader_helpers import trader

from fortitude_api.chat_intent import read_intent
from fortitude_api.kisa.hinglish import in_english
from fortitude_api.kisa.screen import screen_question
from fortitude_api.kisa.service import answer_question
from fortitude_api.kisa.tools import (
    WHICH_MARKET,
    FactPack,
    PlainReading,
    code_reply,
    plain_reading,
    route,
    unread,
)
from fortitude_api.kisa.topic import Topic, plan_for, topic_schema
from fortitude_core.model_gateway import RecordingProvider, Tier

IDS = {Tier.SMALL: "s", Tier.LARGE: "l"}


def reading(question: str) -> PlainReading | None:
    return plain_reading(in_english(question), SYMBOLS)


@pytest.mark.parametrize(
    "question",
    [
        "sona kitna hai",
        "sone ka bhav kya hai",
        "सोना कितना है",
        "gold ka price kya hai bhai",
        "chandi ka daam batao",
        "kaccha tel ka bhav",
    ],
)
def test_a_price_asked_in_hindi_is_read_by_code(question: str) -> None:
    got = reading(question)
    assert got is not None and got.price
    assert screen_question(question).kind == "ok"


def test_moves_indicators_and_the_whole_market_in_hindi() -> None:
    moved = reading("aaj sona kitna gira")
    assert moved is not None and moved.move
    rsi = reading("chandi ka rsi batao")
    assert rsi is not None and rsi.indicators
    for question in ("market kaisa hai", "bazaar ka haal", "market kaisa chal raha hai"):
        got = reading(question)
        assert got is not None and got.overview, question


@pytest.mark.parametrize(
    "question",
    [
        "kya sona kharidna chahiye",
        "sona kharidu ya bechu",
        "sona upar jayega",
        "gold badhega ya girega",
        "सोना खरीदना चाहिए",
    ],
)
def test_a_tip_asked_in_hindi_is_declined_by_code(question: str) -> None:
    assert screen_question(question).kind == "tip_request"


@pytest.mark.parametrize("question", ["mera sona bech do", "sab band kar do", "gold kharid lo"])
def test_an_action_asked_in_hindi_is_declined_by_code(question: str) -> None:
    assert screen_question(question).kind == "action_request"


@pytest.mark.parametrize("question", ["kitna margin chahiye", "What is my stop on gold?"])
def test_ordinary_words_are_not_taken_for_a_tip(question: str) -> None:
    assert screen_question(question).kind == "ok"


def test_english_is_left_exactly_as_typed() -> None:
    for question in ("How  do I set a stop?", "tell me to do it", "I am a niche trader"):
        assert in_english(question) == question


@pytest.mark.parametrize("question", ["RSI", "price?", "price now", "how much did it move"])
def test_a_figure_with_no_market_asks_which(question: str) -> None:
    assert code_reply(question, SYMBOLS) == ("which_market", WHICH_MARKET)


@pytest.mark.parametrize(
    ("question", "name"),
    [
        ("bitcoin price", "Bitcoin"),
        ("btc rsi", "Bitcoin"),
        ("nifty 50", "The Nifty"),
        ("usd inr rate", "The dollar-rupee rate"),
    ],
)
def test_a_market_that_is_not_here_says_so(question: str, name: str) -> None:
    got = code_reply(question, SYMBOLS)
    assert got is not None and got[0] == "market_not_here"
    assert got[1].startswith(f"{name} isn't one of the markets here.")


@pytest.mark.parametrize(
    "question",
    [
        "gold price",
        "what is RSI",
        "what does funding mean",
        "market update",
        "did I lose money on bitcoin",
        "what is my balance",
        "am I up or down today",
        "how much is my loss",
    ],
)
def test_code_does_not_interrupt_a_question_it_can_answer(question: str) -> None:
    assert code_reply(question, SYMBOLS) is None


def test_with_no_markets_read_code_does_not_ask_which() -> None:
    assert code_reply("gold RSI", []) is None


async def test_the_chat_needs_no_model_to_ask_which_market_or_to_hear_the_answer() -> None:
    for text, previous in (("RSI?", None), ("bitcoin price", None), ("gold", "RSI?")):
        provider = RecordingProvider(replies=[])
        intent, records = await read_intent(
            text, previous, None, provider=provider, model_ids=IDS, spent_today_paise=0
        )
        assert intent.kind == "question" and records == [], text


def test_why_is_gold_falling_reads_the_move() -> None:
    for question in ("why is gold falling", "why is oil rising"):
        assert "market_move" in {name for name, _ in route(question, SYMBOLS)}


# --- the topic reader --------------------------------------------------------------


def test_only_a_question_code_cannot_read_goes_to_the_topic_reader() -> None:
    assert unread("what mistakes do I keep making", SYMBOLS)
    assert unread("give me the lay of the land", SYMBOLS)
    for question in ("what is my balance", "show my trades", "gold fees", "what is funding"):
        assert not unread(question, SYMBOLS), question


def test_every_topic_has_a_plan_or_a_fixed_reply() -> None:
    known = {name for name, _ in route("gold", SYMBOLS)}
    for topic in topic_schema()["properties"]["topic"]["enum"]:
        chosen = plan_for(Topic(topic, "gold"), SYMBOLS)
        assert chosen is not None
        if topic not in ("advice", "action", "other", "how_the_app_works"):
            assert {name for name, _ in chosen[0]} - known or topic == "price", topic
    for market in topic_schema()["properties"]["market"]["enum"]:
        assert (plan_for(Topic("price", market), SYMBOLS) is None) == (market == "none")


async def by_topic_answer(*replies: Any, plan_facts: FactPack | None = None) -> tuple[Any, Any]:
    async def fallback() -> FactPack:
        pack = FactPack()
        pack.add("account_summary", "Equity", "₹24,620.00")
        return pack

    async def by_topic(topic: Topic) -> Any:
        chosen = plan_for(topic, SYMBOLS)
        return None if chosen is None else (plan_facts or await fallback(), chosen[1])

    provider = RecordingProvider(
        replies=[r if isinstance(r, str) else json.dumps(r) for r in replies]
    )
    doc, _ = await answer_question(
        "goldd rate plz",
        fallback,
        provider=provider,
        model_ids=IDS,
        spent_today_paise=0,
        now=NOW,
        by_topic=by_topic,
    )
    return doc, provider


@pytest.mark.parametrize(
    ("topic", "status", "reason"),
    [
        ("advice", "declined", "tip_request"),
        ("action", "declined", "action_request"),
        ("other", "abstained", "no_facts"),
    ],
)
async def test_topics_with_fixed_wording_make_no_second_call(
    topic: str, status: str, reason: str
) -> None:
    doc, provider = await by_topic_answer({"topic": topic, "market": "none"})
    assert (doc["status"], doc["reason"]) == (status, reason)
    assert len(provider.requests) == 1


async def test_a_price_with_no_market_asks_which() -> None:
    doc, _ = await by_topic_answer({"topic": "price", "market": "none"})
    assert doc["sentences"][0]["text"] == WHICH_MARKET


async def test_a_topic_outside_the_list_is_ignored_and_never_reaches_a_prompt() -> None:
    bad = {"topic": "place_order", "market": "gold"}
    answer = {
        "verdict": "answer",
        "sentences": [{"text": "Your equity is {f1}.", "facts": ["f1"]}],
        "links": [],
    }
    doc, provider = await by_topic_answer(bad, bad, answer, answer)
    assert "place_order" not in str(provider.requests[-1])
    assert doc["status"] in ("answered", "abstained")


async def test_the_overview_still_answers_with_no_model() -> None:
    doc, detail = await ask_overview("market update", AllMarkets())
    assert doc["status"] == "answered" and detail == "code_reading"


# --- the route ---------------------------------------------------------------------


class Trading(FakeTrading):
    async def instruments(self, user_id: Any) -> list[Any]:
        return await AllMarkets().instruments(user_id)

    async def positions(self, user_id: Any) -> list[Any]:
        return []


async def test_the_route_joins_his_last_question_only_when_it_helps(world: World) -> None:  # noqa: F811
    client, th, _ = await trader(world)
    world.ctx.trading = Trading()  # type: ignore[assignment]
    model = FakeModel()
    world.ctx.model = model  # type: ignore[assignment]

    async def said(question: str, previous: str | None = None) -> str:
        body = {"question": question, "previous_question": previous}
        r = await client.post("/v1/kisa/ask", json=body, headers=th)
        assert r.status_code == 200, r.text
        return " ".join(s["text"] for s in r.json()["sentences"])

    assert await said("price?") == WHICH_MARKET
    assert (await said("gold", "price?")).startswith("Gold is at ")
    assert (await said("aur chandi?", "sona kitna hai")).startswith("Silver is at ")
    # Another market is never answered with the one he asked about before.
    assert (await said("bitcoin price", "what is my stop on gold?")).startswith("Bitcoin isn't")
    # "It" is the market he was just asking about.
    assert "would put Silver at" in await said("what if it falls 2%", "silver price")
    assert (await said("and oil?", "what if gold falls 2%")).startswith("A 2% fall would put Oil")
    assert await said("price?", "what is RSI") == WHICH_MARKET
    assert model.provider_.requests == []


async def test_the_route_reads_a_topic_once_then_code_answers(world: World) -> None:  # noqa: F811
    client, th, _ = await trader(world)
    world.ctx.trading = Trading()  # type: ignore[assignment]
    model = FakeModel({"topic": "price", "market": "gold"})
    world.ctx.model = model  # type: ignore[assignment]
    r = await client.post("/v1/kisa/ask", json={"question": "yellow metal kidhar"}, headers=th)
    assert r.json()["sentences"][0]["text"].startswith("Gold is at ")
    assert len(model.provider_.requests) == 1
