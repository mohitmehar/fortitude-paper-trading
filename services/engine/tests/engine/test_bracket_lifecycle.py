"""PRD test 2 and spec O2/O3: brackets, the state machine and the ids.

Stop and target rest on entry; partial fills resize both at each step; a
cancelled entry leaves zero open child orders; a stop rejection cancels the
entry; the same ``client_order_id`` sent twice produces one order.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from fortitude_core.money import Paise
from fortitude_engine.orders import (
    TRANSITIONS,
    Card,
    IllegalTransition,
    InMemorySequencer,
    OrderEngine,
    assert_legal,
    child_id,
    entry_limit_price,
    id_day,
    is_legal,
    is_open,
    mint,
    parse,
)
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

D = Decimal
GOLD = spec_for("GOLD", contract_value=D("0.01"), tick_size=D("0.05"))


#: A tick so coarse that the entry's 0.1% edge rounds back **below** the best
#: ask, so the entry rests instead of crossing. That is a real consequence of
#: rounding toward the book, and the only way an O2 entry ever rests.
BIG_TICK = spec_for("BIGTICK", contract_value=D("0.01"), tick_size=D("10"))


def build(
    *,
    balance_paise: int = 2_500_000,
    spec: object = GOLD,
    bids: list[tuple[str, int]] | None = None,
    asks: list[tuple[str, int]] | None = None,
    mark: str = "2000.25",
) -> tuple[OrderEngine, PaperVenue, FakeFeed, FakeClock, RecordingAudit]:
    instrument = spec if isinstance(spec, type(GOLD)) else GOLD
    clock = FakeClock()
    feed = FakeFeed(clock=clock)
    feed.set_book(
        instrument,
        bids=bids if bids is not None else [("2000.00", 10), ("1999.50", 20)],
        asks=asks if asks is not None else [("2000.50", 5), ("2001.00", 20)],
    )
    feed.set_mark(instrument, mark)
    feed.funding_rates[instrument.instrument_id] = D("0.0001")
    venue = PaperVenue(
        user_id=TEST_USER,
        feed=feed,
        clock=clock,
        specs={instrument.instrument_id: instrument},
    )
    venue.open_account(Paise(balance_paise))
    audit = RecordingAudit()
    engine = OrderEngine(
        user_id=TEST_USER,
        venue=venue,
        clock=clock,
        sequencer=InMemorySequencer(),
        specs={instrument.instrument_id: instrument},
        audit=audit,
    )
    engine.boot_reconciled = True
    return engine, venue, feed, clock, audit


def card_for(spec: object = GOLD, **overrides: object) -> Card:
    draft = draft_for(
        spec if isinstance(spec, type(GOLD)) else GOLD,  # type: ignore[arg-type]
        size_contracts=overrides.pop("size_contracts", 3),  # type: ignore[arg-type]
        target=overrides.pop("target", D("2100.00")),  # type: ignore[arg-type]
        stop=overrides.pop("stop", D("1900.00")),  # type: ignore[arg-type]
        leverage=overrides.pop("leverage", D(3)),  # type: ignore[arg-type]
        max_loss_paise=overrides.pop("max_loss_paise", Paise(50_000)),  # type: ignore[arg-type]
    )
    return Card(
        id=uuid4(),
        draft=draft,
        expires_at=START + timedelta(minutes=10),
        **overrides,  # type: ignore[arg-type]
    )


async def place(engine: OrderEngine, card: Card, spec: object = GOLD) -> object:
    instrument = spec if isinstance(spec, type(GOLD)) else GOLD
    submitted = await engine.submit_card(card, context_for(instrument))
    assert submitted.accepted, submitted.rejected_reason
    await engine.approve(card.id, kind="tap")
    return await engine.send(card.id, context_for(instrument))


# --- ids --------------------------------------------------------------------


def test_the_id_is_ft_mmdd_nnnn_with_the_role_suffix() -> None:
    assert mint(START, 47) == "FT-1124-0047"
    assert child_id("FT-1124-0047", "stop") == "FT-1124-0047-S"
    assert child_id("FT-1124-0047", "target") == "FT-1124-0047-T"
    assert child_id("FT-1124-0047", "close") == "FT-1124-0047-C"
    assert parse("FT-1124-0047-S") == (11, 24, 47, "-S")


def test_the_counter_resets_on_the_ist_calendar_date() -> None:
    # 23:00 UTC on the 24th is 04:30 IST on the 25th, so the id says 1125.
    late = START.replace(hour=23, minute=0)
    assert mint(late, 1) == "FT-1125-0001"
    assert id_day(late).day == 25


def test_a_counter_outside_the_four_digit_range_is_refused() -> None:
    with pytest.raises(ValueError, match="counter"):
        mint(START, 10_000)
    with pytest.raises(ValueError, match="counter"):
        mint(START, 0)


def test_a_child_of_a_child_is_refused() -> None:
    with pytest.raises(ValueError, match="child"):
        child_id("FT-1124-0047-S", "stop")
    with pytest.raises(ValueError, match="order id"):
        child_id("nonsense", "stop")


def test_the_sequencer_counts_per_day() -> None:
    sequencer = InMemorySequencer()
    day = id_day(START)
    assert [sequencer.next_counter(day) for _ in range(3)] == [1, 2, 3]
    assert sequencer.next_counter(id_day(START + timedelta(days=1))) == 1


def test_the_entry_price_is_the_best_price_plus_a_tenth_of_a_percent() -> None:
    # Buy: 2000.50 * 1.001 = 2002.5005, down to the 0.05 tick.
    assert entry_limit_price(
        best_bid=D("2000.00"), best_ask=D("2000.50"), side="long", tick=D("0.05")
    ) == D("2002.50")
    # Sell: 2000.00 * 0.999 = 1998.00 exactly.
    assert entry_limit_price(
        best_bid=D("2000.00"), best_ask=D("2000.50"), side="short", tick=D("0.05")
    ) == D("1998.00")


def test_no_entry_price_without_a_book_side() -> None:
    assert entry_limit_price(best_bid=None, best_ask=None, side="long", tick=D("0.05")) is None
    assert entry_limit_price(best_bid=None, best_ask=None, side="short", tick=D("0.05")) is None


# --- the state machine ------------------------------------------------------


def test_every_transition_in_the_table_is_legal_and_nothing_else_is() -> None:
    for from_state, allowed in TRANSITIONS.items():
        for to_state in allowed:
            assert is_legal(from_state, to_state), (from_state, to_state)
        for to_state in TRANSITIONS:
            if to_state not in allowed:
                assert not is_legal(from_state, to_state), (from_state, to_state)


def test_an_illegal_transition_raises_and_names_both_states() -> None:
    with pytest.raises(IllegalTransition) as caught:
        assert_legal("FT-1124-0001", "cancelled", "filled")
    assert "cancelled -> filled" in str(caught.value)


def test_terminal_states_are_protected_rejected_and_cancelled() -> None:
    assert not is_open("protected")
    assert not is_open("rejected")
    assert not is_open("cancelled")
    # `filled` is deliberately not terminal: an unprotected position is not done.
    assert is_open("filled")


# --- the bracket ------------------------------------------------------------


async def test_the_stop_and_target_rest_as_soon_as_the_entry_fills() -> None:
    engine, venue, _, _, audit = build()
    card = card_for(size_contracts=3)
    result = await place(engine, card)
    ids = result.order_ids  # type: ignore[attr-defined]
    assert ids is not None

    stop = await venue.get_order_by_client_id(ids.stop)
    target = await venue.get_order_by_client_id(ids.target)
    assert stop is not None and stop.state == "resting"
    assert target is not None and target.state == "resting"

    entry = engine.orders[ids.entry]
    assert entry.filled_contracts == 3
    assert entry.state == "protected"
    bracket = engine.brackets[entry.bracket_id]
    assert bracket.status == "stop_confirmed"
    assert bracket.stop_qty == 3
    assert "stop.confirmed" in audit.actions()


async def test_a_partial_fill_resizes_the_stop_and_target_at_each_step() -> None:
    # One thin level, so 5 of the 8 fill and the remainder rests.
    engine, venue, feed, clock, _ = build(asks=[("2000.50", 5)])
    card = card_for(size_contracts=8, max_loss_paise=Paise(50_000))
    result = await place(engine, card)
    ids = result.order_ids  # type: ignore[attr-defined]
    entry = engine.orders[ids.entry]

    assert entry.filled_contracts == 5
    assert entry.state == "partly_filled"
    stop = await venue.get_order_by_client_id(ids.stop)
    assert stop is not None and stop.size_contracts == 5

    # More depth arrives at the entry's own price; the rest fills and both
    # children grow with it.
    clock.advance(seconds=1)
    feed.set_book(GOLD, bids=[("2002.00", 20)], asks=[("2002.50", 20)])
    feed.set_mark(GOLD, "2002.25")
    await venue.poll()
    await engine.sync()

    assert engine.orders[ids.entry].filled_contracts == 8
    stop = await venue.get_order_by_client_id(ids.stop)
    target = await venue.get_order_by_client_id(ids.target)
    assert stop is not None and stop.size_contracts == 8
    assert target is not None and target.size_contracts == 8
    assert engine.orders[ids.entry].state == "protected"


async def test_a_cancelled_entry_leaves_zero_open_children() -> None:
    # A coarse tick rounds the 0.1% edge back below the best ask, so this entry
    # rests rather than crossing.
    engine, venue, _, _, _ = build(
        spec=BIG_TICK, bids=[("1995", 10)], asks=[("2005", 10)], mark="2000"
    )
    card = card_for(BIG_TICK, size_contracts=3, target=D("2100"))
    result = await place(engine, card, BIG_TICK)
    ids = result.order_ids  # type: ignore[attr-defined]
    assert ids is not None

    entry = engine.orders[ids.entry]
    assert entry.limit_price == D("2000")
    assert entry.state == "sent"
    assert entry.filled_contracts == 0

    await engine._cancel_remainder(entry)

    assert engine.orders[ids.entry].state == "cancelled"
    assert await venue.open_orders() == []
    assert await venue.positions() == []


async def test_a_stop_that_cannot_be_placed_cancels_the_entry() -> None:
    engine, venue, _, _, _ = build()
    # A long's stop above the mark is the wrong side, so the venue refuses it.
    # The risk checks pass: they measure the stop's distance, not its direction.
    card = card_for(size_contracts=3, stop=D("2100.00"), target=None)
    submitted = await engine.submit_card(card, context_for(GOLD))
    assert submitted.accepted, submitted.rejected_reason
    await engine.approve(card.id, kind="tap")
    result = await engine.send(card.id, context_for(GOLD))

    assert result.accepted is False
    assert result.rejected_reason == "STOP_ON_WRONG_SIDE"
    entry = engine.orders[submitted.order_ids.entry]  # type: ignore[union-attr]
    assert entry.state == "rejected"
    assert await venue.positions() == []
    assert await venue.open_orders() == []


async def test_the_same_client_order_id_sent_twice_produces_one_order() -> None:
    engine, venue, _, _, _ = build()
    card = card_for(size_contracts=2)
    result = await place(engine, card)
    ids = result.order_ids  # type: ignore[attr-defined]

    before = len(venue.all_orders())
    from fortitude_engine.venues import OrderRequest

    repeat = OrderRequest(
        client_order_id=ids.entry,
        user_id=TEST_USER,
        instrument_id=GOLD.instrument_id,
        side="long",
        role="entry",
        order_type="market",
        size_contracts=2,
        leverage=D(3),
    )
    ack = await venue.place_order(repeat)
    assert ack.accepted is False
    assert ack.reason == "DUPLICATE_CLIENT_ORDER_ID"
    assert len(venue.all_orders()) == before


async def test_a_target_fill_cancels_the_stop_and_ends_the_bracket() -> None:
    engine, venue, feed, clock, _ = build()
    card = card_for(size_contracts=3)
    result = await place(engine, card)
    ids = result.order_ids  # type: ignore[attr-defined]

    clock.advance(seconds=1)
    feed.set_book(GOLD, bids=[("2100.50", 20)], asks=[("2101.00", 20)])
    feed.set_mark(GOLD, "2100.75")
    await venue.poll()
    await engine.sync()

    stop = await venue.get_order_by_client_id(ids.stop)
    target = await venue.get_order_by_client_id(ids.target)
    assert target is not None and target.state == "filled"
    assert stop is not None and stop.state == "cancelled"
    assert await venue.positions() == []


# --- the pre_send gate ------------------------------------------------------


async def test_pre_send_failing_rejects_the_order_and_leaves_nothing_behind() -> None:
    engine, venue, _, _, _ = build()
    card = card_for(size_contracts=3)
    submitted = await engine.submit_card(card, context_for(GOLD))
    await engine.approve(card.id, kind="tap")
    # The price went stale between the card and the send.
    result = await engine.send(card.id, context_for(GOLD, mark_age_seconds=45))

    assert result.accepted is False
    assert result.rejected_reason == "STALE_PRICE"
    entry = engine.orders[submitted.order_ids.entry]  # type: ignore[union-attr]
    assert entry.state == "rejected"
    assert await venue.open_orders() == []


async def test_both_phases_write_a_risk_row_and_an_audit_row() -> None:
    engine, _, _, _, audit = build()
    card = card_for(size_contracts=2)
    await place(engine, card)
    assert len(engine.phase_rows("card_build")) == 1
    assert len(engine.phase_rows("pre_send")) == 1
    assert audit.actions().count("risk.checked") == 2
    assert "card.approved" in audit.actions()
    assert audit.actions().count("order.transition") >= 4


async def test_a_blocked_card_never_mints_an_order() -> None:
    engine, _, _, _, _ = build()
    card = card_for(size_contracts=3)
    submitted = await engine.submit_card(card, context_for(GOLD, stopped=True))
    assert submitted.accepted is False
    assert submitted.rejected_reason == "STOPPED"
    assert engine.orders == {}


async def test_an_approvable_block_still_mints_and_asks_for_a_confirm() -> None:
    engine, _, _, _, _ = build()
    card = card_for(size_contracts=3)
    submitted = await engine.submit_card(card, context_for(GOLD, open_positions=3))
    assert submitted.accepted
    assert submitted.needs_confirm


async def test_a_card_cannot_be_approved_after_it_expires() -> None:
    engine, _, _, clock, _ = build()
    card = card_for(size_contracts=3)
    await engine.submit_card(card, context_for(GOLD))
    clock.advance(minutes=11)
    with pytest.raises(ValueError, match="expired"):
        await engine.approve(card.id, kind="tap")


async def test_an_unconfirmed_amber_value_blocks_approval() -> None:
    engine, _, _, _, _ = build()
    card = card_for(size_contracts=3)
    card.amber_unconfirmed = True
    await engine.submit_card(card, context_for(GOLD))
    with pytest.raises(ValueError, match="confirmed"):
        await engine.approve(card.id, kind="tap")


# --- the timers -------------------------------------------------------------


async def test_an_unfilled_entry_is_repriced_once_after_thirty_seconds() -> None:
    engine, _venue, feed, clock, _ = build(
        spec=BIG_TICK, bids=[("1995", 10)], asks=[("2005", 10)], mark="2000"
    )
    card = card_for(BIG_TICK, size_contracts=3, target=D("2100"))
    result = await place(engine, card, BIG_TICK)
    first = result.order_ids.entry  # type: ignore[union-attr]
    assert engine.orders[first].filled_contracts == 0

    clock.advance(seconds=30)
    feed.set_book(BIG_TICK, bids=[("1985", 10)], asks=[("1995", 10)], at=clock.utc_now())
    feed.set_mark(BIG_TICK, "1990", at=clock.utc_now())
    await engine.tick()

    assert engine.orders[first].state == "cancelled"
    assert engine.orders[first].state_reason == "REPRICED"
    bracket = next(iter(engine.brackets.values()))
    assert bracket.entry_client_order_id != first
    assert first in bracket.superseded_entries
    fresh = engine.orders[bracket.entry_client_order_id]
    assert fresh.reprice_count == 1
    assert fresh.state == "sent"
    # Priced from the new best price, not the old one.
    assert fresh.limit_price == D("1990")


async def test_the_remainder_is_cancelled_thirty_seconds_after_the_reprice() -> None:
    engine, venue, feed, clock, _ = build(
        spec=BIG_TICK, bids=[("1995", 10)], asks=[("2005", 10)], mark="2000"
    )
    card = card_for(BIG_TICK, size_contracts=3, target=D("2100"))
    await place(engine, card, BIG_TICK)

    clock.advance(seconds=30)
    feed.set_book(BIG_TICK, bids=[("1995", 10)], asks=[("2005", 10)], at=clock.utc_now())
    feed.set_mark(BIG_TICK, "2000", at=clock.utc_now())
    await engine.tick()

    clock.advance(seconds=30)
    await engine.tick()

    bracket = next(iter(engine.brackets.values()))
    assert engine.orders[bracket.entry_client_order_id].state == "cancelled"
    assert await venue.open_orders() == []


async def test_a_partly_filled_entry_is_not_repriced_and_is_cancelled_at_sixty() -> None:
    engine, venue, _feed, clock, _ = build(asks=[("2000.50", 5)])
    card = card_for(size_contracts=8, max_loss_paise=Paise(50_000))
    result = await place(engine, card)
    ids = result.order_ids  # type: ignore[attr-defined]
    assert engine.orders[ids.entry].filled_contracts == 5

    clock.advance(seconds=30)
    await engine.tick()
    assert engine.orders[ids.entry].reprice_count == 0
    assert engine.orders[ids.entry].state == "partly_filled"

    clock.advance(seconds=30)
    await engine.tick()
    assert engine.orders[ids.entry].state == "cancelled"
    # The stop still covers what filled: the position stays protected.
    stop = await venue.get_order_by_client_id(ids.stop)
    assert stop is not None and stop.is_open
    assert stop.size_contracts == 5


# --- restart ----------------------------------------------------------------


async def test_no_new_entry_is_sent_before_the_first_reconcile() -> None:
    engine, _, _, _, _ = build()
    engine.boot_reconciled = False
    card = card_for(size_contracts=2)
    await engine.submit_card(card, context_for(GOLD))
    await engine.approve(card.id, kind="tap")
    result = await engine.send(card.id, context_for(GOLD))
    assert result.rejected_reason == "BOOT_RECONCILE"


async def test_a_restart_adopts_the_order_the_venue_already_has() -> None:
    engine, venue, _, _, _ = build()
    card = card_for(size_contracts=2)
    result = await place(engine, card)
    ids = result.order_ids  # type: ignore[attr-defined]

    # A second engine, as if the process had been killed and restarted.
    reborn = OrderEngine(
        user_id=TEST_USER,
        venue=venue,
        clock=engine.clock,
        sequencer=InMemorySequencer(),
        specs={GOLD.instrument_id: GOLD},
        audit=RecordingAudit(),
    )
    reborn.cards = engine.cards
    reborn.orders = {cid: record for cid, record in engine.orders.items()}
    reborn.brackets = engine.brackets
    # Pretend the state write never landed: the entry still looks `approved`.
    reborn.orders[ids.entry].state = "approved"

    adopted = await reborn.adopt()
    assert ids.entry in adopted
    assert reborn.orders[ids.entry].state == "protected"
    assert reborn.boot_reconciled is True
    assert len([o for o in venue.all_orders() if o.client_order_id == ids.entry]) == 1


async def test_an_order_the_venue_never_saw_is_cancelled_not_resent() -> None:
    engine, _venue, _, _, _ = build()
    card = card_for(size_contracts=2)
    submitted = await engine.submit_card(card, context_for(GOLD))
    await engine.approve(card.id, kind="tap")
    entry_id = submitted.order_ids.entry  # type: ignore[union-attr]

    adopted = await engine.adopt()
    assert entry_id not in adopted
    assert engine.orders[entry_id].state == "cancelled"
    assert engine.orders[entry_id].state_reason == "NEVER_REACHED_VENUE"


# --- latency ----------------------------------------------------------------


async def test_approval_to_ack_is_well_under_a_second_over_two_hundred_orders() -> None:
    import time

    engine, venue, feed, clock, _ = build(balance_paise=500_000_000)
    samples: list[float] = []  # allow-float: wall-clock measurements, not money
    for index in range(200):
        clock.advance(seconds=1)
        feed.set_book(
            GOLD,
            bids=[("2000.00", 50)],
            asks=[("2000.50", 50)],
            at=clock.utc_now(),
        )
        feed.set_mark(GOLD, "2000.25", at=clock.utc_now())
        card = card_for(size_contracts=1, target=None)
        card.expires_at = clock.utc_now() + timedelta(minutes=10)
        await engine.submit_card(card, context_for(GOLD, now=clock.utc_now()))
        await engine.approve(card.id, kind="tap", at=clock.utc_now())
        started = time.perf_counter()
        await engine.send(card.id, context_for(GOLD, now=clock.utc_now()))
        samples.append(time.perf_counter() - started)
        # Close the position so the counts do not block the next one.
        for bracket in list(engine.brackets.values()):
            if bracket.status == "stop_confirmed":
                await venue.cancel_order(bracket.stop_client_order_id)
                bracket.status = "closed"
        for instrument in list(venue._positions):
            venue._close_at_mark(instrument)
        assert index >= 0
    # The spec's bar is a p95 of one second, and this used to assert on the
    # worst of the 200 instead. On a shared machine the worst sample measures
    # the OS, not the engine: one scheduler stall during a loaded `make check`
    # read 4.66s here and failed a run in which nothing had regressed.
    #
    # p95 keeps the regression guard - a change that made sending slow would
    # move it - while a single stall no longer decides the build.
    ordered = sorted(samples)  # allow-float: wall-clock, not money
    p95 = ordered[int(len(ordered) * 0.95)]
    assert p95 < 1.0, (  # allow-float: the spec's bar, in seconds
        f"p95 approval-to-ack was {p95:.3f}s over {len(samples)} orders "
        f"(worst {ordered[-1]:.3f}s, median {ordered[len(ordered) // 2]:.3f}s)"
    )
