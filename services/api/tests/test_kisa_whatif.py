"""'What if' questions: read narrowly, and worked out with the engine's own functions."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal as D
from typing import Any
from uuid import uuid4

import pytest
from test_kisa_answers import SYMBOLS, Reads, instrument, position

from fortitude_api.chat_intent import read_intent
from fortitude_api.kisa.hinglish import in_english
from fortitude_api.kisa.screen import screen_question
from fortitude_api.kisa.service import answer_question
from fortitude_api.kisa.tools import KisaEnv, gather, plain_reading
from fortitude_api.kisa.whatif import parse_what_if
from fortitude_core.model_gateway import RecordingProvider, Tier

NOW = datetime(2026, 11, 24, 6, 0, tzinfo=UTC)
IDS = {Tier.SMALL: "s", Tier.LARGE: "l"}


class Market(Reads):
    """Gold at exactly $2,000, with Rs 80 a dollar, so the sums can be done by hand."""

    def __init__(self, held: Any = (), age: int = 1) -> None:
        super().__init__(list(held))
        self.age = age

    async def instruments(self, user_id: Any) -> list[Any]:
        return [
            replace(
                instrument(s),
                mark=D(2000),
                mark_paise=16_000_000,
                contract_value=D("0.001"),
                mark_age_seconds=self.age,
            )
            for s in SYMBOLS
        ]


def held(**changes: Any) -> Any:
    """Long 100 contracts of 0.001 oz from $2,000: Rs 8 for each dollar gold moves."""
    base = replace(
        position("XAUTUSD", loss=40_000),
        contracts=100,
        average_entry=D(2000),
        mark=D(2000),
        stop_price=D(1950),
        target_price=D(2200),
        liquidation_price=D(1500),
        gain_at_target_paise=150_000,
    )
    return replace(base, **changes)


async def ask(question: str, *positions: Any, age: int = 1) -> tuple[str, dict[str, Any]]:
    async def nothing(*_: Any) -> Any:
        return None

    read = in_english(question)
    env = KisaEnv(uuid4(), Market(positions, age), NOW, nothing, nothing)

    async def facts() -> Any:
        return await gather(env, read)

    doc, records = await answer_question(
        question,
        facts,
        provider=None,
        model_ids=IDS,
        spent_today_paise=0,
        now=NOW,
        plain=plain_reading(read, SYMBOLS),
    )
    assert records == []
    return " ".join(s["text"] for s in doc["sentences"]), doc


async def test_an_open_trade_is_worked_out_at_the_price_he_supposes() -> None:
    said, doc = await ask("How much would I lose if gold falls 2%?", held())
    # 2% of $2,000 is $40; $40 x 0.1 oz x Rs 80 = Rs 320.
    assert "A 2% fall would put Gold at ₹1,56,800.00 per ounce ($1,960)." in said
    assert "would be down ₹320.00 on the price since you opened it, before fees" in said
    assert "would not be reached" in said
    assert doc["status"] == "answered"
    facts = {f["id"]: f["value"] for f in doc["facts"]}
    assert all(s["text"] == facts[s["facts"][0]] for s in doc["sentences"])


async def test_a_stop_in_the_way_is_what_he_would_lose() -> None:
    said, _ = await ask("how much would I lose if gold falls 5%", held())
    assert "its stop at ₹1,56,000.00 per ounce ($1,950) comes first" in said
    assert "for a loss of about ₹400.00 with fees" in said
    assert "the result can be worse" in said
    assert "₹800" not in said


async def test_a_target_in_the_way_is_what_he_would_make() -> None:
    said, _ = await ask("what if gold hits 2300", held())
    assert "its target at ₹1,76,000.00 per ounce ($2,200) comes first" in said
    assert "for a gain of about ₹1,500.00 after fees" in said


async def test_a_short_gains_when_the_price_falls_and_its_stop_is_above() -> None:
    short = held(side="short", stop_price=D(2050), target_price=None, liquidation_price=D(2500))
    said, _ = await ask("what if gold falls 1%", short)
    assert "would be up ₹160.00" in said
    said, _ = await ask("what if gold rises 5%", short)
    assert "its stop at" in said and "comes first" in said


async def test_a_trade_whose_stop_is_not_placed_never_claims_the_stop_saves_him() -> None:
    bare = held(protected=False)
    said, _ = await ask("what if gold falls 5%", bare)
    assert "down ₹800.00" in said and "stop is not in place yet" in said
    said, _ = await ask("what if gold falls 30%", bare)
    assert "closed by force at about" in said


async def test_with_no_trade_it_is_shown_on_ten_thousand_rupees() -> None:
    said, _ = await ask("how much would I lose if gold falls 2%")
    assert "You have no open Gold trade." in said
    assert "On each ₹10,000.00 of Gold bought, that is a loss of ₹200.00 before fees" in said


async def test_capital_and_leverage_he_names() -> None:
    said, _ = await ask("if I put ₹10,000 in gold at 5x and it falls 2% how much do I lose")
    assert "₹10,000.00 at 5x is ₹50,000.00 of Gold" in said
    assert "a loss of ₹1,000.00 before fees" in said
    said, _ = await ask("if I short 1 lakh of gold and it falls 3% what is my profit")
    assert "₹1,00,000.00 at 1x" in said and "a gain of ₹3,000.00" in said


async def test_a_short_he_supposes_is_not_answered_with_the_buy_he_holds() -> None:
    said, _ = await ask("if I short gold and it falls 2% what will I make", held())
    assert "You have no open Gold short." in said and "a gain of ₹200.00" in said


async def test_leverage_is_never_worked_out_above_five() -> None:
    said, _ = await ask("if I put 10,000 in gold at 20x and it falls 2% how much do I lose")
    assert "goes up to 5x" in said and "₹50,000.00 of Gold" in said
    said, doc = await ask("if I put 10,000 in gold at 20x and it falls 30% how much do I lose")
    assert "closed by force" in said and "Every trade here has a stop" in said
    assert len(doc["sentences"]) == 4


async def test_a_loss_past_his_capital_is_a_forced_close() -> None:
    said, _ = await ask("if I put 10,000 in gold at 5x and it falls 30% how much do I lose")
    assert "closed by force before then" in said


@pytest.mark.parametrize(
    ("question", "price"),
    [
        ("what if gold hits 2100", "($2,100)"),
        ("what if gold hits $1,900", "($1,900)"),
        ("what if gold goes to 1,76,000", "($2,200)"),
        ("what if gold falls to ₹1,44,000", "($1,800)"),
        ("how much would I lose if gold falls 50 dollars", "($1,950)"),
        ("how much would I lose if gold falls by ₹8,000", "($1,900)"),
        ("what if gold drops 100 points", "($1,900)"),
        ("how much would a 2% drop in gold cost me", "($1,960)"),
        ("agar sona 2100 pahunch jaye to kitna fayda hoga", "($2,100)"),
    ],
)
async def test_a_price_is_read_in_dollars_or_rupees(question: str, price: str) -> None:
    said, _ = await ask(question)
    assert price in said


async def test_a_figure_that_is_no_gold_price_is_not_guessed_at() -> None:
    said, _ = await ask("what if gold hits 50")
    assert "I can't use that figure as a Gold price" in said and "loss" not in said


async def test_no_market_named_uses_his_one_open_trade_or_asks() -> None:
    said, _ = await ask("what happens if it falls 2%", held())
    assert "Your Gold" in said
    said, _ = await ask("what happens if it falls 2%")
    assert said.startswith("Which market?")


async def test_an_old_price_says_how_old() -> None:
    said, _ = await ask("what if gold falls 2%", age=7200)
    assert "The price it starts from is" in said


@pytest.mark.parametrize(
    "question",
    [
        "how much would I lose if gold falls 2%",
        "how much would I lose if gold drops to 3900",
        "what would my loss be if silver falls 5%",
        "agar sona 2% gire to kitna nuksan hoga",
        "if oil goes up by 3 percent what will I make",
    ],
)
async def test_a_what_if_passes_the_screen_and_needs_no_model(question: str) -> None:
    assert screen_question(question).kind == "ok"
    provider = RecordingProvider(replies=[])
    intent, records = await read_intent(
        question, None, "gold", provider=provider, model_ids=IDS, spent_today_paise=0
    )
    assert intent.kind == "question" and records == [] and provider.requests == []


@pytest.mark.parametrize(
    "question",
    [
        "should I sell if gold falls 2%",
        "will gold fall 2%",
        "will gold fall if the fed cuts",
        "if gold falls 2% will it recover",
        "if gold falls 2% should I buy more and how much would I make",
        "agar gold 2% gire to kharidna chahiye",
    ],
)
def test_asking_for_a_view_is_still_declined(question: str) -> None:
    assert screen_question(question).kind == "tip_request"


@pytest.mark.parametrize(
    "question",
    [
        "buy gold if it falls to 4000",
        "sell gold if it hits 4000, risk 500",
        "alert me if gold hits 4000",
        "whenever gold falls 2% buy it",
        "how much did I lose when gold fell 2%",
        "what if I buy gold at 3900 and it goes to 4100",
        "what if I lose 2% a day",
        "how much would I lose if gold falls 2% a day for a week",
        "why did my loss grow if gold fell 2%",
        "gold price",
    ],
)
def test_orders_alerts_rules_and_the_past_are_not_what_ifs(question: str) -> None:
    assert parse_what_if(question) is None
