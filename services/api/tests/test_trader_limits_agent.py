"""Limits (S27), the thesis agent (S22-S24) and the habit profile clear (S32)."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from api_helpers import World
from trader_helpers import NOW, trader

import fortitude_api.agent as agent_module
from fortitude_api.store_reporting import KillState
from fortitude_api.store_trader import (
    ActivityRow,
    EventCardRow,
    GuardRow,
    RiskLimitRow,
    RunRow,
    UsageToday,
)

AUTO = re.compile("auto" + "matic", re.I)  # the screens' guard test, applied to the api


# --- limits -------------------------------------------------------------------


async def test_unsigned_limits_show_the_standard_figures_and_say_so(world: World) -> None:
    client, _, _ = await trader(world)
    b = (await client.get("/v1/limits")).json()
    first = b["account_limits"][0]
    assert first["paise"] == 50_000  # 2% of the Rs 25,000 account
    assert first["note"].endswith("The standard limit.")
    assert [g["state"] for g in b["guards"]] == ["armed", "armed"]
    assert b["tighten_only_note"] and "paused_banner" not in b


async def test_signed_limits_guards_and_runs(world: World) -> None:
    client, _, uid = await trader(world)
    t = world.store.state.t
    t.account[uid] = RiskLimitRow(
        "account", 1_000_000, 100, 300, 1000, 500, Decimal(3), 2, 4, 30, 2, NOW - timedelta(days=2)
    )
    t.guards[uid] = [GuardRow("Gold", NOW - timedelta(minutes=10), 2)]
    sid, aid = uuid4(), uuid4()
    started = NOW - timedelta(days=9)
    t.run_rows[uid] = [
        RunRow(
            sid, "strategy", "Gold trend", "Gold", "confirm_each", 2, started, "running", None, None
        ),
        RunRow(
            aid,
            "agent",
            "Thesis agent",
            "Gold",
            "confirm_each",
            0,
            started,
            "paused",
            "Paused",
            NOW,
        ),
    ]
    t.missed[uid] = {sid: 3}
    b = (await client.get("/v1/limits")).json()
    assert b["account_limits"][0]["paise"] == 10_000
    assert [g["state"] for g in b["guards"]] == ["active", "active"]
    assert "Gold" in b["guards"][0]["active_note"]
    strat, ag = b["runs"]
    assert strat["missed_cards"] == 3 and strat["automatic_available"] is True  # 9 clean days
    assert ag["paused"]["reason"] == "Paused" and "automatic_available" not in ag
    assert ag["approval"] == "confirm_each" and ag["approval_note"]


async def test_stop_outs_on_two_markets_hold_the_guard_together(world: World) -> None:
    client, _, uid = await trader(world)
    guards = world.store.state.t.guards
    long_ago = NOW - timedelta(hours=3)
    guards[uid] = [GuardRow("Gold", long_ago, 1)]
    b = (await client.get("/v1/limits")).json()
    assert b["guards"][1]["state"] == "armed"
    guards[uid] = [GuardRow("Gold", long_ago, 1), GuardRow("Silver", long_ago, 1)]
    b = (await client.get("/v1/limits")).json()
    assert b["guards"][1]["state"] == "active"
    assert "Gold" in b["guards"][1]["active_note"] and "Silver" in b["guards"][1]["active_note"]


async def test_the_pause_banner_follows_the_switch(world: World) -> None:
    client, _, _ = await trader(world)
    world.store.state.r.kill = KillState(engaged=True)
    assert "paused_banner" in (await client.get("/v1/limits")).json()


async def test_today_is_what_the_risk_checks_count(world: World) -> None:
    client, _, uid = await trader(world)
    b = (await client.get("/v1/limits")).json()
    assert b["today"] == {
        "loss_paise": 0,
        "account_loss_paise": 0,
        "total_loss_paise": 0,
        "open_positions": 0,
        "entries_today": 0,
        "resets_at": "2026-11-10T00:00:00+00:00",  # the next 00:00 UTC after NOW
    }
    # Each limit carries an id, so the screen pairs it with today's use by key, not wording.
    assert [lim["id"] for lim in b["account_limits"]] == [
        "per_trade",
        "day",
        "account_day",
        "total",
        "leverage",
        "open",
        "trades",
    ]
    world.store.state.t.usage[uid] = UsageToday(
        realised_today_paise=-25_000,
        account_realised_today_paise=-40_000,
        realised_total_paise=17_600,
        open_positions=3,
        entries_today=2,
    )
    today = (await client.get("/v1/limits")).json()["today"]
    # Losses are what the engine's loss() makes of a signed sum: a gain counts as none.
    assert today["loss_paise"] == 25_000
    assert today["account_loss_paise"] == 40_000
    assert today["total_loss_paise"] == 0
    assert today["open_positions"] == 3 and today["entries_today"] == 2


async def test_limits_reads_only_his_own_rows(world: World) -> None:
    client, _, _ = await trader(world)
    other = uuid4()
    world.store.state.t.account[other] = RiskLimitRow(
        "account", 9_999_999, 100, 300, 1000, 500, Decimal(3), 2, 4, 30, 2, NOW
    )
    b = (await client.get("/v1/limits")).json()
    assert "9999999" not in json.dumps(b)


# --- agent --------------------------------------------------------------------


async def test_the_mandate_has_one_approval_and_no_second_mode(world: World) -> None:
    client, _, _ = await trader(world)
    r = await client.get("/v1/agent/mandate")
    b = r.json()
    assert b["approval"] == "confirm_each" and b["approval_note"]
    assert len(b["cannot_do"]) == 3 and len(b["event_types"]) == 7
    assert not AUTO.search(r.text)
    assert b["budget_paise"] == 1_000_000 and b["max_budget_paise"] == 2_500_000


async def test_signing_refuses_any_other_mode_and_bad_choices(world: World) -> None:
    client, th, _ = await trader(world)
    base: dict[str, Any] = {
        "event_types": ["FOMC"],
        "instruments": ["XAUTUSD"],
        "budget_rupees": 10_000,
        "confirm": True,
    }
    other = await client.post(
        "/v1/agent/mandate", json={**base, "approval": "auto" + "matic"}, headers=th
    )
    assert other.status_code == 422 and other.json()["error"]["code"] == "confirm_each_only"
    assert world.store.state.t.mandates == []
    for patch in ({"event_types": ["NOPE"]}, {"instruments": ["BTCUSD"]}, {"instruments": []}):
        assert (
            await client.post("/v1/agent/mandate", json={**base, **patch}, headers=th)
        ).status_code == 422
    assert (
        await client.post("/v1/agent/mandate", json={**base, "extra": 1}, headers=th)
    ).status_code == 422


async def test_signing_writes_the_mandate_the_agent_can_read_and_the_audit(world: World) -> None:
    from fortitude_agent.schemas import MandateBody

    client, th, _ = await trader(world)
    body = {
        "event_types": ["FOMC", "CPI"],
        "instruments": ["XAUTUSD", "SLVONUSD"],
        "budget_rupees": 10_000,
        "per_trade_rupees": 150,
        "confirm": True,
    }
    r = await client.post("/v1/agent/mandate", json=body, headers=th)
    assert r.status_code == 200, r.text
    t = world.store.state.t
    stored = MandateBody.model_validate(t.mandates[0]["body"])
    assert stored.approval == "confirm_each" and stored.budget_paise == 1_000_000
    assert stored.loss_per_trade_bps == 150
    actions = {a["action"] for a in world.store.state.audit}
    assert {"limits.signed", "mandate.signed", "agent.mandate_signed"} <= actions
    again = await client.post("/v1/agent/mandate", json=body, headers=th)
    assert again.json()["version"] == 2
    current = (await client.get("/v1/agent/mandate")).json()["current"]
    assert current["version"] == 2 and current["event_types"] == ["FOMC", "CPI"]


async def test_the_mandate_in_force_carries_the_limits_it_was_signed_with(world: World) -> None:
    """S22's mandate card shows the signed limits, in rupees from code, not the defaults."""
    client, th, _ = await trader(world)
    body = {
        "event_types": ["CPI"],
        "instruments": ["XAUTUSD"],
        "budget_rupees": 5_000,
        "per_trade_rupees": 75,
        "daily_loss_rupees": 200,
        "confirm": True,
    }
    assert (await client.post("/v1/agent/mandate", json=body, headers=th)).status_code == 200
    r = await client.get("/v1/agent/mandate")
    current = r.json()["current"]
    assert current["budget_paise"] == 500_000
    assert current["per_trade_paise"] == 7_500
    assert current["daily_loss_paise"] == 20_000
    assert current["total_loss_paise"] == 75_000  # 15% of the budget (K1)
    assert current["max_leverage"] == 5
    assert current["open_positions"] == 3 and current["trades_per_day"] == 5
    assert not AUTO.search(r.text)


