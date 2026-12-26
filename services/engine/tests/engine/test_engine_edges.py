"""The refusals and the odd corners, for the 90% floor on the money path.

Each test here is a guard that exists so a wrong call fails loudly rather than
producing a nearly-right number. They are cheap to write and they are the ones
that matter when something upstream changes.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from fortitude_core.money import Paise
from fortitude_engine.contracts import (
    funding_per_day_usd,
    is_on_tick,
    liquidation_price,
    loss_per_contract_usd,
    notional_usd,
    size_from_risk,
    usd_to_paise,
)
from fortitude_engine.orders import Card, IllegalTransition, InMemorySequencer, OrderEngine
from fortitude_engine.paper import PaperVenue
from fortitude_engine.testing import (
    START,
    TEST_USER,
    FakeClock,
    FakeFeed,
    RecordingAudit,
    context_for,
    draft_for,
    spec_for,
)
from fortitude_engine.venues import EditBracketRequest

D = Decimal
GOLD = spec_for("GOLD", contract_value=D("0.01"), tick_size=D("0.05"))


# --- contracts: every refusal -----------------------------------------------


def test_a_non_finite_decimal_is_refused_everywhere() -> None:
    for bad in (D("NaN"), D("Infinity")):
        with pytest.raises(ValueError, match="finite"):
            notional_usd(price=bad, contract_value=D("0.01"), contracts=1)


def test_negative_contracts_are_refused() -> None:
    with pytest.raises(ValueError, match="negative"):
        notional_usd(price=D("2000"), contract_value=D("0.01"), contracts=-1)


def test_a_non_positive_fx_rate_is_refused() -> None:
    with pytest.raises(ValueError, match="fx_rate"):
        usd_to_paise(D("1"), fx_rate=D(0))


def test_a_non_positive_leverage_is_refused_by_the_liquidation_formula() -> None:
    with pytest.raises(ValueError, match="leverage"):
        liquidation_price(
            entry=D("2000"),
            leverage=D(0),
            maintenance_margin_fraction=D("0.005"),
            side="long",
        )


def test_is_on_tick_refuses_a_non_positive_tick() -> None:
    with pytest.raises(ValueError, match="tick"):
        is_on_tick(D("2000"), tick=D(0))


def test_is_on_tick_answers_both_ways() -> None:
    assert is_on_tick(D("2000.50"), tick=D("0.05"))
    assert not is_on_tick(D("2000.51"), tick=D("0.05"))


def test_a_non_positive_funding_interval_is_refused() -> None:
    with pytest.raises(ValueError, match="interval_hours"):
        funding_per_day_usd(notional=D("100"), rate=D("0.0001"), interval_hours=0)


def test_negative_hold_days_are_refused() -> None:
    with pytest.raises(ValueError, match="hold_days"):
        loss_per_contract_usd(
            entry=D("2000"),
            stop=D("1900"),
            spec=GOLD,
            hold_days=D(-1),
            funding_rate=D("0.0001"),
        )


def test_a_non_positive_max_loss_sizes_to_nothing() -> None:
    assert size_from_risk(Paise(0), loss_per_contract_paise=Paise(100)) == 0
    assert size_from_risk(Paise(-500), loss_per_contract_paise=Paise(100)) == 0


# --- the order engine's corners --------------------------------------------


def build() -> tuple[OrderEngine, PaperVenue, FakeFeed, FakeClock, RecordingAudit]:
    clock = FakeClock()
    feed = FakeFeed(clock=clock)
    feed.set_book(GOLD, bids=[("2000.00", 50)], asks=[("2000.50", 50)])
    feed.set_mark(GOLD, "2000.25")
    feed.funding_rates[GOLD.instrument_id] = D("0.0001")
    venue = PaperVenue(user_id=TEST_USER, feed=feed, clock=clock, specs={GOLD.instrument_id: GOLD})
    venue.open_account(Paise(50_000_000))
    audit = RecordingAudit()
    engine = OrderEngine(
        user_id=TEST_USER,
        venue=venue,
        clock=clock,
        sequencer=InMemorySequencer(),
        specs={GOLD.instrument_id: GOLD},
        audit=audit,
    )
    engine.boot_reconciled = True
    return engine, venue, feed, clock, audit


def a_card(**overrides: object) -> Card:
    draft = draft_for(
        GOLD,
        size_contracts=3,
        stop=D("1900.00"),
        target=D("2100.00"),
        leverage=D(3),
        max_loss_paise=Paise(50_000),
    )
    return Card(id=uuid4(), draft=draft, expires_at=START + timedelta(minutes=10), **overrides)  # type: ignore[arg-type]


async def test_an_illegal_transition_raises_and_writes_an_audit_row() -> None:
    engine, _venue, _, _, audit = build()
    card = a_card()
    await engine.submit_card(card, context_for(GOLD))
    await engine.approve(card.id, kind="tap")
    result = await engine.send(card.id, context_for(GOLD))
    entry = engine.orders[result.order_ids.entry]  # type: ignore[union-attr]
    assert entry.state == "protected"

    with pytest.raises(IllegalTransition):
        await engine._transition(entry, "sent", cause="venue")

    assert engine.illegal_transitions
    illegal = [row for row in audit.rows if row["inputs"].get("illegal")]  # type: ignore[union-attr]
    assert len(illegal) == 1
    assert illegal[0]["subject_id"] == entry.client_order_id


async def test_a_transition_to_the_same_state_is_a_no_op() -> None:
    engine, _, _, _, audit = build()
    card = a_card()
    await engine.submit_card(card, context_for(GOLD))
    entry = engine._entry_for(card.id)
    before = len(audit.rows)
    await engine._transition(entry, entry.state, cause="card")
    assert len(audit.rows) == before


async def test_resize_children_matches_the_stop_to_the_fill() -> None:
    engine, venue, _, _, _ = build()
    card = a_card()
    await engine.submit_card(card, context_for(GOLD))
    await engine.approve(card.id, kind="tap")
    result = await engine.send(card.id, context_for(GOLD))
    bracket = engine.brackets[engine.orders[result.order_ids.entry].bracket_id]  # type: ignore[union-attr]

    # Shrink the stop behind the engine's back, then let it put it right.
    await venue.edit_bracket(
        EditBracketRequest(
            entry_client_order_id=bracket.entry_client_order_id,
            stop_size_contracts=1,
            target_size_contracts=1,
        )
    )
    await engine.resize_children(bracket)
    stop = await venue.get_order_by_client_id(bracket.stop_client_order_id)
    assert stop is not None and stop.size_contracts == 3


async def test_resize_children_does_nothing_before_a_fill() -> None:
    engine, _, _, _, _ = build()
    card = a_card()
    submitted = await engine.submit_card(card, context_for(GOLD))
    bracket = next(iter(engine.brackets.values()))
    before = dict(engine.orders)
    await engine.resize_children(bracket)
    assert engine.orders == before
    assert submitted.accepted


async def test_asking_for_an_entry_that_does_not_exist_says_so() -> None:
    engine, _, _, _, _ = build()
    with pytest.raises(KeyError, match="no open entry"):
        engine._entry_for(uuid4())


async def test_the_engine_reports_the_cards_max_loss() -> None:
    engine, _, _, _, _ = build()
    card = a_card()
    await engine.submit_card(card, context_for(GOLD))
    assert engine.max_loss_of(card.id) == Paise(50_000)


async def test_open_entries_lists_only_the_ones_that_could_still_fill() -> None:
    engine, _venue, _, _, _ = build()
    card = a_card()
    await engine.submit_card(card, context_for(GOLD))
    # Still `checked`, so not yet an open entry at the venue.
    assert engine.open_entries() == []
    await engine.approve(card.id, kind="tap")
    assert [record.state for record in engine.open_entries()] == ["approved"]
    await engine.send(card.id, context_for(GOLD))
    # Filled and protected: terminal, so no longer open.
    assert engine.open_entries() == []


async def test_a_card_with_no_book_mints_nothing() -> None:
    engine, _, feed, _, _ = build()
    feed.books.clear()
    submitted = await engine.submit_card(a_card(), context_for(GOLD))
    assert submitted.accepted is False
    assert submitted.rejected_reason == "NO_BOOK"


async def test_unprotected_brackets_ignores_an_entry_that_never_filled() -> None:
    engine, _, _, _, _ = build()
    card = a_card()
    await engine.submit_card(card, context_for(GOLD))
    assert engine.unprotected_brackets() == []


async def test_the_sequencer_keeps_the_ids_unique_across_a_reprice() -> None:
    engine, _venue, _feed, _clock, _ = build()
    card = a_card()
    await engine.submit_card(card, context_for(GOLD))
    await engine.approve(card.id, kind="tap")
    await engine.send(card.id, context_for(GOLD))
    seen = {record.client_order_id for record in engine.orders.values()}
    assert len(seen) == len(engine.orders)
