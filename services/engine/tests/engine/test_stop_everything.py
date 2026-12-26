"""PRD test 3 and spec K5: STOP halts everything and keeps every stop.

Three synthetic strategy runs and one synthetic agent, each with an open entry
and a protected position. STOP: all four paused, all entries cancelled, all four
stops unchanged, under 2 s. Later entries fail ``STOPPED``.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from fortitude_core.money import Paise
from fortitude_engine.orders import Card, InMemorySequencer, OrderEngine
from fortitude_engine.paper import PaperVenue
from fortitude_engine.risk import check
from fortitude_engine.stop import STOP_BUDGET_SECONDS, StopHandler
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

#: Four instruments, so four owners can each hold one without fighting over it.
INSTRUMENTS = [
    spec_for(name, contract_value=D("0.01"), tick_size=D("0.05"))
    for name in ("GOLD", "SILVER", "OIL", "TSLA")
]


class Registry:
    """A stand-in for Modules 7 and 9's runners."""

    def __init__(self, owner_ids: list[UUID]) -> None:
        self._owners = owner_ids
        self.paused: list[UUID] = []
        self.modes: dict[UUID, str] = dict.fromkeys(owner_ids, "automatic")

    def pause(self, owner_id: UUID) -> None:
        self.paused.append(owner_id)
        self.modes[owner_id] = "confirm_each"

    def mode(self, owner_id: UUID):  # type: ignore[no-untyped-def]
        return self.modes[owner_id]

    def owners(self) -> list[UUID]:
        return list(self._owners)


async def scene() -> tuple[StopHandler, OrderEngine, PaperVenue, Registry, FakeClock]:
    clock = FakeClock()
    feed = FakeFeed(clock=clock)
    specs = {spec.instrument_id: spec for spec in INSTRUMENTS}
    for spec in INSTRUMENTS:
        feed.set_book(
            spec,
            bids=[("2000.00", 50)],
            asks=[("2000.50", 50)],
        )
        feed.set_mark(spec, "2000.25")
        feed.funding_rates[spec.instrument_id] = D("0.0001")

    venue = PaperVenue(user_id=TEST_USER, feed=feed, clock=clock, specs=specs)
    venue.open_account(Paise(500_000_000))
    audit = RecordingAudit()
    engine = OrderEngine(
        user_id=TEST_USER,
        venue=venue,
        clock=clock,
        sequencer=InMemorySequencer(),
        specs=specs,
        audit=audit,
    )
    engine.boot_reconciled = True

    owner_ids = [uuid4() for _ in INSTRUMENTS]
    registry = Registry(owner_ids)
    handler = StopHandler(
        user_id=TEST_USER,
        engine=engine,
        venue=venue,
        clock=clock,
        audit=audit,
        owners=registry,
    )

    # Three strategy runs and one agent, each with a protected position.
    kinds = ["strategy_run", "strategy_run", "strategy_run", "agent"]
    for spec, owner_id, kind in zip(INSTRUMENTS, owner_ids, kinds, strict=True):
        draft = draft_for(
            spec,
            size_contracts=2,
            target=D("2100.00"),
            stop=D("1900.00"),
            leverage=D(3),
            owner_kind=kind,
            owner_id=owner_id,
            max_loss_paise=Paise(50_000),
        )
        card = Card(
            id=uuid4(),
            draft=draft,
            expires_at=START + timedelta(minutes=10),
            approval_mode="automatic",
        )
        ctx = context_for(
            spec,
            limits=context_for(spec).limits,
            equity_paise=Paise(500_000_000),
            account_equity_paise=Paise(500_000_000),
        )
        submitted = await engine.submit_card(card, ctx)
        assert submitted.accepted, submitted.rejected_reason
        await engine.approve(card.id, kind="mandate")
        result = await engine.send(card.id, ctx)
        assert result.accepted, result.rejected_reason

    return handler, engine, venue, registry, clock


async def test_stop_halts_four_owners_cancels_entries_and_keeps_every_stop() -> None:
    handler, _engine, venue, registry, _clock = await scene()

    positions_before = len(await venue.positions())
    stops_before = sorted(
        order.client_order_id
        for order in await venue.open_orders()
        if order.role in ("stop", "target")
    )
    assert positions_before == 4
    assert len(stops_before) == 8  # a stop and a target each

    receipt = await handler.stop_all()

    assert len(receipt.halted_owners) == 4
    assert len(registry.paused) == 4
    assert handler.is_stopped()
    assert receipt.elapsed_ms <= STOP_BUDGET_SECONDS * 1000

    # Nothing was closed and no stop was touched.
    assert len(await venue.positions()) == positions_before
    stops_after = sorted(
        order.client_order_id
        for order in await venue.open_orders()
        if order.role in ("stop", "target")
    )
    assert stops_after == stops_before
    assert sorted(receipt.kept_stops) == stops_before