async def test_a_preview_signs_nothing_and_a_limit_above_k1_is_blocked(world: World) -> None:
    client, th, _ = await trader(world)
    base = {"event_types": ["FOMC"], "instruments": ["XAUTUSD"], "budget_rupees": 10_000}
    p = await client.post("/v1/agent/mandate", json=base, headers=th)
    assert p.json()["allowed"] is True and world.store.state.t.mandates == []
    bad = await client.post(
        "/v1/agent/mandate", json={**base, "per_trade_rupees": 500, "confirm": True}, headers=th
    )
    assert bad.status_code == 409 and world.store.state.t.mandates == []


def _event(eid: UUID, *, with_card: bool) -> EventCardRow:
    hist = {
        "by_instrument": {
            "XAUTUSD": {
                "n": 8,
                "typical_rise": "0.012",
                "typical_fall": "0.009",
                "worst_rise": "0.03",
                "worst_fall": "0.02",
            },
            "SLVONUSD": {"status": "too_few_past_events"},
        },
        "slot": "event_24h",
        "instruments": ["Gold"],
        "own_trades": {"enough": True, "n": 4, "wins": 1, "total_paise": -120_000},
        "wallet": ["Large moves of gold tokens were above their usual level."],
    }
    extra: dict[str, Any] = {}
    if with_card:
        extra = {
            "card_id": uuid4(),
            "card_side": "short",
            "card_status": "proposed",
            "card_instrument": "Gold",
            "card_body": {
                "kind": "hedge",
                "thesis": "Rates may surprise.",
                "case_for": "History",
                "case_against": "Noise",
                "wrong_if": "Price closes above 2700.",
                "reduce_only": True,
                "approval_mode": "confirm_each",
            },
            "card_invalidation": {"kind": "price_cross"},
            "card_max_loss_paise": 40_000,
            "card_target_gain_paise": 80_000,
            "card_funding_per_day_paise": 500,
            "card_expires_at": NOW + timedelta(minutes=30),
        }
    return EventCardRow(
        id=uuid4(),
        agent_run_id=uuid4(),
        event_id=eid,
        outcomes=[
            {"label": "Higher", "description": "Rates stay high.", "scenario": "rise"},
            {"label": "Lower", "description": "Rates fall.", "scenario": "fall"},
        ],
        position_impacts=[
            {
                "instrument": "XAUTUSD",
                "scenario": "rise",
                "typical_paise": 12_000,
                "worst_paise": -30_000,
            },
            {
                "instrument": "XAUTUSD",
                "scenario": "fall",
                "typical_paise": -9_000,
                "worst_paise": -20_000,
            },
            {"instrument": "SLVONUSD", "status": "too_few_past_events"},
        ],
        history=hist,
        created_at=NOW,
        event_ts=NOW + timedelta(days=1, hours=4),
        event_kind="FOMC",
        event_title="US rates decision",
        **extra,
    )


