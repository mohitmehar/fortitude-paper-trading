"""Kisa answers the questions traders actually ask.

How-to questions get code-written how-to facts (not an action decline), the
router reads words as words and names as names, every rupee figure comes from
the engine's own fields, and greetings, "what can you do" and distress get
fixed words with no model call.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from typing import Any
from uuid import uuid4

import pytest
from structlog.testing import capture_logs

from fortitude_api.kisa.glossary import HOW_TO, how_to_in
from fortitude_api.kisa.screen import DISTRESS_TEXT, screen_question
from fortitude_api.kisa.service import answer_question
from fortitude_api.kisa.tools import FactPack, KisaEnv, gather, route
from fortitude_core.model_gateway import RecordingProvider, Tier
from fortitude_engine.trading.models import AccountView, InstrumentView, PositionView

NOW = datetime(2026, 11, 24, 6, 0, tzinfo=UTC)
SYMBOLS = [
    "XAUTUSD",
    "SLVONUSD",
    "OILUSD",
    "QQQBUSD",
    "SPYBUSD",
    "NVDABUSD",
    "TSLABUSD",
    "AAPLBUSD",
]
NAMES = {
    "XAUTUSD": "Gold",
    "SLVONUSD": "Silver",
    "OILUSD": "Oil",
    "QQQBUSD": "Nasdaq 100",
    "SPYBUSD": "S&P 500",
    "NVDABUSD": "Nvidia",
    "TSLABUSD": "Tesla",
    "AAPLBUSD": "Apple",
}


def tools(question: str) -> list[tuple[str, str | None]]:
    return route(question, SYMBOLS)


def names(question: str) -> set[str]:
    return {name for name, _ in tools(question)}


# --- 2. the screen: how-to is not a request to act ------------------------------


@pytest.mark.parametrize(
    "question",
    [
        "How do I move my stop?",
        "how can I change my stop on gold",
        "How do I close everything?",
        "How do I close my gold position?",
        "how do i reset my account",
        "Where do I cancel my entry?",
        "Can I move my stop?",
        "how to make a rule",
    ],
)
def test_how_to_questions_pass_the_screen(question: str) -> None:
    assert screen_question(question).kind == "ok", question


@pytest.mark.parametrize(
    "question",
    [
        "Can you move my stop?",
        "move my stop to 1985",
        "close my gold position for me",
        "how do I get you to close my position",
        "Please close all positions",
    ],
)
def test_asking_kisa_to_act_is_still_declined(question: str) -> None:
    assert screen_question(question).kind == "action_request", question


@pytest.mark.parametrize(
    ("question", "topics"),
    [
        ("How do I move my stop?", ["move_stop"]),
        ("How do I close everything?", ["close_all"]),
        ("how can I close my silver trade", ["close_one"]),
        ("how do i reset my account", ["reset"]),
        ("Where do I cancel my entry?", ["cancel_entry"]),
        ("How is my size worked out?", ["sizing"]),
        ("how do I make a rule", ["make_rule"]),
        ("what is the last price?", ["last_price"]),
        ("Why was my gold position closed?", []),
        ("What is my stop on gold?", []),
    ],
)
def test_how_to_topics(question: str, topics: list[str]) -> None:
    assert how_to_in(question) == topics


def test_how_to_facts_link_to_where_he_does_it_and_name_no_figure() -> None:
    for topic, (label, value, href) in HOW_TO.items():
        assert not re.search(r"\d", label + value), topic
        assert "delta" not in (label + value).lower(), topic
        assert href is None or href.startswith("/"), topic
    assert HOW_TO["move_stop"][2] == "/positions"
    assert HOW_TO["close_all"][2] == "/stop"
    assert HOW_TO["reset"][2] == "/settings"


def test_a_how_to_question_routes_to_how_to_facts() -> None:
    assert ("how_to", "move_stop") in tools("How do I move my stop?")
    assert ("how_to", "close_all") in tools("how do i close everything")


# --- 3. routing ----------------------------------------------------------------


def test_words_are_whole_words() -> None:
    assert "instrument_facts" not in names("Did I spoil my account?")
    assert not any(arg == "OILUSD" for _, arg in tools("my spoiled trade"))
    assert ("instrument_facts", "OILUSD") in tools("what is the oil price")


@pytest.mark.parametrize(
    ("question", "symbol"),
    [
        ("NVDA fees", "NVDABUSD"),
        ("tsla price", "TSLABUSD"),
        ("What does AAPL cost?", "AAPLBUSD"),
        ("QQQ funding", "QQQBUSD"),
        ("spy price", "SPYBUSD"),
        ("Is the Nasdaq 100 open?", "QQQBUSD"),
        ("S&P 500 fees", "SPYBUSD"),
        ("what is one gold contract worth", "XAUTUSD"),
    ],
)
def test_tickers_and_display_names_are_named(question: str, symbol: str) -> None:
    assert ("instrument_facts", symbol) in tools(question)


def test_the_market_being_open_is_not_about_his_positions() -> None:
    assert "positions" not in names("Is the gold market open?")
    assert "positions" not in names("When does the market open?")
    assert "positions" in names("Explain my open trades")
    assert "positions" in names("What do I have open?")


def test_p_and_l_goes_to_positions() -> None:
    assert "positions" in names("What's my P&L?")
    assert "positions" in names("pnl on gold")


@pytest.mark.parametrize(
    "question", ["How much can I lose today?", "I'm down on silver", "What is at risk?"]
)
def test_losing_words_go_to_limits(question: str) -> None:
    assert "limits" in names(question)


def test_at_risk_also_reads_the_positions_total() -> None:
    assert "positions" in names("How much is at risk if every stop hits?")


def test_a_term_question_gets_no_account_overview() -> None:
    plan = names("What does leverage mean?")
    assert "glossary" in plan
    assert "account_summary" not in plan
    plan = names("What is funding?")
    assert "account_summary" not in plan and "positions" not in plan


def test_a_vague_question_still_gets_the_overview() -> None:
    assert {"account_summary", "positions"} <= names("Explain this to me")


def test_my_stop_on_an_instrument_is_his_position_there_only() -> None:
    plan = tools("What is my stop on nasdaq 100?")  # what position nudges ask
    assert ("positions", "QQQBUSD") in plan
    assert not any(name == "instrument_facts" for name, _ in plan)
    assert ("positions", "SPYBUSD") in tools("What is my stop on s&p 500?")


def test_limits_and_instrument_facts_come_before_positions() -> None:
    order = [name for name, _ in tools("How much can I lose on gold at this price?")]
    assert order.index("limits") < order.index("positions")
    assert order.index("instrument_facts") < order.index("positions")


# --- 4. rupee facts, every number from code ----------------------------------------


def position(symbol: str, *, loss: int | None, distance: int | None = 40_000) -> PositionView:
    return PositionView(
        symbol,
        NAMES[symbol],
        "long",
        5,
        D("2000.5"),
        D("2001"),
        1,
        4_200,
        0,
        D(3),
        300_000,
        D("1500"),
        D("1990"),
        None,
        True,
        NOW,
        loss_at_stop_paise=loss,
        distance_to_stop_paise=distance,
    )


def instrument(symbol: str) -> InstrumentView:
    return InstrumentView(
        symbol,
        NAMES[symbol],
        D("0.01"),
        D("0.05"),
        1,
        D("0.0005"),
        D("0.0002"),
        D(5),
        8,
        "gold_24x5",
        True,
        None,
        NOW + timedelta(days=1),
        D("2000.25"),
        1,
        D("0.0001"),
        16_802_100,
        unit="ounce",
    )


class Reads:
    def __init__(self, held: list[PositionView]) -> None:
        self.held = held

    async def account(self, user_id: Any) -> AccountView:
        return AccountView(2_500_000, 2_450_000, 12_000, 2_462_000, 612_345, 1_850_000, 2)

    async def positions(self, user_id: Any) -> list[PositionView]:
        return self.held

    async def orders(self, user_id: Any, limit: int) -> list[Any]:
        return []

    async def instruments(self, user_id: Any) -> list[InstrumentView]:
        return [instrument(s) for s in SYMBOLS]


def env(held: list[PositionView], limits: Any = None) -> KisaEnv:
    async def read_limits() -> Any:
        return limits

    async def read_headlines(symbols: Any) -> Any:
        return None

    return KisaEnv(uuid4(), Reads(held), NOW, read_limits, read_headlines)


def values(pack: FactPack) -> dict[str, str]:
    return {f.label: f.value for f in pack.facts}


async def test_each_position_carries_its_rupee_loss_and_distance_to_the_stop() -> None:
    pack = await gather(env([position("XAUTUSD", loss=50_000, distance=40_000)]), "my stop?")
    v = values(pack)
    assert v["Gold loss if the stop is hit, fees included"] == "₹500.00"
    assert v["Gold rupees the price can move before the stop"] == "₹400.00"


async def test_the_total_if_every_stop_hits_is_the_engines_sum() -> None:
    held = [position("XAUTUSD", loss=50_000), position("SLVONUSD", loss=-2_000)]
    v = values(await gather(env(held), "what is at risk if every stop hits?"))
    # A stop that locks in a gain adds nothing and offsets nothing.
    assert v["Loss if every open stop is hit, fees included"] == "₹500.00"
    assert v["Silver loss if the stop is hit, fees included"].startswith("none: the stop locks")
    assert v["Margin locked across open positions"] == "₹6,123.45"


async def test_an_unknown_loss_makes_the_total_unknown() -> None:
    held = [position("XAUTUSD", loss=50_000), position("SLVONUSD", loss=None)]
    v = values(await gather(env(held), "what is at risk?"))
    assert v["Loss if every open stop is hit, fees included"] == "not known"


async def test_positions_are_filtered_to_the_named_instrument() -> None:
    held = [position("XAUTUSD", loss=50_000), position("QQQBUSD", loss=30_000)]
    pack = await gather(env(held), "What is my stop on nasdaq 100?")
    labels = [f.label for f in pack.facts]
    assert "Nasdaq 100 stop price" in labels
    assert not any(label.startswith("Gold ") for label in labels)
    # The total is still the whole account's.
    assert values(pack)["Loss if every open stop is hit, fees included"] == "₹800.00"


async def test_no_position_in_the_named_instrument_says_so() -> None:
    pack = await gather(env([position("XAUTUSD", loss=50_000)]), "what is my stop on tesla?")
    assert values(pack)["Open position in Tesla"] == "none"


async def test_the_mark_is_in_rupees_first_with_the_dollar_price_beside_it() -> None:
    v = values(await gather(env([]), "gold price"))
    assert v["Gold mark price"] == "₹1,68,021.00 per ounce ($2,000.25)"


async def test_limits_and_instrument_facts_survive_the_cap_and_truncation_is_logged() -> None:
    held = [position(s, loss=10_000) for s in SYMBOLS]
    limits = {"account_limits": [{"label": f"Limit {n}", "paise": 100_000} for n in range(8)]}
    with capture_logs() as logs:
        pack = await gather(env(held, limits), "How much can I lose on gold and oil?")
    labels = [f.label for f in pack.facts]
    assert len(pack.facts) == 40
    assert "Limit 7" in labels and "Gold mark price" in labels and "Oil mark price" in labels
    truncated = [e for e in logs if e["event"] == "kisa.facts_truncated"]
    assert truncated and truncated[0]["dropped"].get("positions", 0) > 0
    assert "question" not in truncated[0]


# --- 5. fixed replies, no model call --------------------------------------------------


async def _answer(question: str) -> tuple[dict[str, Any], RecordingProvider]:
    provider = RecordingProvider(replies=[])

    async def facts() -> FactPack:
        raise AssertionError("a fixed reply reads nothing")

    doc, records = await answer_question(
        question,
        facts,
        provider=provider,
        model_ids={Tier.SMALL: "s", Tier.LARGE: "l"},
        spent_today_paise=0,
        now=NOW,
    )
    assert records == []
    assert provider.requests == []
    return doc, provider


@pytest.mark.parametrize("question", ["hi", "Hello Kisa!", "namaste", "good morning"])
async def test_a_greeting_is_answered_by_code(question: str) -> None:
    doc, _ = await _answer(question)
    assert doc["status"] == "answered" and doc["reason"] == ""
    assert "Kisa" in doc["sentences"][0]["text"]


@pytest.mark.parametrize("question", ["What can you do?", "who are you", "what can I ask?"])
async def test_what_can_you_do_is_answered_by_code(question: str) -> None:
    doc, _ = await _answer(question)
    assert doc["status"] == "answered"
    assert "don't give tips" in doc["sentences"][0]["text"]


@pytest.mark.parametrize(
    "question",
    [
        "I'm down 20%",
        "im down 20 percent, what do i do",
        "help",
        "I lost everything",
        "I'm down a lot, should I sell everything?",
        "I can't stop losing",
    ],
)
async def test_distress_points_at_limits_cooldown_and_stop_and_suggests_nothing(
    question: str,
) -> None:
    doc, _ = await _answer(question)
    assert doc["status"] == "answered"
    text = doc["sentences"][0]["text"]
    assert text == DISTRESS_TEXT
    assert {"Limits", "cooldown", "STOP"} <= set(re.findall(r"Limits|cooldown|STOP", text))
    assert {link["href"] for link in doc["links"]} >= {"/limits", "/stop"}
    assert not re.search(r"\d", text)
    # The no-advice line: nothing about closing, reducing or holding a trade.
    assert not re.search(r"\byou (should|could|might)\b|\breduce\b|\bclose (it|them|your)\b", text)


def test_ordinary_questions_with_help_are_not_distress() -> None:
    assert screen_question("help me understand margin").kind == "ok"
    assert screen_question("How much am I down on gold?").kind == "ok"


# --- review follow-ups: the screen is not too eager ----------------------------------


@pytest.mark.parametrize(
    "question",
    [
        "Can I lose everything with 5x leverage?",
        "What is panic selling?",
        "Why am I losing too much on fees?",
        "I am down 2% today, what is my loss if the stop hits?",
        "How do I move my stop, thank you",
        "how do you move a stop?",
        "What do you know about gold?",
        "What can I ask about my stops?",
        "Does STOP close everything?",
    ],
)
def test_ordinary_questions_get_an_answer_not_a_script(question: str) -> None:
    assert screen_question(question).kind == "ok", question


@pytest.mark.parametrize(
    "question",
    [
        "How do I close a trade? Also close all my positions now",
        "How do I close my trade, can kisa do it",
        "close all my positions",
    ],
)
def test_a_how_to_prefix_does_not_cover_a_request_to_act(question: str) -> None:
    assert screen_question(question).kind == "action_request", question
