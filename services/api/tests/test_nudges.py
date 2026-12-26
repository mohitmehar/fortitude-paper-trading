"""Nudges against costly habits (T12).

Two halves. First the detectors and cost lines, each on a seeded trade history
with a matching draft and a near-miss one (spec 04's module gate), and each
cost line against a figure worked out by hand in the test. Then the routes over
the in-memory store: the shape the screens read, the "Wait 30 minutes" hold at
the order route, the habit tags written at entry, "Fewer tips like this", the
habit-profile clear resetting the costs, and one trader never seeing another's.
"""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID, uuid4

import pytest
from api_helpers import World
from trader_helpers import trader

from fortitude_api.nudges import (
    FIXED_WORDING,
    PATTERNS,
    Draft,
    NudgeRules,
    capital_locked_paise_days,
    cost_for,
    detect,
    evaluate,
    names_a_direction,
)
from fortitude_api.store_nudges import CardBrief, PastTrade
from fortitude_engine.trading.models import PlaceResult, PositionView, StopMoved

D = Decimal
# 09:30 IST: daytime, outside the default quiet hours.
NOW = datetime(2026, 11, 24, 4, 0, tzinfo=UTC)
RULES = NudgeRules()


def trade(
    *,
    symbol: str = "GOLD",
    side: Literal["long", "short"] = "long",
    opened: datetime | None = None,
    closed: datetime | None = None,
    risk: int | None = 50_000,
    result: int | None = None,
    exit_reason: str | None = None,
    unrealised: int = 0,
    margin: int | None = None,
) -> PastTrade:
    opened = opened or NOW - timedelta(days=3)
    return PastTrade(
        position_id=uuid4(),
        symbol=symbol,
        side=side,
        opened_at=opened,
        closed_at=closed,
        risk_paise=risk,
        result_paise=result if closed is not None else None,
        exit_reason=exit_reason,
        unrealised_paise=unrealised,
        margin_paise=margin,
    )


def closed(result: int, *, days_ago: int = 3, risk: int = 50_000, **kw: Any) -> PastTrade:
    at = NOW - timedelta(days=days_ago)
    return trade(opened=at - timedelta(hours=2), closed=at, result=result, risk=risk, **kw)


def patterns(draft: Draft, history: list[PastTrade], now: datetime = NOW, **kw: Any) -> set[str]:
    return {m.pattern for m in detect(draft, history, now, RULES, **kw)}


GOLD_LONG = Draft("GOLD", "long", 50_000)


# --- the detectors, each with a near miss ---------------------------------------


def test_revenge_trade_fires_within_two_hours_of_a_stop_on_the_same_instrument() -> None:
    stopped = trade(
        opened=NOW - timedelta(hours=3),
        closed=NOW - timedelta(minutes=45),
        result=-50_000,
        exit_reason="stop",
    )
    assert "revenge_trade" in patterns(GOLD_LONG, [stopped])
    match = next(
        m for m in detect(GOLD_LONG, [stopped], NOW, RULES) if m.pattern == "revenge_trade"
    )
    assert match.reasons[0] == "Your last trade on this instrument hit its stop 45 minutes ago."

    # Near misses: 2 hours and a minute, another instrument, a target not a stop.
    late = trade(closed=NOW - timedelta(minutes=121), result=-50_000, exit_reason="stop")
    other = trade(
        symbol="SILVER", closed=NOW - timedelta(minutes=45), result=-50_000, exit_reason="stop"
    )
    won = trade(closed=NOW - timedelta(minutes=45), result=80_000, exit_reason="target")
    for history in ([late], [other], [won]):
        assert "revenge_trade" not in patterns(GOLD_LONG, history)


def test_sizing_up_fires_on_more_than_his_usual_risk_straight_after_a_loss() -> None:
    history = [closed(20_000, days_ago=d) for d in (9, 8, 7, 6, 5)] + [closed(-50_000, days_ago=1)]
    bigger = Draft("GOLD", "long", 60_000)
    assert "sizing_up_after_a_loss" in patterns(bigger, history)
    match = next(m for m in detect(bigger, history, NOW, RULES) if m.pattern.startswith("sizing"))
    assert match.reasons[0] == "This risks 120% of your usual amount."

    # Near misses: his usual size, a win last time, or too few trades to have a usual.
    assert "sizing_up_after_a_loss" not in patterns(GOLD_LONG, history)
    won_last = [*history[:-1], closed(30_000, days_ago=0)]
    assert "sizing_up_after_a_loss" not in patterns(bigger, won_last)
    assert "sizing_up_after_a_loss" not in patterns(bigger, history[-4:])