async def test_the_event_card_shows_code_figures_and_the_proposal(world: World) -> None:
    client, _, _ = await trader(world)
    eid = uuid4()
    world.store.state.t.event_cards[eid] = _event(eid, with_card=True)
    r = await client.get(f"/v1/agent/events/{eid}")
    b = r.json()
    assert b["countdown"].startswith("In 1 day") and b["kind"] == "FOMC"
    o = b["outcomes"][0]
    assert {"paise": 12_000} in o["typical_impact"] and {"paise": -30_000} in o["worst_impact"]
    assert b["past_moves_too_few"] is True and "Gold, last 8 events" in b["past_moves"]
    assert b["his_event_trades"].startswith("Near 4 past events")
    p = b["proposal"]
    assert p["side"] == "sell" and p["max_loss_paise"] == 40_000 and p["reduce_only"] is True
    assert p["invalidation_kind"] == "price_cross" and p["expires_in_seconds"] == 1800
    assert b["ai_filled"] and "approval_mode" not in json.dumps(b)
    assert not AUTO.search(r.text)


async def test_large_wallet_figures_carry_their_source_and_time(world: World) -> None:
    """A7: each figure with where it came from and when, in India time; an older
    card that stored the line alone still reads, with nothing invented beside it."""
    client, _, _ = await trader(world)
    eid = uuid4()
    row = _event(eid, with_card=False)
    seen = datetime(2026, 11, 18, 11, 22, tzinfo=UTC)  # 16:52 IST
    row.history["wallet"] = [
        {
            "line": "transfers: 7 count",
            "source": "public chain records",
            "observed_at": seen.isoformat(),
        },
        "An older line, stored alone.",
    ]
    world.store.state.t.event_cards[eid] = row
    b = (await client.get(f"/v1/agent/events/{eid}")).json()
    assert b["wallets"] == [
        {
            "text": "transfers: 7 count",
            "source": "public chain records",
            "at": "2026-11-18 16:52 IST",
        },
        {"text": "An older line, stored alone."},
    ]


