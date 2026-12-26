"""The daily summary (C3) and the trades CSV (C4)."""

from __future__ import annotations

import csv
import io
import re
from datetime import UTC, date, datetime
from uuid import UUID, uuid4

from api_helpers import World, finish_onboarding, invite_and_sign_in, sign_in

from fortitude_api import summary, trades
from fortitude_api.store import FillExportRow
from fortitude_api.store_reporting import ClosedTrade, DayActivity, OpenPosition

DAY = date(2026, 11, 9)
SEND_TIME = datetime(2026, 11, 9, 14, 30, tzinfo=UTC)  # 20:00 IST
QUIET_TIME = datetime(2026, 11, 9, 18, 0, tzinfo=UTC)  # 23:30 IST


def trade(
    *,
    gross: int,
    fees: int = 0,
    gst: int = 0,
    funding: int = 0,
    name: str | None = None,
    closed: datetime = SEND_TIME,
) -> ClosedTrade:
    return ClosedTrade(
        trade_id=uuid4(),
        order_id="FT-1109-0001",
        instrument="Gold",
        direction="long",
        opened_at=datetime(2026, 11, 9, 5, 0, tzinfo=UTC),
        closed_at=closed,
        entry_price="2650.5",
        exit_price="2661",
        contracts=3,
        leverage="3",
        fees_paise=fees,
        gst_paise=gst,
        funding_paise=funding,
        gross_paise=gross,
        exit_reason="target",
        mode="manual",
        strategy_name=name,
    )


async def trader(w: World) -> tuple[object, dict[str, str], UUID]:
    w.store.add_user(email="founder@example.com", role="admin")
    ah = await sign_in(w, w.client, "founder@example.com")
    client, th = await invite_and_sign_in(w, ah, w.client)
    await finish_onboarding(client, th)
    uid = next(u.id for u in w.store.state.users.values() if u.email == "ravi@example.com")
    return client, th, uid


def seed_day(w: World, uid: UUID) -> None:
    closed = [trade(gross=10_000, fees=300, gst=54, funding=100), trade(gross=-25_000, fees=200)]
    w.store.state.r.activity[uid] = DayActivity(
        closed=closed,
        open_positions=[OpenPosition("Silver", "short", 2, True, 500)],
        stopouts=1,
        alerts=0,
    )


# --- summary ----------------------------------------------------------------


async def test_net_is_gross_less_fees_gst_and_funding_to_the_paise(world: World) -> None:
    uid = world.store.add_user(email="ravi@example.com")
    seed_day(world, uid)
    world.clock.now = SEND_TIME
    async with world.store.user(uid) as tx:
        await summary.build_daily_summary(world.ctx, tx, DAY)
        row = await tx.get_summary(DAY)
    assert row is not None
    assert row.body["net_paise"] == (10_000 - 300 - 54 - 100) + (-25_000 - 200)
    assert row.body["closed_count"] == 2


async def test_running_the_job_twice_makes_one_summary_and_one_push(world: World) -> None:
    uid = world.store.add_user(email="ravi@example.com")
    seed_day(world, uid)
    async with world.store.user(uid) as tx:
        await tx.upsert_prefs(
            decide_modes=None,
            home_variant=None,
            quiet_start=None,
            quiet_end=None,
            now=world.clock(),
        )
        await tx.upsert_push(
            endpoint="https://fcm.googleapis.com/x",
            p256dh="k",
            auth="a",
            user_agent="t",
            now=world.clock(),
        )
    world.clock.now = SEND_TIME
    assert await summary.run_for_everyone(world.ctx, DAY) == 1
    assert await summary.run_for_everyone(world.ctx, DAY) == 0
    assert len(world.push.sent) == 1
    assert len(world.store.state.r.alerts[uid]) == 1


async def test_a_day_with_nothing_gets_no_summary(world: World) -> None:
    uid = world.store.add_user(email="ravi@example.com")
    world.clock.now = SEND_TIME
    async with world.store.user(uid) as tx:
        assert await summary.build_daily_summary(world.ctx, tx, DAY) is None
        assert await tx.get_summary(DAY) is None
    assert world.store.state.r.alerts.get(uid, []) == []


async def test_the_push_has_no_direction_and_no_target(world: World) -> None:
    uid = world.store.add_user(email="ravi@example.com")
    seed_day(world, uid)
    world.clock.now = SEND_TIME
    async with world.store.user(uid) as tx:
        await summary.build_daily_summary(world.ctx, tx, DAY)
        alert = (await tx.list_alerts(5))[0]
    assert alert.body == "Today: 2 trades closed, -₹157. 1 position open, protected."
    assert not re.search(r"\b(buy|sell|long|short|target|will|expect|should)\b", alert.body, re.I)
    assert alert.deep_link == "/summary/2026-11-09"


async def test_quiet_hours_over_the_send_time_store_it_but_do_not_push(world: World) -> None:
    uid = world.store.add_user(email="ravi@example.com")
    seed_day(world, uid)
    async with world.store.user(uid) as tx:
        await tx.upsert_prefs(
            decide_modes=None,
            home_variant=None,
            quiet_start=None,
            quiet_end=None,
            now=world.clock(),
        )
        await tx.upsert_push(
            endpoint="https://fcm.googleapis.com/x",
            p256dh="k",
            auth="a",
            user_agent="t",
            now=world.clock(),
        )
    world.clock.now = QUIET_TIME
    async with world.store.user(uid) as tx:
        await summary.build_daily_summary(world.ctx, tx, DAY)
        alert = (await tx.list_alerts(5))[0]
        assert not alert.held and alert.push_sent_at is None
        # Held alerts are released in the morning; this one is not one of them.
        assert await tx.held_alerts() == []
    assert world.push.sent == []