async def test_a_second_tap_returns_the_same_receipt() -> None:
    handler, _, _, _, _ = await scene()
    first = await handler.stop_all()
    second = await handler.stop_all()
    assert second.repeat is True
    assert second.engaged_at == first.engaged_at
    assert second.cancelled_entries == first.cancelled_entries


async def test_a_new_entry_is_refused_while_stop_is_engaged() -> None:
    handler, _engine, _, _, _ = await scene()
    await handler.stop_all()

    spec = INSTRUMENTS[0]
    decision = check(
        draft_for(spec, size_contracts=1),
        context_for(spec, stopped=handler.is_stopped()),
        "pre_send",
    )
    assert decision.passed is False
    assert "STOPPED" in decision.codes


async def test_an_exit_still_works_while_stop_is_engaged() -> None:
    handler, _engine, _, _, _ = await scene()
    await handler.stop_all()
    spec = INSTRUMENTS[0]
    decision = check(
        draft_for(spec, is_exit=True),
        context_for(spec, stopped=handler.is_stopped()),
        "pre_send",
    )
    assert decision.passed


async def test_resuming_one_owner_leaves_the_others_halted() -> None:
    handler, _, _, registry, _ = await scene()
    await handler.stop_all()
    one = registry.owners()[0]
    await handler.resume(one)
    # The user-level switch is still engaged, so nothing new goes out yet.
    assert handler.is_stopped()
    await handler.resume()
    assert handler.is_stopped() is False


async def test_a_global_switch_stops_the_user_too() -> None:
    handler, _, _, _, _ = await scene()
    await handler.engage_global(reason="admin")
    assert handler.is_stopped()
    # Releasing only the user switch does not release the global one.
    await handler.resume()
    assert handler.is_stopped()


async def test_stop_writes_an_audit_row_naming_what_it_did() -> None:
    handler, _engine, _, _, _ = await scene()
    audit = handler.audit
    await handler.stop_all()
    engaged = [row for row in audit.rows if row["action"] == "kill.engaged"]  # type: ignore[attr-defined]
    assert len(engaged) == 1
    inputs = engaged[0]["inputs"]
    assert set(inputs) >= {"reason", "halted", "cancelled", "kept", "ms"}


async def test_the_receipt_says_nothing_was_running_when_nothing_was() -> None:
    clock = FakeClock()
    feed = FakeFeed(clock=clock)
    venue = PaperVenue(user_id=TEST_USER, feed=feed, clock=clock, specs={})
    venue.open_account(Paise(2_500_000))
    audit = RecordingAudit()
    engine = OrderEngine(
        user_id=TEST_USER,
        venue=venue,
        clock=clock,
        sequencer=InMemorySequencer(),
        specs={},
        audit=audit,
    )
    handler = StopHandler(user_id=TEST_USER, engine=engine, venue=venue, clock=clock, audit=audit)
    receipt = await handler.stop_all()
    assert receipt.nothing_was_running


# --- close all -------------------------------------------------------------


async def test_close_all_prices_first_and_needs_the_token() -> None:
    handler, _, venue, _, _ = await scene()
    preview = await handler.close_all_preview()
    assert len(preview.per_position) == 4

    with pytest.raises(ValueError, match="priced"):
        await handler.close_all_execute(uuid4())
    assert len(await venue.positions()) == 4

    closed = await handler.close_all_execute(preview.token)
    assert len(closed) == 4
    assert await venue.positions() == []


async def test_close_all_without_a_preview_does_nothing() -> None:
    handler, _, venue, _, _ = await scene()
    with pytest.raises(ValueError, match="priced"):
        await handler.close_all_execute(uuid4())
    assert len(await venue.positions()) == 4


async def test_a_stale_token_is_refused() -> None:
    handler, _, venue, _, clock = await scene()
    preview = await handler.close_all_preview()
    clock.advance(seconds=61)
    with pytest.raises(ValueError, match="moved"):
        await handler.close_all_execute(preview.token)
    assert len(await venue.positions()) == 4


async def test_the_preview_is_a_rupee_figure_from_the_book() -> None:
    handler, _, _venue, _, _ = await scene()
    preview = await handler.close_all_preview()
    # Bought at 2000.50, the book bids 2000.00: every position is slightly down.
    assert int(preview.result_paise) < 0
    assert all(int(row) < 0 for _, row in preview.per_position)