def test_widening_fires_only_on_a_stop_dragged_away_and_nothing_else_does() -> None:
    stopped = trade(closed=NOW - timedelta(minutes=10), result=-50_000, exit_reason="stop")
    widening = Draft("GOLD", "long", 50_000, widening_stop=True)
    # A dragged stop is not a new entry, so the revenge check does not apply to it.
    assert patterns(widening, [stopped]) == {"widening_the_stop"}
    assert "widening_the_stop" not in patterns(GOLD_LONG, [stopped])


def test_averaging_down_fires_on_adding_to_an_open_losing_trade() -> None:
    losing = trade(unrealised=-12_000)
    assert "averaging_down" in patterns(GOLD_LONG, [losing])
    # Near misses: it is winning, the add is the other way, or it is closed.
    assert "averaging_down" not in patterns(GOLD_LONG, [trade(unrealised=8_000)])
    assert "averaging_down" not in patterns(Draft("GOLD", "short", 50_000), [losing])
    done = trade(closed=NOW - timedelta(days=1), result=-12_000, unrealised=-12_000)
    assert "averaging_down" not in patterns(GOLD_LONG, [done])


def _days(per_day: int, days: int) -> list[PastTrade]:
    out = []
    for d in range(1, days + 1):
        for k in range(per_day):
            at = NOW - timedelta(days=d, hours=k)
            out.append(trade(opened=at, closed=at + timedelta(minutes=30), result=1_000))
    return out


def _today(n: int) -> list[PastTrade]:
    return [
        trade(opened=NOW - timedelta(minutes=10 * (k + 1)), closed=NOW, result=1_000)
        for k in range(n)
    ]


def test_overtrading_fires_past_his_daily_average_plus_two() -> None:
    # Five days of 2 trades: average 2.0. Four already today makes this the fifth.
    history = _days(2, 5) + _today(4)
    assert "overtrading" in patterns(GOLD_LONG, history)
    match = next(m for m in detect(GOLD_LONG, history, NOW, RULES) if m.pattern == "overtrading")
    assert "trade 5 today" in match.reasons[0] and "about 2.0" in match.reasons[0]

    # Near misses: the fourth today is average + 2, not past it; four days is no baseline.
    assert "overtrading" not in patterns(GOLD_LONG, _days(2, 5) + _today(3))
    assert "overtrading" not in patterns(GOLD_LONG, _days(2, 4) + _today(6))


def test_late_night_uses_his_quiet_hours_on_his_clock() -> None:
    late = datetime(2026, 11, 24, 18, 0, tzinfo=UTC)  # 23:30 IST
    assert "late_night" in patterns(GOLD_LONG, [], late)
    assert "late_night" not in patterns(GOLD_LONG, [], NOW)  # 09:30 IST
    # His own window wins over the default: 22:15 IST is late for him.
    evening = datetime(2026, 11, 24, 16, 45, tzinfo=UTC)
    assert "late_night" not in patterns(GOLD_LONG, [], evening)
    assert "late_night" in patterns(GOLD_LONG, [], evening, quiet=(time(22), time(6)))


def test_strategy_and_agent_trades_get_no_nudge() -> None:
    late = datetime(2026, 11, 24, 18, 0, tzinfo=UTC)
    for source in ("strategy", "agent"):
        assert patterns(Draft("GOLD", "long", 50_000, source=source), [], late) == set()  # type: ignore[arg-type]
    assert patterns(Draft("GOLD", "long", 50_000, source="chart"), [], late) == {"late_night"}


# --- cost lines, worked out by hand --------------------------------------------


def _tagged(trades: list[PastTrade]) -> frozenset[UUID]:
    return frozenset(t.position_id for t in trades)


