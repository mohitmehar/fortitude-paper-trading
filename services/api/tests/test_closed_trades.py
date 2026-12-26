"""``GET /v1/trades/closed``: the durable record of what each close gave, and today's result."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from api_helpers import World
from test_summary_export import trade, trader

from fortitude_api import closed
from fortitude_engine.orders.result import net_result_paise

NOW = datetime(2026, 11, 19, 9, 0, tzinfo=UTC)  # 14:30 IST


def _silver(**kw: object) -> object:
    base = trade(gross=10_000, fees=300, gst=54, funding=100, closed=NOW - timedelta(hours=1))
    return replace(base, trade_id=uuid4(), symbol="SLVONUSD", instrument="Silver", **kw)  # type: ignore[arg-type]


async def test_each_trade_carries_its_net_result_from_the_one_function(world: World) -> None:
    client, _th, uid = await trader(world)
    world.clock.now = NOW
    t = _silver(exit_reason="stop", close_order_id="FT-1119-0002-S")
    world.store.state.r.trades[uid] = [t]
    body = (await client.get("/v1/trades/closed")).json()  # type: ignore[attr-defined]
    [row] = body["trades"]
    assert row["net_paise"] == net_result_paise(realised=10_000, fees=300, gst=54, funding=100)
    assert row["net_paise"] == 9_546
    assert (row["fees_paise"], row["gst_paise"], row["funding_paise"]) == (300, 54, 100)
    assert row["display_name"] == "Silver" and row["note"] == "Tracks the SLV silver fund"
    assert row["closed_by"] == "stop_hit" and row["why_closed"] == "Its stop was hit."
    assert row["close_order_id"] == "FT-1119-0002-S"
    assert row["direction"] == "long"


def test_every_exit_reason_has_a_plain_reason() -> None:
    """0023's six exit reasons, each to what he did or what happened."""
    assert closed.closed_by("manual") == "own_tap"
    assert closed.closed_by("stop_button") == "close_all"
    assert closed.closed_by("stop") == "stop_hit"
    assert closed.closed_by("target") == "target_hit"
    assert closed.closed_by("forced") == "forced_close"
    assert closed.closed_by("reset") == "reset"
    assert closed.closed_by(None) == "other"
    for sentence in closed._WHY.values():
        assert sentence.endswith(".") and "delta" not in sentence.lower()


async def test_today_adds_the_days_closes_from_0000_utc_and_leaves_out_resets(
    world: World,
) -> None:
    client, _th, uid = await trader(world)
    world.clock.now = NOW
    day_start = datetime(2026, 11, 19, tzinfo=UTC)
    world.store.state.r.trades[uid] = [
        _silver(
            exit_reason="target",
            gross_paise=20_000,
            fees_paise=0,
            gst_paise=0,
            funding_paise=0,
            closed_at=day_start + timedelta(minutes=1),
        ),
        _silver(
            exit_reason="manual",
            gross_paise=-5_000,
            fees_paise=100,
            gst_paise=18,
            funding_paise=0,
            closed_at=day_start + timedelta(hours=2),
        ),
        # 05:29 IST: yesterday's trading day.
        _silver(
            exit_reason="manual", gross_paise=99_999, closed_at=day_start - timedelta(minutes=1)
        ),
        _silver(exit_reason="reset", gross_paise=77_777, closed_at=day_start + timedelta(hours=3)),
    ]
    body = (await client.get("/v1/trades/closed")).json()  # type: ignore[attr-defined]
    assert len(body["trades"]) == 4
    assert body["today"]["result_paise"] == 20_000 + (-5_000 - 100 - 18)
    assert body["today"]["trades"] == 2
    assert body["today"]["day_start"].startswith("2026-11-19T00:00:00")


async def test_nothing_closed_is_an_empty_list_and_a_zero_day(world: World) -> None:
    client, _th, _uid = await trader(world)
    world.clock.now = NOW
    body = (await client.get("/v1/trades/closed")).json()  # type: ignore[attr-defined]
    assert body["trades"] == [] and body["today"]["result_paise"] == 0


async def test_it_needs_a_session(world: World) -> None:
    assert (await world.client.get("/v1/trades/closed")).status_code == 401