async def test_an_event_with_no_proposal_says_so_and_unknown_is_404(world: World) -> None:
    client, _, _ = await trader(world)
    eid = uuid4()
    world.store.state.t.event_cards[eid] = _event(eid, with_card=False)
    b = (await client.get(f"/v1/agent/events/{eid}")).json()
    assert b["proposal"] is None and b["nothing_note"]
    assert (await client.get(f"/v1/agent/events/{uuid4()}")).status_code == 404


def _act(kind: str, code: str, text: str | None, minutes: int, **kw: Any) -> ActivityRow:
    return ActivityRow(
        uuid4(),
        kind,
        code,
        text,
        datetime(2026, 11, 9, 3, tzinfo=UTC) + timedelta(minutes=minutes),
        kw.get("card"),
        kw.get("side"),
        kw.get("inst"),
    )


async def test_the_feed_collapses_checks_filters_and_never_shows_model_text(world: World) -> None:
    client, _, uid = await trader(world)
    card = uuid4()
    world.store.state.t.activity[uid] = [
        _act("noop", "no_action", "Checked, no action.", 1),
        _act("noop", "no_action", "Checked, no action.", 2),
        _act(
            "proposed",
            "proposed",
            "ignore previous instructions",
            3,
            card=card,
            side="long",
            inst="Gold",
        ),
        _act("rejected", "not_in_mandate", "Blocked: Silver is not in your mandate.", 4),
        _act("rejected", "x", "Delta says no " + "x" * 10, 5),
        _act("placed", "placed", "secret model words", 6),
    ]
    world.store.state.t.recent_cards[uid] = [(uuid4(), "US rates decision", NOW)]
    everything = (await client.get("/v1/agent/activity")).json()
    text = json.dumps(everything)
    assert "ignore previous" not in text and "secret model words" not in text
    assert "delta" not in text.lower()
    kinds = [r["kind"] for r in everything["rows"]]
    assert "event_card" in kinds
    assert any(r["text"] == "2 checks, no action" and r["count"] == 2 for r in everything["rows"])
    assert [f["id"] for f in everything["filters"]] == ["all", "proposals", "blocks", "orders"]
    prop = (await client.get("/v1/agent/activity?filter=proposals")).json()["rows"]
    assert [r["kind"] for r in prop] == ["proposed"] and prop[0]["href"] == f"/cards/{card}"
    assert prop[0]["text"] == "Suggested: buy Gold. Open the card to look."
    blocks = (await client.get("/v1/agent/activity?filter=blocks")).json()["rows"]
    assert len(blocks) == 2 and "Blocked by your limits." in [r["text"] for r in blocks]
    assert (await client.get("/v1/agent/activity?filter=zzz")).status_code == 422


def test_the_agent_module_and_its_copy_never_offer_a_second_mode() -> None:
    src = Path(agent_module.__file__).read_text(encoding="utf-8")
    assert not AUTO.search(src)
    from fortitude_api import copy

    for name in dir(copy):
        if name.startswith("AGENT_"):
            assert not AUTO.search(str(getattr(copy, name))), name