def test_win_rate_cost_shows_at_five_tagged_trades_and_not_at_four() -> None:
    tagged = [closed(20_000)] + [closed(-30_000) for _ in range(4)]
    others = [closed(10_000) for _ in range(4)] + [closed(-5_000), closed(-5_000)]
    cost = cost_for("revenge_trade", _tagged(tagged), tagged + others, NOW, RULES)
    assert cost is not None
    assert cost.parts == ({"text": "1 of 5 won, against 4 of 6 otherwise"},)
    assert cost.rank == 120_000  # 4 x Rs 300 lost
    four = tagged[:4]
    assert cost_for("revenge_trade", _tagged(four), four + others, NOW, RULES) is None


def test_no_cost_line_when_the_pattern_did_no_worse() -> None:
    tagged = [closed(20_000) for _ in range(5)]
    others = [closed(-10_000) for _ in range(5)]
    assert cost_for("late_night", _tagged(tagged), tagged + others, NOW, RULES) is None


def test_sizing_up_cost_is_what_the_same_losses_would_have_been_at_his_usual_size() -> None:
    tagged = [closed(-100_000, risk=100_000) for _ in range(5)]
    others = [closed(5_000, risk=50_000) for _ in range(5)]
    cost = cost_for("sizing_up_after_a_loss", _tagged(tagged), tagged + others, NOW, RULES)
    # Each: Rs 1,000 lost at Rs 1,000 risk, against Rs 500 usual -> Rs 500 extra. Five of them.
    assert cost is not None and cost.rank == 250_000
    assert cost.parts[1] == {"paise": "250000"}
    assert cost.parts[2] == {"text": " more than your usual size would have, over 5 trades"}


def test_widening_cost_is_the_loss_beyond_the_plan() -> None:
    tagged = [closed(-80_000) for _ in range(3)] + [closed(-40_000), closed(10_000)]
    others = [closed(-50_000) for _ in range(5)]
    cost = cost_for("widening_the_stop", _tagged(tagged), tagged + others, NOW, RULES)
    # Planned Rs 500 each; three lost Rs 800, so Rs 300 over three times.
    assert cost is not None and cost.parts[1] == {"paise": "90000"}
    assert cost.parts[2] == {"text": " beyond the loss you planned; 3 of 5 ended past it"}


def test_capital_locked_up_is_margin_times_days_including_one_still_open() -> None:
    held = [
        trade(
            opened=NOW - timedelta(days=4 + k),
            closed=NOW - timedelta(days=k),
            result=-10_000,
            margin=100_000,
        )
        for k in range(4)
    ]
    still_open = trade(opened=NOW - timedelta(days=2), margin=50_000, unrealised=-3_000)
    tagged = [*held, still_open]
    others = [
        trade(opened=NOW - timedelta(days=k + 1), closed=NOW - timedelta(days=k), result=2_000)
        for k in range(5)
    ]
    # 4 x Rs 1,000 x 4 days + Rs 500 x 2 days, in paise-days.
    assert capital_locked_paise_days(tagged, NOW) == 4 * 100_000 * 4 + 50_000 * 2
    cost = cost_for("averaging_down", _tagged(tagged), tagged + others, NOW, RULES)
    assert cost is not None and cost.rank == 1_700_000
    assert cost.parts == (
        {"text": "3.6 days held against 1.0, "},
        {"paise": "450000"},
        {"text": " held; 4 of 5 lost"},
    )


def test_overtrading_cost_compares_busy_days_with_the_rest() -> None:
    tagged = [closed(-10_000) for _ in range(5)]
    others = [closed(5_000) for _ in range(5)]
    cost = cost_for("overtrading", _tagged(tagged), tagged + others, NOW, RULES)
    assert cost is not None
    assert [p.get("paise") for p in cost.parts if "paise" in p] == ["-10000", "5000"]


# --- the whole thing -------------------------------------------------------------


def _late_and_revenge() -> tuple[datetime, list[PastTrade], dict[str, frozenset[UUID]]]:
    late = datetime(2026, 11, 24, 18, 0, tzinfo=UTC)
    stopped = trade(closed=late - timedelta(minutes=30), result=-50_000, exit_reason="stop")
    # Five late-night trades that lost and five daytime ones that won.
    nights = [closed(-20_000, days_ago=d + 2) for d in range(5)]
    days = [closed(20_000, days_ago=d + 2) for d in range(5)]
    return late, [stopped, *nights, *days], {"late_night": _tagged(nights)}


