"""The margin mode a card was approved with is the mode the order, the venue
position and the persisted rows carry, and nothing on the way can change it.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from fortitude_engine.orders import Card
from fortitude_engine.orders.result import TradeResult
from fortitude_engine.testing import START, context_for, draft_for

from .test_bracket_lifecycle import GOLD, build

D = Decimal


def cross_card() -> Card:
    draft = draft_for(
        GOLD, size_contracts=3, target=D("2100.00"), stop=D("1900.00"), margin_mode="cross"
    )
    return Card(id=uuid4(), draft=draft, expires_at=START + timedelta(minutes=10))


async def test_a_cross_card_places_a_cross_entry_and_a_cross_position() -> None:
    engine, venue, _, _, _ = build()
    card = cross_card()
    submitted = await engine.submit_card(card, context_for(GOLD))
    assert submitted.accepted, submitted.rejected_reason
    await engine.approve(card.id, kind="tap")
    sent = await engine.send(card.id, context_for(GOLD))
    assert sent.accepted, sent.rejected_reason

    entries = [o for o in engine.orders.values() if o.role == "entry"]
    assert [o.margin_mode for o in entries] == ["cross"]
    assert [p.margin_mode for p in await venue.positions()] == ["cross"]


async def test_the_default_card_is_isolated_all_the_way_down() -> None:
    engine, venue, _, _, _ = build()
    card = Card(
        id=uuid4(),
        draft=draft_for(GOLD, size_contracts=3, target=D("2100.00"), stop=D("1900.00")),
        expires_at=START + timedelta(minutes=10),
    )
    await engine.submit_card(card, context_for(GOLD))
    await engine.approve(card.id, kind="tap")
    await engine.send(card.id, context_for(GOLD))
    assert {o.margin_mode for o in engine.orders.values()} == {"isolated"}
    assert [p.margin_mode for p in await venue.positions()] == ["isolated"]


def test_a_trade_result_defaults_to_isolated() -> None:
    assert TradeResult(user_id=uuid4(), instrument_id=uuid4()).margin_mode == "isolated"
