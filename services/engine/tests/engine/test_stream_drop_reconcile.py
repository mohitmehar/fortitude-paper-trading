"""PRD tests 4 and 5, and spec O4: reconciliation and the unprotected sweep.

Drop the event stream during a fill and the stop is still confirmed. Delete the
stop at the venue and it is re-placed once; delete it again and the owner is
paused. Make the stop unplaceable and the position is closed inside 30 seconds.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from fortitude_core.money import Paise
from fortitude_engine.orders import Card, InMemorySequencer, OrderEngine
from fortitude_engine.paper import PaperVenue
from fortitude_engine.reconcile import (
    RECONCILE_INTERVAL_SECONDS,
    UNPROTECTED_GRACE_SECONDS,
    Reconciler,
)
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
OWNER = uuid4()


class Registry:
    def __init__(self) -> None:
        self.paused: list[UUID] = []

    def pause(self, owner_id: UUID) -> None:
        self.paused.append(owner_id)

    def mode(self, owner_id: UUID):  # type: ignore[no-untyped-def]
        return "confirm_each"

    def owners(self) -> list[UUID]:
        return [OWNER]


async def scene(
    *, place: bool = True
) -> tuple[Reconciler, OrderEngine, PaperVenue, FakeFeed, FakeClock, Registry, RecordingAudit]:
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
    registry = Registry()
    reconciler = Reconciler(
        user_id=TEST_USER,
        engine=engine,
        venue=venue,
        clock=clock,
        audit=audit,
        owners=registry,
    )

    if place:
        draft = draft_for(
            GOLD,
            size_contracts=2,
            stop=D("1900.00"),
            target=D("2100.00"),
            leverage=D(3),
            owner_kind="strategy_run",
            owner_id=OWNER,
            max_loss_paise=Paise(50_000),
        )
        card = Card(id=uuid4(), draft=draft, expires_at=START + timedelta(minutes=10))
        ctx = context_for(
            GOLD, equity_paise=Paise(50_000_000), account_equity_paise=Paise(50_000_000)
        )
        await engine.submit_card(card, ctx)
        await engine.approve(card.id, kind="tap")
        result = await engine.send(card.id, ctx)
        assert result.accepted, result.rejected_reason

    return reconciler, engine, venue, feed, clock, registry, audit


def test_the_interval_and_the_grace_are_the_numbers_the_spec_names() -> None:
    assert RECONCILE_INTERVAL_SECONDS == 10
    assert UNPROTECTED_GRACE_SECONDS == 30


# --- the happy path -------------------------------------------------------


async def test_a_clean_reconcile_finds_nothing_and_clears_boot_mode() -> None:
    reconciler, engine, _, _, _, _, _ = await scene()
    engine.boot_reconciled = False
    run = await reconciler.run_once()
    assert run.drifts == []
    assert run.fixed is False
    assert engine.boot_reconciled is True


# --- a dropped stream ----------------------------------------------------


async def test_a_dropped_fill_event_is_found_and_the_stop_confirmed() -> None:
    reconciler, engine, venue, _, _, _, _ = await scene(place=False)
    # Place the bracket, then pretend the fill event never arrived: roll our
    # own rows back to "sent, nothing filled".
    draft = draft_for(
        GOLD,
        size_contracts=2,
        stop=D("1900.00"),
        target=D("2100.00"),
        leverage=D(3),
        max_loss_paise=Paise(50_000),
    )
    card = Card(id=uuid4(), draft=draft, expires_at=START + timedelta(minutes=10))
    ctx = context_for(GOLD, equity_paise=Paise(50_000_000), account_equity_paise=Paise(50_000_000))
    await engine.submit_card(card, ctx)
    await engine.approve(card.id, kind="tap")
    result = await engine.send(card.id, ctx)
    entry_id = result.order_ids.entry  # type: ignore[union-attr]

    entry = engine.orders[entry_id]
    entry.state = "sent"
    entry.filled_contracts = 0
    bracket = engine.brackets[entry.bracket_id]
    bracket.status = "resting"
    bracket.stop_confirmed_at = None
    venue.drain_events()  # the stream is gone

    run = await reconciler.run_once()

    assert any(drift.kind == "MISSED_FILL" for drift in run.drifts)
    assert engine.orders[entry_id].state == "protected"
    assert engine.brackets[entry.bracket_id].status == "stop_confirmed"


# --- a stop deleted at the venue ----------------------------------------


async def test_a_stop_deleted_by_hand_is_replaced_once_and_alerted() -> None:
    reconciler, engine, venue, _, clock, _, audit = await scene()
    bracket = next(iter(engine.brackets.values()))
    await venue.cancel_order(bracket.stop_client_order_id)
    await engine.sync()
    assert bracket.status == "stop_missing"

    clock.advance(seconds=RECONCILE_INTERVAL_SECONDS)
    run = await reconciler.run_once()

    assert len(run.stops_replaced) == 1
    assert bracket.stop_replaced_count == 1
    assert bracket.stop_client_order_id == run.stops_replaced[0]
    assert any(alert["kind"] == "stop.replaced" for alert in run.alerts)
    assert "stop.replaced" in audit.actions()

    replaced = await venue.get_order_by_client_id(bracket.stop_client_order_id)
    assert replaced is not None and replaced.is_open
    assert replaced.size_contracts == 2
    assert await venue.positions() != []


async def test_a_second_deletion_pauses_the_owner_and_then_closes() -> None:
    reconciler, engine, venue, _, clock, registry, _ = await scene()
    bracket = next(iter(engine.brackets.values()))

    await venue.cancel_order(bracket.stop_client_order_id)
    await engine.sync()
    clock.advance(seconds=RECONCILE_INTERVAL_SECONDS)
    await reconciler.run_once()

    # He deletes it again.
    await venue.cancel_order(bracket.stop_client_order_id)
    await engine.sync()
    clock.advance(seconds=RECONCILE_INTERVAL_SECONDS)
    run = await reconciler.run_once()

    assert OWNER in registry.paused
    assert any(alert["kind"] == "stop.missing" for alert in run.alerts)
    # Still unprotected 30 s later: R5 wins and the position is closed.
    clock.advance(seconds=UNPROTECTED_GRACE_SECONDS)
    final = await reconciler.run_once()
    assert final.positions_closed
    assert await venue.positions() == []


async def test_an_unplaceable_stop_closes_the_position_inside_thirty_seconds() -> None:
    reconciler, engine, venue, _feed, clock, _, audit = await scene()
    bracket = next(iter(engine.brackets.values()))
    entry = engine.orders[bracket.entry_client_order_id]
    card = engine.cards[entry.trade_card_id]

    await venue.cancel_order(bracket.stop_client_order_id)
    await engine.sync()
    # The card's stop is gone, so there is no price the protector can use.
    object.__setattr__(card.draft, "stop", None)

    clock.advance(seconds=RECONCILE_INTERVAL_SECONDS)
    run = await reconciler.run_once()

    assert run.positions_closed
    assert await venue.positions() == []
    assert any(alert["kind"] == "position.force_closed_unprotected" for alert in run.alerts)
    assert "position.closed" in audit.actions()


async def test_the_grace_is_honoured_before_a_close() -> None:
    reconciler, engine, venue, _feed, clock, _, _ = await scene()
    bracket = next(iter(engine.brackets.values()))
    await venue.cancel_order(bracket.stop_client_order_id)
    await engine.sync()

    # A stop on the wrong side of the mark cannot be placed, but the grace has
    # not run out, so nothing is closed yet.
    entry = engine.orders[bracket.entry_client_order_id]
    card = engine.cards[entry.trade_card_id]
    object.__setattr__(card.draft, "stop", D("2500.00"))

    run = await reconciler.run_once()
    assert run.positions_closed == []
    assert await venue.positions() != []

    clock.advance(seconds=UNPROTECTED_GRACE_SECONDS)
    later = await reconciler.run_once()
    assert later.positions_closed
    assert await venue.positions() == []


# --- drifts --------------------------------------------------------------


async def test_a_position_we_never_opened_is_reported_as_foreign() -> None:
    reconciler, _engine, venue, _feed, _clock, _, _ = await scene(place=False)
    from fortitude_engine.venues import OrderRequest

    await venue.place_order(
        OrderRequest(
            client_order_id="FT-9999-0001",
            user_id=TEST_USER,
            instrument_id=GOLD.instrument_id,
            side="long",
            role="entry",
            order_type="market",
            size_contracts=2,
            leverage=D(3),
        )
    )
    run = await reconciler.run_once()
    assert any(drift.kind == "FOREIGN_POSITION" for drift in run.drifts)


async def test_an_order_the_venue_has_and_we_do_not_is_an_unknown_order() -> None:
    reconciler, _engine, venue, _feed, _clock, _, _ = await scene(place=False)
    from fortitude_engine.venues import OrderRequest

    # A resting order nothing in the engine knows about.
    await venue.place_order(
        OrderRequest(
            client_order_id="FT-9999-0002",
            user_id=TEST_USER,
            instrument_id=GOLD.instrument_id,
            side="long",
            role="entry",
            order_type="limit",
            size_contracts=1,
            leverage=D(3),
            limit_price=D("1900.00"),
        )
    )
    run = await reconciler.run_once()
    assert any(drift.kind == "UNKNOWN_ORDER" for drift in run.drifts)


async def test_a_reconcile_is_recorded_for_every_run() -> None:
    reconciler, _, _, _, clock, _, _ = await scene()
    for _ in range(3):
        clock.advance(seconds=RECONCILE_INTERVAL_SECONDS)
        await reconciler.run_once()
    assert len(reconciler.runs) == 3