def test_two_nudges_at_most_the_costly_one_first() -> None:
    late, history, tags = _late_and_revenge()
    losing = trade(symbol="GOLD", unrealised=-1_000)
    views = evaluate(GOLD_LONG, [*history, losing], tags, frozenset(), late, RULES)
    assert [v.pattern for v in views] == ["late_night", "revenge_trade"]
    assert views[0].cost is not None and views[1].cost is None
    assert all(2 <= len(v.reasons) <= 3 for v in views)


def test_fewer_tips_hides_a_pattern_until_his_own_trades_show_its_cost() -> None:
    late, history, tags = _late_and_revenge()
    fewer = frozenset({"revenge_trade", "late_night"})
    views = evaluate(GOLD_LONG, history, tags, fewer, late, RULES)
    # Revenge has no cost line yet, so it is quiet; late night has one, so it shows.
    assert [v.pattern for v in views] == ["late_night"] and views[0].fewer


def test_no_sentence_names_a_direction_a_price_or_a_target() -> None:
    late, history, _tags = _late_and_revenge()
    history += _days(2, 5) + _today(5) + [trade(unrealised=-1)]
    seen: list[str] = list(FIXED_WORDING.values())
    for draft in (
        GOLD_LONG,
        Draft("GOLD", "long", 90_000),
        Draft("GOLD", "long", 1, widening_stop=True),
    ):
        for m in detect(draft, history, late, RULES):
            seen += m.reasons
    found = {
        m.pattern
        for d in (GOLD_LONG, Draft("GOLD", "long", 1, widening_stop=True))
        for m in detect(d, history, late, RULES)
    }
    assert found | {"sizing_up_after_a_loss"} >= set(PATTERNS) - {"sizing_up_after_a_loss"}
    assert seen and not [s for s in seen if names_a_direction(s)]
    assert names_a_direction("Sell now") and not names_a_direction("along the way")


# --- the routes -----------------------------------------------------------------


class FakeTrading:
    """Only what the nudge path reaches: placing, positions, moving a stop."""

    def __init__(self) -> None:
        self.placed: list[UUID] = []
        self.direction: Literal["tightened", "widened", "unchanged"] = "widened"

    async def place_order(self, user_id: UUID, card_id: UUID) -> PlaceResult:
        self.placed.append(card_id)
        return PlaceResult(
            card_id, True, None, None, "FT-1109-0001", "FT-1109-0001-S", None, True, 5, D("2000")
        )

    async def positions(self, user_id: UUID) -> list[PositionView]:
        return [
            PositionView(
                "GOLD",
                "Gold",
                "long",
                5,
                D("2000"),
                D("1990"),
                1,
                -5_000,
                0,
                D(3),
                D("100000"),
                D("1500"),
                D("1980"),
                None,
                True,
                NOW,
            )
        ]

    async def move_stop(self, user_id: UUID, symbol: str, stop: Decimal) -> StopMoved:
        return StopMoved(
            symbol, "Gold", "FT-1109-0001-S", stop, D("1980"), self.direction, 60_000, 50_000
        )


async def setup(world: World) -> tuple[Any, dict[str, str], UUID, FakeTrading]:
    client, th, uid = await trader(world)
    fake = FakeTrading()
    world.ctx.trading = fake  # type: ignore[assignment]
    return client, th, uid, fake


def seed_card(world: World, uid: UUID, *, symbol: str = "GOLD") -> CardBrief:
    brief = CardBrief(uuid4(), uuid4(), symbol, "long", 50_000, "manual")
    world.store.state.t.cards[brief.card_id] = (uid, brief)
    return brief


def stopped_out(world: World, uid: UUID, minutes_ago: int = 30) -> None:
    now = world.clock.now
    world.store.state.t.history.setdefault(uid, []).append(
        PastTrade(
            uuid4(),
            "GOLD",
            "long",
            now - timedelta(hours=2),
            now - timedelta(minutes=minutes_ago),
            50_000,
            -50_000,
            "stop",
            0,
            None,
        )
    )


