"""A3 re-checks: the model is called only when code says a trigger fired; invalidation; hedges."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

from fortitude_agent.approval import ApprovalState
from fortitude_agent.config import AgentConfig
from fortitude_agent.domain import Position
from fortitude_agent.scenario import (
    NOW,
    default_body,
    good_reply,
    make,
    nothing_reply,
    reply_of,
    signed_mandate,
)
from fortitude_agent.scheduler import event_slots

NOTHING = {"action": "nothing"}


async def test_96_quiet_checks_make_zero_model_calls() -> None:
    sc = make()
    for _ in range(96):
        await sc.runner.run_recheck(sc.agent)
        sc.clock.advance(minutes=15)
    assert len(sc.runs.runs) == 96
    assert not sc.transport.seen and not sc.recorder.calls
    assert sum(1 for a in sc.runs.actions if a.reason_code == "no_action") == 96


async def test_a_one_percent_move_in_15_minutes_makes_exactly_one_call() -> None:
    sc = make(replies=[reply_of(NOTHING), reply_of(NOTHING)])
    sc.market.before["XAUTUSD"] = Decimal("4100") / Decimal("1.01")
    for _ in range(4):  # the move persists for an hour
        await sc.runner.run_recheck(sc.agent)
        sc.clock.advance(minutes=15)
    assert len(sc.transport.seen) == 1


async def test_daily_call_cap_and_instrument_gap_hold() -> None:
    cfg = AgentConfig(anthropic_api_key="k", instrument_gap_minutes=0)
    sc = make(replies=[reply_of(NOTHING) for _ in range(10)], cfg=cfg)
    for i in range(10):
        sc.market.prices["XAUTUSD"] = Decimal("4100") + i  # new facts each time
        sc.market.before["XAUTUSD"] = sc.market.prices["XAUTUSD"] / Decimal("1.01")
        await sc.runner.run_recheck(sc.agent)
        sc.clock.advance(minutes=15)
    assert len(sc.transport.seen) == 6
    assert any(a.reason_code == "daily_call_cap" for a in sc.runs.actions)

    # And the 60-minute per-instrument gap, with the default config.
    sc2 = make(replies=[reply_of(NOTHING) for _ in range(5)])
    calls = 0
    for i in range(8):  # two hours
        sc2.market.prices["XAUTUSD"] = Decimal("4100") + i
        sc2.market.before["XAUTUSD"] = sc2.market.prices["XAUTUSD"] / Decimal("1.01")
        await sc2.runner.run_recheck(sc2.agent)
        calls = len(sc2.transport.seen)
        sc2.clock.advance(minutes=15)
    assert calls == 2  # minute 0 and minute 60


async def test_a_stale_price_blocks_the_call() -> None:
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
    sc = make(positions=[held])
    sc.market.ages["XAUTUSD"] = 45
    sc.market.before["XAUTUSD"] = Decimal("4000")
    result = await sc.runner.run_recheck(sc.agent)
    assert result is not None and result.reason_code == "stale_price"
    assert not sc.transport.seen


async def test_restart_does_not_duplicate_a_recheck_slot() -> None:
    sc = make()
    assert await sc.runner.run_recheck(sc.agent) is not None
    assert await sc.runner.run_recheck(sc.agent) is None


async def test_unchanged_facts_skip_the_call() -> None:
    sc = make(
        replies=[reply_of(NOTHING), reply_of(NOTHING)],
        cfg=AgentConfig(anthropic_api_key="k", instrument_gap_minutes=0),
    )
    sc.market.before["XAUTUSD"] = Decimal("4000")
    await sc.runner.run_recheck(sc.agent)
    sc.clock.advance(minutes=15)
    await sc.runner.run_recheck(sc.agent)
    assert len(sc.transport.seen) == 1


async def _propose(sc):  # type: ignore[no-untyped-def]
    result = await sc.runner.run_event_slot(sc.agent, event_slots("agent-1", sc.event, sc.cfg)[0])
    assert result is not None and result.card_id is not None
    return result.card_id


async def test_invalidation_withdraws_a_pending_card_within_one_cycle() -> None:
    sc = make(replies=[reply_of(good_reply())])
    card_id = await _propose(sc)
    sc.clock.advance(minutes=15)
    sc.market.prices["XAUTUSD"] = Decimal("4040")  # closed below 4050
    sc.market.before["XAUTUSD"] = Decimal("4040")
    await sc.runner.run_recheck(sc.agent)
    assert sc.cards.withdrawn[card_id] == "invalidated"
    assert any("Withdrawn: Gold price closed below 4050" in a.reason_text for a in sc.runs.actions)
    assert "agent.proposal_withdrawn" in sc.events.names()


async def test_invalidation_after_a_fill_proposes_a_close_and_leaves_stops_alone() -> None:
    sc = make(replies=[reply_of(good_reply())])
    card_id = await _propose(sc)
    sc.cards.status_override[card_id] = "sent"
    sc.account.held.append(
        Position(
            "XAUTUSD",
            "long",
            227,
            Decimal("4100"),
            Decimal("4040"),
            Decimal("4060"),
            "agent",
            Decimal("0.088"),
        )
    )
    sc.clock.advance(minutes=15)
    sc.market.prices["XAUTUSD"] = Decimal("4040")
    sc.market.before["XAUTUSD"] = Decimal("4040")
    await sc.runner.run_recheck(sc.agent)
    close = [r for r in sc.cards.rows.values() if r["body"]["kind"] == "close"]
    assert len(close) == 1
    assert close[0]["side"] == "short" and close[0]["body"]["reduce_only"] is True
    assert close[0]["status"] == "proposed" and card_id not in sc.cards.withdrawn
    assert close[0]["body"]["confirm_only"] is True  # confirm-each: not earned yet


# ---- hedges on merged positions -------------------------------------------
def _hedge(**over: object) -> dict[str, object]:
    return good_reply(
        kind="hedge",
        side="short",
        invalidation={"kind": "price_cross", "level": "4150", "direction": "above"},
        **over,
    )


def _long_gold(owner: str) -> Position:
    return Position(
        "XAUTUSD",
        "long",
        100,
        Decimal("4000"),
        Decimal("4100"),
        Decimal("3960"),
        owner,
        Decimal("0.088"),
    )  # type: ignore[arg-type]


async def test_hedge_on_a_manual_position_is_only_a_reduce_only_confirm_card() -> None:
    earned = ApprovalState(state="automatic", confirmed_trades=9)
    body = default_body(approval="automatic")
    sc = make(
        replies=[reply_of(_hedge())], positions=[_long_gold("manual")], body=body, approval=earned
    )
    sc.account.owners["XAUTUSD"] = "manual"
    card_id = await _propose(sc)
    b = sc.cards.rows[card_id]["body"]
    assert b["reduce_only"] is True and b["confirm_only"] is True
    assert b["approval_mode"] == "confirm_each"  # never automatic, even when automatic is earned
    assert b["size"] <= 100  # never more than his position, so it can never flip it


async def test_hedge_on_an_agent_owned_position_can_be_automatic_once_earned() -> None:
    earned = ApprovalState(state="automatic", confirmed_trades=9)
    body = default_body(approval="automatic")
    sc = make(
        replies=[reply_of(_hedge())], positions=[_long_gold("agent")], body=body, approval=earned
    )
    sc.account.owners["XAUTUSD"] = "agent"
    card_id = await _propose(sc)
    b = sc.cards.rows[card_id]["body"]
    assert b["reduce_only"] is True and b["approval_mode"] == "automatic"


async def test_agent_cannot_open_an_opposite_order_on_his_instrument() -> None:
    sc = make(
        replies=[
            reply_of(
                good_reply(
                    side="short",
                    invalidation={"kind": "price_cross", "level": "4150", "direction": "above"},
                )
            )
        ],
        positions=[_long_gold("manual")],
    )
    sc.account.owners["XAUTUSD"] = "manual"
    await sc.runner.run_event_slot(sc.agent, event_slots("agent-1", sc.event, sc.cfg)[0])
    assert [a.reason_code for a in sc.runs.actions if a.kind == "rejected"] == ["instrument_owned"]
    assert not sc.cards.rows


async def test_hedge_with_nothing_to_hedge_is_refused() -> None:
    sc = make(replies=[reply_of(_hedge())])
    await sc.runner.run_event_slot(sc.agent, event_slots("agent-1", sc.event, sc.cfg)[0])
    assert [a.reason_code for a in sc.runs.actions if a.kind == "rejected"] == ["nothing_to_hedge"]


async def test_stop_halts_the_agent() -> None:
    sc = make(replies=[reply_of(good_reply())])
    sc.agent.approval = replace(sc.agent.approval, stopped=True)
    result = await sc.runner.run_event_slot(sc.agent, event_slots("agent-1", sc.event, sc.cfg)[0])
    assert result is not None and result.reason_code == "stopped"
    assert not sc.cards.rows and not sc.transport.seen


async def test_loss_limits_stop_new_proposals() -> None:
    from fortitude_agent.mandate import MandateUsage

    sc = make(replies=[reply_of(good_reply())])
    sc.account.usage_value = MandateUsage(
        0, 0, 0, realised_loss_today_paise=200_000, realised_loss_total_paise=200_000
    )
    result = await sc.runner.run_event_slot(sc.agent, event_slots("agent-1", sc.event, sc.cfg)[0])
    assert result is not None and result.reason_code == "daily_loss_hit"
    assert not sc.cards.rows


async def test_risk_gate_block_becomes_a_rejected_feed_entry() -> None:
    sc = make(replies=[reply_of(good_reply())])
    sc.gate.block_with = "Blocked: this would break a risk check."
    result = await sc.runner.run_event_slot(sc.agent, event_slots("agent-1", sc.event, sc.cfg)[0])
    assert result is not None and result.reason_code == "risk_blocked"
    assert not sc.cards.rows
    assert sc.runs.actions[-1].reason_text == "Blocked: this would break a risk check."


def test_signed_mandate_default_is_active() -> None:
    assert signed_mandate().expires_at == NOW - timedelta(days=1) + timedelta(days=14)
    assert nothing_reply()["proposal"] == {"kind": "nothing"}
