# ruff: noqa: E501
"""A3: event slots, the event card, proposals as cards, and the rupee impact."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from fortitude_agent.domain import Position
from fortitude_agent.scenario import AGENT, NOW, good_reply, make, nothing_reply, reply_of
from fortitude_agent.scheduler import event_slots


def _slots(sc):  # type: ignore[no-untyped-def]
    return event_slots(AGENT, sc.event, sc.cfg)


def test_seeded_fomc_gets_slots_at_t24_and_t2() -> None:
    sc = make()
    slots = _slots(sc)
    assert [s.kind for s in slots] == ["event_24h", "event_2h"]
    assert slots[0].run_at == sc.event.ts - timedelta(hours=24)
    assert slots[1].run_at == sc.event.ts - timedelta(hours=2)


async def test_event_card_and_proposal_become_a_proposed_trade_card() -> None:
    sc = make(replies=[reply_of(good_reply())])
    result = await sc.runner.run_event_slot(sc.agent, _slots(sc)[0])
    assert result is not None
    assert result.outcome == "proposed"
    row = sc.cards.rows[result.card_id or ""]
    assert row["status"] == "proposed"
    assert row["source_kind"] == "agent"
    assert row["owner_kind"] == "agent"
    # Every number is code's: 2% of Rs 40,000 = Rs 800 over a Rs 3.52 stop loss per contract.
    assert row["body"]["size"] == 227
    assert row["max_loss_paise"] <= 80_000
    assert row["max_loss_paise"] % 100 == 0
    assert row["body"]["leverage"] == "5.0"
    assert row["body"]["wrong_if"].startswith("Wrong if: Gold closes below 4050")
    assert "thesis" in row["body"]["ai_filled"]
    assert "agent.event_card_created" in sc.events.names()
    assert "agent.proposed" in sc.events.names()


async def test_impact_rupees_come_from_code_not_model_text() -> None:
    held = Position(
        "XAUTUSD",
        "long",
        100,
        Decimal("4000"),
        Decimal("4100"),
        Decimal("3960"),
        "agent",
        Decimal("0.088"),
    )
    sc = make(replies=[reply_of(nothing_reply())], positions=[held])
    result = await sc.runner.run_event_slot(sc.agent, _slots(sc)[0])
    assert result is not None and result.event_card is not None
    impacts = {(i["instrument"], i["scenario"]): i for i in result.event_card["position_impacts"]}
    notional = held.notional_paise  # 100 x 4100 x 0.088 = Rs 36,080
    assert notional == 3_608_000
    # Typical rise = median of +1.2, +2.0, +0.6, +1.8 percent = 1.5 percent of notional.
    assert impacts[("XAUTUSD", "rise")]["typical_paise"] == 54_120
    assert impacts[("XAUTUSD", "rise")]["worst_paise"] == 72_160  # 2.0 percent
    # Falls: 0.8, 1.5, 1.0, 0.4 -> median 0.9 percent; worst 1.5 percent. A loss, rounded away from zero.
    assert impacts[("XAUTUSD", "fall")]["typical_paise"] == -32_472
    assert impacts[("XAUTUSD", "fall")]["worst_paise"] == -54_120


async def test_nothing_is_a_valid_answer() -> None:
    sc = make(replies=[reply_of(nothing_reply())])
    result = await sc.runner.run_event_slot(sc.agent, _slots(sc)[0])
    assert result is not None and result.outcome == "noop"
    assert not sc.cards.rows
    assert [a.reason_code for a in sc.runs.actions] == ["nothing_to_do"]


async def test_model_failure_abstains_and_card_shows_code_facts_only() -> None:
    from fortitude_agent.transport import TransportError

    sc = make(replies=[TransportError("boom")])
    result = await sc.runner.run_event_slot(sc.agent, _slots(sc)[0])
    assert result is not None and result.outcome == "error"
    assert result.event_card is not None and result.event_card["outcomes"] == []
    assert not sc.cards.rows


async def test_schema_failure_is_not_shown() -> None:
    bad = good_reply()
    bad["proposal"]["leverage"] = 10  # a field the model has no business sending
    sc = make(replies=[reply_of(bad)])
    result = await sc.runner.run_event_slot(sc.agent, _slots(sc)[0])
    assert result is not None and result.outcome == "abstained"
    assert result.event_card is not None and result.event_card["outcomes"] == []
    assert not sc.cards.rows
    assert sc.recorder.calls[-1].outcome == "invalid"


async def test_outcome_text_with_a_direction_or_price_is_held_back() -> None:
    bad = good_reply()
    bad["outcomes"][0]["description"] = "Gold will rally to $4,500 with 80% probability."
    sc = make(replies=[reply_of(bad)])
    result = await sc.runner.run_event_slot(sc.agent, _slots(sc)[0])
    assert result is not None and result.event_card is not None
    assert result.event_card["outcomes"] == []
    assert not sc.cards.rows


async def test_quiet_hours_card_is_written_not_pushed() -> None:
    sc = make(replies=[reply_of(nothing_reply())])
    sc.clock.at = NOW.replace(hour=18, minute=30)  # 00:00 IST
    result = await sc.runner.run_event_slot(sc.agent, _slots(sc)[0])
    assert result is not None and result.event_card is not None
    assert result.event_card["pushed"] is False
    shown = datetime.fromisoformat(result.event_card["show_at"])
    assert shown == datetime(2026, 11, 11, 1, 30, tzinfo=UTC)  # 07:00 IST


async def test_restart_does_not_duplicate_a_slot() -> None:
    sc = make(replies=[reply_of(nothing_reply()), reply_of(nothing_reply())])
    slot = _slots(sc)[0]
    assert await sc.runner.run_event_slot(sc.agent, slot) is not None
    assert await sc.runner.run_event_slot(sc.agent, slot) is None
    assert len(sc.transport.seen) == 1


async def test_moved_event_marks_card_outdated() -> None:
    sc = make(replies=[reply_of(nothing_reply())])
    slot = _slots(sc)[0]
    from dataclasses import replace

    sc.world.events[sc.event.id] = replace(sc.event, ts=sc.event.ts + timedelta(hours=3))
    result = await sc.runner.run_event_slot(sc.agent, slot)
    assert result is not None and result.reason_code == "event_moved"
    assert not sc.transport.seen


async def test_unsigned_agent_never_creates_a_proposal() -> None:
    from dataclasses import replace

    sc = make(replies=[reply_of(good_reply())])
    sc.agent.mandate = replace(sc.agent.mandate, status="draft", signed_at=None, signed_via=None)  # type: ignore[arg-type]
    result = await sc.runner.run_event_slot(sc.agent, _slots(sc)[0])
    assert result is not None and result.outcome == "noop"
    assert not sc.cards.rows and not sc.transport.seen


async def test_no_new_stock_entries_while_us_market_shut() -> None:
    sc = make(
        replies=[
            reply_of(
                good_reply(
                    instrument="SLVONUSD",
                    stop_distance="1.5",
                    invalidation={"kind": "price_cross", "level": "50", "direction": "below"},
                )
            )
        ]
    )
    sc.market.us_open = False
    result = await sc.runner.run_event_slot(sc.agent, _slots(sc)[0])
    assert result is not None
    assert [a.reason_code for a in sc.runs.actions if a.kind == "rejected"] == ["us_market_shut"]
    assert not sc.cards.rows


@pytest.mark.parametrize("approval", ["confirm_each"])
async def test_new_agent_cards_are_confirm_each(approval: str) -> None:
    sc = make(replies=[reply_of(good_reply())])
    result = await sc.runner.run_event_slot(sc.agent, _slots(sc)[0])
    assert result is not None and result.card_id is not None
    assert sc.cards.rows[result.card_id]["body"]["approval_mode"] == approval


async def test_the_event_card_keeps_each_wallet_figure_with_its_source_and_time() -> None:
    from fortitude_agent.domain import WalletFigure

    sc = make(replies=[reply_of(nothing_reply())])
    seen = NOW - timedelta(minutes=10)
    fresh = WalletFigure(
        "transfers", "12 transfers over US$5m; 2x the 7-day average", "public chain records", seen
    )
    stale = WalletFigure("positioning", "STALE-LINE", "exchange figures", NOW - timedelta(hours=3))
    sc.world.wallet = [fresh, stale]
    result = await sc.runner.run_event_slot(sc.agent, _slots(sc)[0])
    assert result is not None and result.event_card is not None
    # A7: a figure is shown with where it came from and when, and a stale one is
    # left off the card just as it is left out of the prompt.
    assert result.event_card["wallet"] == [
        {
            "line": "12 transfers over US$5m; 2x the 7-day average",
            "source": "public chain records",
            "observed_at": seen.isoformat(),
        }
    ]