async def test_the_nudges_route_answers_in_the_screens_shape(world: World) -> None:
    client, th, uid, _ = await setup(world)
    stopped_out(world, uid)
    body = {"symbol": "GOLD", "side": "long", "risk_paise": 50_000}
    r = await client.post("/v1/nudges", json=body, headers=th)
    assert r.status_code == 200, r.text
    (nudge,) = r.json()["nudges"]
    assert nudge["pattern"] == "revenge_trade" and nudge["source"] == "fixed"
    assert nudge["text"] == FIXED_WORDING["revenge_trade"]
    assert len(nudge["reasons"]) == 3 and nudge["cost"] is None
    assert nudge["actions"] == ["go_ahead", "wait_30", "cancel"] and nudge["fewer"] is False
    assert any(e["name"] == "nudge_shown" for e in world.store.state.events)


async def test_another_trader_never_sees_his_history(world: World) -> None:
    client, th, _uid, _ = await setup(world)
    stopped_out(world, uuid4())  # somebody else's stop-out on the same instrument
    body = {"symbol": "GOLD", "side": "long", "risk_paise": 50_000}
    r = await client.post("/v1/nudges", json=body, headers=th)
    assert r.json()["nudges"] == []


async def test_a_dragged_stop_is_judged_by_code_against_the_live_stop(world: World) -> None:
    client, th, _, _ = await setup(world)
    base = {"symbol": "GOLD", "side": "long", "risk_paise": 50_000}
    away = await client.post("/v1/nudges", json={**base, "new_stop": "1970"}, headers=th)
    assert [n["pattern"] for n in away.json()["nudges"]] == ["widening_the_stop"]
    # The screen says "widening" but the price moves the stop closer: code wins.
    closer = {**base, "new_stop": "1985", "widening_stop": True}
    r = await client.post("/v1/nudges", json=closer, headers=th)
    assert r.json()["nudges"] == []


async def test_wait_30_holds_that_card_at_the_order_route_until_it_runs_out(
    world: World,
) -> None:
    client, th, uid, fake = await setup(world)
    stopped_out(world, uid)
    card = seed_card(world, uid)
    r = await client.post(
        "/v1/nudges/choice",
        json={"card_id": str(card.card_id), "pattern": "revenge_trade", "action": "wait_30"},
        headers=th,
    )
    assert r.status_code == 200, r.text
    assert r.json()["held_until"].startswith("2026-11-09T04:30")
    assert r.json()["message"].startswith("Held until 10:00 IST")
    (event,) = world.store.state.t.nudge_events
    assert event["action"] == "wait_30" and event["wording_source"] == "fixed"
    assert any(a["action"] == "nudge.chosen" for a in world.store.state.audit)

    held = await client.post("/v1/orders", json={"card_id": str(card.card_id)}, headers=th)
    assert held.status_code == 409 and fake.placed == []
    assert "after 10:00 IST" in held.text

    world.clock.advance(minutes=31)
    ok = await client.post("/v1/orders", json={"card_id": str(card.card_id)}, headers=th)
    assert ok.status_code == 200, ok.text
    assert fake.placed == [card.card_id]


async def test_go_ahead_does_not_hold_and_a_card_he_does_not_own_is_refused(
    world: World,
) -> None:
    client, th, uid, fake = await setup(world)
    card = seed_card(world, uid)
    r = await client.post(
        "/v1/nudges/choice",
        json={"card_id": str(card.card_id), "pattern": "late_night", "action": "go_ahead"},
        headers=th,
    )
    assert r.status_code == 200 and r.json()["held_until"] is None
    placed = await client.post("/v1/orders", json={"card_id": str(card.card_id)}, headers=th)
    assert placed.status_code == 200 and fake.placed == [card.card_id]

    theirs = seed_card(world, uuid4())
    r = await client.post(
        "/v1/nudges/choice",
        json={"card_id": str(theirs.card_id), "pattern": "late_night", "action": "wait_30"},
        headers=th,
    )
    assert r.status_code == 404