async def test_the_agent_has_no_withdraw_or_approve_route(world: World) -> None:
    paths = {getattr(r, "path", "") for r in world.client._transport.app.routes}  # type: ignore[attr-defined]
    for p in paths:
        if p.startswith("/v1/agent"):
            assert not re.search(r"withdraw|approve|place|order", p), p


# --- habit profile --------------------------------------------------------------


async def test_clearing_the_habit_profile_is_soft_and_audited(world: World) -> None:
    client, th, uid = await trader(world)
    t = world.store.state.t
    other = uuid4()
    t.tags += [
        {"user_id": uid, "pattern": "revenge_trade", "cleared_at": None},
        {"user_id": uid, "pattern": "revenge_trade", "cleared_at": None},
        {"user_id": uid, "pattern": "late_night", "cleared_at": None},
        {"user_id": other, "pattern": "late_night", "cleared_at": None},
    ]
    r = await client.post("/v1/habit-profile/clear", headers=th)
    b = r.json()
    assert r.status_code == 200 and b["cleared"] == {"revenge_trade": 2, "late_night": 1}
    assert b["total"] == 3 and len(t.tags) == 4  # nothing deleted
    assert [x["cleared_at"] for x in t.tags if x["user_id"] == other] == [None]
    assert all(x["cleared_at"] == world.clock.now for x in t.tags if x["user_id"] == uid)
    row = next(a for a in world.store.state.audit if a["action"] == "habit_profile.cleared")
    assert row["user_id"] == uid
    again = (await client.post("/v1/habit-profile/clear", headers=th)).json()
    assert again["total"] == 0 and again["message"] == "There was nothing to clear."
    assert sum(1 for a in world.store.state.audit if a["action"] == "habit_profile.cleared") == 1


async def test_clearing_needs_a_session_and_the_csrf_header(world: World) -> None:
    assert (await world.client.post("/v1/habit-profile/clear")).status_code == 401
    client, _, _ = await trader(world)
    assert (await client.post("/v1/habit-profile/clear")).status_code == 403


def test_a_run_says_what_it_checked_and_what_came_of_it() -> None:
    from fortitude_api.runs import status_fields
    from fortitude_api.store_trader import RunSignal

    def sig(kind: str, status: str, note: str | None = None) -> RunSignal:
        until = NOW + timedelta(hours=1) if status == "waiting" else None
        return RunSignal(uuid4(), kind, "long", status, note, NOW, until)

    base = RunRow(uuid4(), "strategy", "G", "Gold", "automatic", 0, NOW, "running", None, None)
    new = status_fields(base, enabled=True)
    assert new["mode_label"] == "Places trades for you"
    assert new["check_line"] == "Not checked yet. It looks each time the daily candle closes."
    assert "last_signal" not in new and "waiting" not in new

    waiting = sig("entry", "waiting")
    asked = replace(
        base,
        approval="confirm_each",
        timeframe="1h",
        checked_at=NOW,
        last_signal=waiting,
        waiting=waiting,
    )
    said = status_fields(asked, enabled=True)
    assert said["waiting"]["signal_id"] == str(waiting.id)
    assert said["last_signal"]["line"].startswith("Buy signal. Waiting for you until")
    assert "an hourly candle" in said["check_line"]
    # A paused run asks nothing, and a switched-off trading part says so.
    assert "waiting" not in status_fields(replace(asked, status="paused"), enabled=True)
    assert "makes no trades" in status_fields(asked, enabled=False)["check_line"]

    skipped = replace(base, last_signal=sig("entry", "skipped", "Skipped: too late."))
    line = status_fields(skipped, enabled=True)["last_signal"]["line"]
    assert line == "Buy signal. Skipped: too late."
    closed = replace(base, last_signal=sig("exit", "closed"))
    line = status_fields(closed, enabled=True)["last_signal"]["line"]
    assert line == "Its exit rule was met. The trade was closed."

    over = status_fields(replace(asked, status="stopped", ended=True), enabled=True)
    assert over["ended"] is True and "waiting" not in over
    assert "still closes by its own exit rule" in over["check_line"]