async def test_tapping_the_push_shows_the_same_figures(world: World) -> None:
    client, _, uid = await trader(world)
    seed_day(world, uid)
    world.clock.now = SEND_TIME
    async with world.store.user(uid) as tx:
        await summary.build_daily_summary(world.ctx, tx, DAY)
        stored = (await tx.get_summary(DAY)).body  # type: ignore[union-attr]
    page = (await client.get("/v1/summary/2026-11-09")).json()  # type: ignore[attr-defined]
    assert page["net_paise"] == stored["net_paise"] and page["closed_count"] == 2
    assert (await client.get("/v1/summary/2026-01-01")).status_code == 404  # type: ignore[attr-defined]


# --- export -----------------------------------------------------------------


def rows_of(data: bytes) -> list[list[str]]:
    assert data.startswith(b"\xef\xbb\xbf")
    return list(csv.reader(io.StringIO(data[3:].decode("utf-8"))))


def test_the_csv_matches_the_trades_to_the_paise() -> None:
    t = trade(gross=10_000, fees=300, gst=54, funding=100)
    rows = rows_of(trades.build_trades_csv([t]))
    assert tuple(rows[0]) == trades.TRADES_HEADER
    row = dict(zip(rows[0], rows[1], strict=True))
    assert row["net_result_inr"] == "95.46" and row["gross_result_inr"] == "100.00"
    assert row["fees_inr"] == "3.00" and row["gst_inr"] == "0.54" and row["funding_inr"] == "1.00"
    assert row["account_type"] == "paper"
    assert row["opened_at"].endswith("+05:30") and row["closed_at"].endswith("+05:30")


def test_a_negative_rupee_figure_is_a_number_not_escaped_text() -> None:
    row = dict(
        zip(*rows_of(trades.build_trades_csv([trade(gross=-25_000, fees=200)])), strict=True)
    )
    assert row["net_result_inr"] == "-252.00"


def test_a_strategy_named_like_a_formula_is_exported_as_text() -> None:
    rows = rows_of(trades.build_trades_csv([trade(gross=1, name="=SUM(A1)")]))
    assert dict(zip(rows[0], rows[1], strict=True))["strategy_name"] == "'=SUM(A1)"


def test_the_file_holds_no_secret() -> None:
    text = trades.build_trades_csv([trade(gross=1)]).decode("utf-8").lower()
    for word in ("token", "pepper", "csrf", "password", "session", "delta", "secret"):
        assert word not in text


async def test_download_range_log_event_and_rate_limit(world: World) -> None:
    client, _th, uid = await trader(world)
    world.store.state.r.trades[uid] = [
        trade(gross=1_000, closed=datetime(2026, 11, 3, 6, 0, tzinfo=UTC)),
        trade(gross=2_000, closed=datetime(2026, 11, 8, 6, 0, tzinfo=UTC)),
    ]
    world.store.state.r.open_count[uid] = 2
    page = (await client.get("/v1/export")).json()  # type: ignore[attr-defined]
    assert page["tax_note"].startswith("Fortitude does not work out tax.")
    assert page["open_note"] == "2 positions are still open."

    allrows = await client.get("/v1/export/trades.csv")  # type: ignore[attr-defined]
    assert allrows.status_code == 200 and len(rows_of(allrows.content)) == 3
    ranged = await client.get("/v1/export/trades.csv?from=2026-11-07&to=2026-11-09")  # type: ignore[attr-defined]
    assert len(rows_of(ranged.content)) == 2
    logged = [a for a in world.store.state.access_log if a["resource"].kind == "export"]
    assert len(logged) == 2 and all(a["user_id"] == uid for a in logged)
    assert [
        e["props"]["rows"] for e in world.store.state.events if e["name"] == "export_downloaded"
    ] == [2, 1]
    # 10 an hour.
    for _ in range(8):
        assert (await client.get("/v1/export/trades.csv")).status_code == 200  # type: ignore[attr-defined]
    assert (await client.get("/v1/export/trades.csv")).status_code == 429  # type: ignore[attr-defined]


async def test_no_closed_trades_offers_no_file_and_a_huge_range_is_refused(world: World) -> None:
    client, _, uid = await trader(world)
    empty = await client.get("/v1/export/trades.csv")  # type: ignore[attr-defined]
    assert (
        empty.status_code == 422
        and empty.json()["error"]["message"] == "No closed trades in this range."
    )
    world.store.state.r.trades[uid] = [trade(gross=1) for _ in range(5001)]
    big = await client.get("/v1/export/trades.csv")  # type: ignore[attr-defined]
    assert big.status_code == 422 and "5,000" in big.json()["error"]["message"]
    bad = await client.get("/v1/export/trades.csv?from=2026-11-09&to=2026-11-01")  # type: ignore[attr-defined]
    assert bad.status_code == 422
    assert not [a for a in world.store.state.access_log if a["resource"].kind == "export"]


async def test_the_fills_option_reuses_the_fills_file(world: World) -> None:
    client, _, uid = await trader(world)
    world.store.state.fills[uid] = [
        FillExportRow(
            datetime(2026, 11, 8, 6, 0, tzinfo=UTC),
            uuid4(),
            "Gold",
            "long",
            2,
            "2650.5",
            1234,
            "taker",
        )
    ]
    reply = await client.get("/v1/export/trades.csv?kind=fills")  # type: ignore[attr-defined]
    rows = rows_of(reply.content)
    assert rows[0][0] == "order_id" and rows[1][6] == "12.34"