async def test_an_entry_is_tagged_with_what_it_matched_and_the_clear_resets_the_cost(
    world: World,
) -> None:
    client, th, uid, _ = await setup(world)
    t = world.store.state.t
    now = world.clock.now
    # Five past revenge trades that lost, five others that won, all tagged already.
    past = [
        PastTrade(
            uuid4(),
            "GOLD",
            "long",
            now - timedelta(days=d + 1),
            now - timedelta(days=d),
            50_000,
            -20_000 if d < 5 else 20_000,
            "stop",
            0,
            None,
        )
        for d in range(10)
    ]
    t.history[uid] = past
    t.tags += [
        {
            "user_id": uid,
            "position_id": p.position_id,
            "pattern": "revenge_trade",
            "cleared_at": None,
        }
        for p in past[:5]
    ]
    stopped_out(world, uid)
    card = seed_card(world, uid)
    # The position the entry opens, as the engine would leave it.
    opened = PastTrade(uuid4(), "GOLD", "long", now, None, 50_000, None, None, 0, None)

    body = {"symbol": "GOLD", "side": "long", "risk_paise": 50_000}
    before = (await client.post("/v1/nudges", json=body, headers=th)).json()["nudges"]
    assert before[0]["cost"] == [{"text": "0 of 5 won, against 5 of 6 otherwise"}]

    t.history[uid].append(opened)  # the fake engine "fills" it
    r = await client.post("/v1/orders", json={"card_id": str(card.card_id)}, headers=th)
    assert r.status_code == 200
    mine = [x for x in t.tags if x.get("position_id") == opened.position_id]
    assert [x["pattern"] for x in mine] == ["revenge_trade"]

    cleared = (await client.post("/v1/habit-profile/clear", headers=th)).json()
    assert cleared["cleared"] == {"revenge_trade": 6}
    after = (await client.post("/v1/nudges", json=body, headers=th)).json()["nudges"]
    assert after[0]["pattern"] == "revenge_trade" and after[0]["cost"] is None


async def test_a_widened_stop_tags_the_open_position(world: World) -> None:
    client, th, uid, fake = await setup(world)
    now = world.clock.now
    pos = PastTrade(uuid4(), "GOLD", "long", now, None, 50_000, None, None, -1_000, None)
    world.store.state.t.history[uid] = [pos]
    r = await client.post("/v1/positions/GOLD/stop", json={"stop": "1970"}, headers=th)
    assert r.status_code == 200, r.text
    assert [x["pattern"] for x in world.store.state.t.tags] == ["widening_the_stop"]
    fake.direction = "tightened"
    await client.post("/v1/positions/GOLD/stop", json={"stop": "1985"}, headers=th)
    assert len(world.store.state.t.tags) == 1


async def test_fewer_tips_is_his_setting_and_quiets_that_pattern(world: World) -> None:
    client, th, uid, _ = await setup(world)
    stopped_out(world, uid)
    r = await client.put("/v1/nudges/preferences/revenge_trade", json={"fewer": True}, headers=th)
    assert r.status_code == 200 and r.json()["fewer"] is True
    assert any(a["action"] == "nudge.preference_changed" for a in world.store.state.audit)
    body = {"symbol": "GOLD", "side": "long", "risk_paise": 50_000}
    assert (await client.post("/v1/nudges", json=body, headers=th)).json()["nudges"] == []
    await client.put("/v1/nudges/preferences/revenge_trade", json={"fewer": False}, headers=th)
    shown = (await client.post("/v1/nudges", json=body, headers=th)).json()["nudges"]
    assert [n["pattern"] for n in shown] == ["revenge_trade"]


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/v1/nudges", {"symbol": "GOLD", "side": "long", "risk_paise": 1}),
        (
            "POST",
            "/v1/nudges/choice",
            {"card_id": str(uuid4()), "pattern": "late_night", "action": "cancel"},
        ),
        ("PUT", "/v1/nudges/preferences/late_night", {"fewer": True}),
    ],
)
async def test_every_nudge_route_needs_a_session_and_the_csrf_header(
    world: World, method: str, path: str, body: dict[str, Any]
) -> None:
    assert (await world.client.request(method, path, json=body)).status_code == 401
    client, _, _, _ = await setup(world)
    assert (await client.request(method, path, json=body)).status_code == 403
