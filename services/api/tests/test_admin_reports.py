"""Admin health, AI cost, the kill switch and the bake-off readout (Z1-Z3)."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from api_helpers import World, finish_onboarding, invite_and_sign_in, sign_in

from fortitude_api import admin_reports
from fortitude_api.admin_reports import BAKEOFF_SQL, build_ai_cost, build_bakeoff, evaluate_health
from fortitude_api.store_reporting import AiCostRow, BakeoffRow, HealthInputs, TraderHealth

NOW = datetime(2026, 11, 9, 10, 0, tzinfo=UTC)
_SRC = Path(admin_reports.__file__).read_text(encoding="utf-8")


async def admin_client(w: World) -> tuple[Any, dict[str, str], UUID]:
    aid = w.store.add_user(email="founder@example.com", role="admin")
    return w.client, await sign_in(w, w.client, "founder@example.com"), aid


# --- who may ----------------------------------------------------------------


async def test_a_trader_is_refused_on_every_admin_endpoint(world: World) -> None:
    w = world
    w.store.add_user(email="founder@example.com", role="admin")
    ah = await sign_in(w, w.client, "founder@example.com")
    trader, th = await invite_and_sign_in(w, ah, w.client)
    await finish_onboarding(trader, th)
    app = trader._transport.app
    checked = 0
    for path, ops in app.openapi()["paths"].items():
        if not path.startswith("/v1/admin/"):
            continue
        concrete = re.sub(r"\{[^}]+\}", str(uuid4()), path)
        for method in ops:
            reply = await trader.request(
                method.upper(), concrete, headers=th, json={} if method != "get" else None
            )
            assert reply.status_code == 403, (method, path, reply.text)
            checked += 1
    assert checked >= 12
    # Signed out is refused too.
    assert (await w.client_for(ip="192.0.2.77").get("/v1/admin/health")).status_code == 401


# --- health -----------------------------------------------------------------


def inputs(**kw: Any) -> HealthInputs:
    base: dict[str, Any] = dict(
        unprotected_positions=0,
        heartbeats={
            "engine": NOW - timedelta(seconds=5),
            "worker": NOW - timedelta(seconds=30),
            "reconciler": NOW - timedelta(seconds=8),
            "feed:XAUUSD": NOW - timedelta(seconds=3),
        },
        fidelity_alerts=[],
        oldest_waiting_alert_at=None,
        devices_failing=0,
        causes_missing=0,
    )
    return HealthInputs(**{**base, **kw})


def status(report: dict[str, Any], key: str) -> str:
    return next(s["status"] for s in report["signals"] if s["key"] == key)  # type: ignore[no-any-return]


def test_a_clean_system_is_all_green() -> None:
    report = evaluate_health(inputs(), NOW)
    assert report["ok"] and report["refresh_seconds"] == 10


def test_an_unprotected_position_turns_it_red() -> None:
    assert status(evaluate_health(inputs(unprotected_positions=1), NOW), "unprotected") == "red"


def test_a_silent_engine_is_red_after_two_minutes_and_not_before() -> None:
    beats = inputs().heartbeats or {}
    assert (
        status(
            evaluate_health(
                inputs(heartbeats={**beats, "engine": NOW - timedelta(seconds=119)}), NOW
            ),
            "engine",
        )
        == "green"
    )
    stale = evaluate_health(
        inputs(heartbeats={**beats, "engine": NOW - timedelta(seconds=180)}), NOW
    )
    assert status(stale, "engine") == "red" and not stale["ok"]
    gone = {k: v for k, v in beats.items() if k != "engine"}
    assert status(evaluate_health(inputs(heartbeats=gone), NOW), "engine") == "red"


def test_price_age_and_reconcile_and_queue_bars() -> None:
    beats = inputs().heartbeats or {}
    old = evaluate_health(
        inputs(
            heartbeats={
                **beats,
                "feed:XAUUSD": NOW - timedelta(seconds=31),
                "reconciler": NOW - timedelta(seconds=31),
            },
            oldest_waiting_alert_at=NOW - timedelta(seconds=61),
        ),
        NOW,
    )
    assert status(old, "feed:XAUUSD") == "red" and status(old, "reconcile") == "red"
    assert status(old, "alert_queue") == "red"
    ok = evaluate_health(inputs(oldest_waiting_alert_at=NOW - timedelta(seconds=59)), NOW)
    assert status(ok, "alert_queue") == "green"


def test_a_missing_source_is_unknown_never_green() -> None:
    report = evaluate_health(
        inputs(heartbeats=None, causes_missing=None, fidelity_alerts=None), NOW
    )
    assert status(report, "engine") == "unknown" and status(report, "causes") == "unknown"
    assert report["fidelity_alerts"] is None and not report["ok"]


async def test_every_health_view_writes_an_access_log_row_per_trader(world: World) -> None:
    client, _, aid = await admin_client(world)
    t1 = world.store.add_user(email="a@example.com")
    t2 = world.store.add_user(email="b@example.com")
    world.store.state.r.health = inputs(
        traders=[TraderHealth(t1, "A", NOW, 1, 0, None), TraderHealth(t2, "B", None, 0, 0, None)]
    )
    reply = await client.get("/v1/admin/health")
    assert reply.status_code == 200
    rows = [a for a in world.store.state.access_log if a["accessor"].id == str(aid)]
    assert sorted(str(r["user_id"]) for r in rows) == sorted([str(t1), str(t2)])
    assert all(r["purpose"].strip() and r["accessor"].kind == "admin" for r in rows)
    body = reply.json()
    assert {t["name"] for t in body["traders"]} == {"A", "B"}
    # No free text a trader wrote is anywhere in the payload.
    assert "words" not in str(body).lower()


def test_log_access_refuses_an_empty_purpose() -> None:
    import asyncio

    from fortitude_core.audit import Accessor, Resource, log_access

    async def go() -> None:
        await log_access(
            None,
            user_id=uuid4(),
            accessor=Accessor("admin", "x"),  # type: ignore[arg-type]
            resource=Resource("user", "x"),
            purpose="  ",
        )

    with pytest.raises(ValueError):
        asyncio.run(go())


# --- AI cost ----------------------------------------------------------------

CAP, BAR = 5_000, 10_000


def test_ai_cost_sums_by_trader_and_task_and_marks_the_cap() -> None:
    a, b, c = uuid4(), uuid4(), uuid4()
    rows = [
        AiCostRow(a, "A", "readback", 1_000, 3_000, 9_000, 4),
        AiCostRow(a, "A", "agent_decision", 4_000, 5_000, 20_000, 2),
        AiCostRow(b, "B", "explain", 4_100, 4_100, 4_100, 1),
        AiCostRow(c, "C", "tagging", 100, 200, 300, 1),
    ]
    out = build_ai_cost(rows, CAP, BAR, active=3)
    by = {t["name"]: t for t in out["traders"]}
    assert by["A"]["today_paise"] == 5_000 and by["A"]["status"] == "red"
    assert by["A"]["cap_note"] == "At cap: ₹50 of ₹50"
    assert by["A"]["tasks"]["readback"]["week_paise"] == 3_000
    assert by["B"]["status"] == "amber" and by["C"]["status"] == "green"
    assert out["totals"]["week_paise"] == 3_000 + 5_000 + 4_100 + 200
    assert out["totals"]["per_active_trader_week_paise"] == 4_100
    assert out["totals"]["within_bar"] is True


async def test_ai_cost_uses_the_configured_cap_and_bar(world: World) -> None:
    client, _, _ = await admin_client(world)
    u = world.store.add_user(email="a@example.com")
    world.store.state.r.ai_rows = [AiCostRow(u, "A", "readback", 5_000, 5_000, 5_000, 1)]
    world.store.state.r.active_traders = 1
    body = (await client.get("/v1/admin/ai-cost")).json()
    assert body["daily_cap_paise"] == 5_000 and body["totals"]["bar_paise"] == 10_000
    assert body["traders"][0]["status"] == "red"


def test_the_ai_cost_path_never_asks_for_the_stored_output() -> None:
    src = (Path(admin_reports.__file__).parent / "store_pg_reporting.py").read_text(
        encoding="utf-8"
    )
    cost_sql = src[src.index("async def ai_cost_rows") : src.index("async def active_trader_count")]
    assert "output" not in cost_sql.replace("outcome", "")
    assert "output" not in BAKEOFF_SQL.replace("outcome", "")
    assert not hasattr(AiCostRow, "output")


# --- kill switch ------------------------------------------------------------


async def test_engage_alerts_every_trader_and_audits_in_the_same_transaction(world: World) -> None:
    client, ah, aid = await admin_client(world)
    t1 = world.store.add_user(email="a@example.com")
    t2 = world.store.add_user(email="b@example.com")
    # t2 is asleep: quiet hours do not matter to a critical alert.
    async with world.store.user(t2) as tx:
        await tx.upsert_prefs(
            decide_modes=None,
            home_variant=None,
            quiet_start=None,
            quiet_end=None,
            now=world.clock(),
        )
        await tx.upsert_push(
            endpoint="https://fcm.googleapis.com/y",
            p256dh="k",
            auth="a",
            user_agent="t",
            now=world.clock(),
        )
    world.clock.now = datetime(2026, 11, 8, 20, 30, tzinfo=UTC)  # 02:00 IST
    reply = await client.post("/v1/admin/kill", json={"reason": "checking"}, headers=ah)
    assert reply.status_code == 200 and reply.json()["traders_alerted"] == 2
    assert world.store.state.r.kill.engaged
    assert world.store.state.r.notifies == ["fortitude_stop"]
    for uid in (t1, t2):
        (alert,) = world.store.state.r.alerts[uid]
        assert alert["severity"] == "critical" and alert["ignores_quiet_hours"]
    assert len(world.push.sent) == 1  # the one trader with a phone, at 02:00
    audit = [a for a in world.store.state.audit if a["action"] == "kill.engaged"]
    assert (
        len(audit) == 1 and audit[0]["actor"].kind == "admin" and audit[0]["actor"].id == str(aid)
    )
    # The trader's banner.
    t1_client = world.client_for(ip="198.51.100.30")
    assert t1_client  # banner is read through the same flag below
    async with world.store.user(t1) as tx:
        assert await tx.global_kill_engaged() is True


async def test_if_the_alert_cannot_be_written_the_switch_is_not_engaged(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, ah, _ = await admin_client(world)
    from reporting_fakes import AdminReportingMixin

    async def boom(self: Any, **kw: Any) -> list[UUID]:
        raise RuntimeError("alerts table unavailable")

    monkeypatch.setattr(AdminReportingMixin, "alert_every_trader", boom)
    with pytest.raises(RuntimeError):
        await client.post("/v1/admin/kill", json={}, headers=ah)
    assert not world.store.state.r.kill.engaged
    assert not [a for a in world.store.state.audit if a["action"] == "kill.engaged"]


async def test_engaging_twice_is_already_engaged_and_release_needs_a_reason(world: World) -> None:
    client, ah, _ = await admin_client(world)
    world.store.add_user(email="a@example.com")
    assert (await client.post("/v1/admin/kill", json={}, headers=ah)).status_code == 200
    again = await client.post("/v1/admin/kill", json={}, headers=ah)
    assert again.status_code == 409 and again.json()["error"]["message"] == "Already engaged"
    assert len([a for a in world.store.state.audit if a["action"] == "kill.engaged"]) == 1
    for bad in ({}, {"reason": ""}, {"reason": "   "}):
        assert (
            await client.post("/v1/admin/kill/release", json=bad, headers=ah)
        ).status_code == 422
    assert world.store.state.r.kill.engaged
    ok = await client.post("/v1/admin/kill/release", json={"reason": "all clear"}, headers=ah)
    assert ok.status_code == 200 and not world.store.state.r.kill.engaged
    assert [a["action"] for a in world.store.state.audit if a["action"].startswith("kill.")] == [
        "kill.engaged",
        "kill.released",
    ]
    assert (
        await client.post("/v1/admin/kill/release", json={"reason": "x"}, headers=ah)
    ).status_code == 409


async def test_release_restarts_nothing_by_itself(world: World) -> None:
    client, ah, _ = await admin_client(world)
    await client.post("/v1/admin/kill", json={}, headers=ah)
    await client.post("/v1/admin/kill/release", json={"reason": "ok"}, headers=ah)
    # The module has no way to resume a strategy or agent: no such call exists to make.
    src = _SRC
    assert "resume" not in src.lower().replace("trading_resumed", "").replace(
        "trading_resumed_title", ""
    )


async def test_a_trader_sees_the_pause_banner_without_the_cause(world: World) -> None:
    client, ah, _ = await admin_client(world)
    w = world
    trader, th = await invite_and_sign_in(w, ah, client)
    await finish_onboarding(trader, th)
    assert (await trader.get("/v1/trading-status")).json()["paused"] is False
    await client.post("/v1/admin/kill", json={"reason": "secret internal reason"}, headers=ah)
    seen = (await trader.get("/v1/trading-status")).json()
    assert seen["paused"] and seen["banner"] == "Trading is paused by Fortitude"
    assert "secret internal reason" not in str(seen)
    alerts = (await trader.get("/v1/alerts")).json()
    assert alerts["paused"] and "secret internal reason" not in str(alerts)


# --- bake-off ---------------------------------------------------------------


def cell(mode: str, sp: str, **kw: Any) -> BakeoffRow:
    base: dict[str, Any] = dict(
        mode=mode,
        starting_point=sp,
        traders=0,
        started=0,
        completed=0,
        repeat_traders=0,
        clarity_n=0,
        clarity_avg=None,
        cards_shown=0,
        cards_expired=0,
        safety_incidents=0,
        untagged_events=0,
        ai_cost_paise=0,
        active_traders=10,
        fix_hours=None,
    )
    return BakeoffRow(**{**base, **kw})


START, END = datetime(2026, 11, 24, tzinfo=UTC), datetime(2026, 12, 7, 23, 59, 59, tzinfo=UTC)


def test_the_bars_and_the_n_below_three_rule() -> None:
    rows = [
        cell(
            "rules",
            "all",
            traders=6,
            started=10,
            completed=7,
            repeat_traders=4,
            clarity_n=5,
            clarity_avg="4.2",
            cards_shown=10,
            cards_expired=2,
            ai_cost_paise=60_000,
            fix_hours="3",
        ),
        cell("rules", "charts", traders=2, started=4, completed=1),
        cell("rules", "news", traders=3, started=6, completed=3),
    ]
    out = build_bakeoff(rows, START, END)
    rules = next(r for r in out["rows"] if r["mode"] == "rules")
    assert rules["bars"] == {
        "repeat_use": True,
        "completion": True,
        "clarity": True,
        "missed_approvals": True,
        "safety": True,
        "cost": True,
        "hours_to_fix": True,
    }
    assert not rules["flagged"]
    assert rules["cells"]["charts"]["completion"] == "n<3"
    assert rules["cells"]["news"]["completion"] == "0.50"
    assert rules["cells"]["all"]["completion"] == "0.70"
    # 60,000 paise over 10 active traders over ~2 weeks.
    assert rules["cells"]["all"]["ai_cost_per_active_trader_week_paise"] == "3000"
    empty = next(r for r in out["rows"] if r["mode"] == "agent")
    assert empty["no_data"] == "No data" and empty["bars"] is None


def test_two_failed_bars_or_a_safety_incident_flag_a_mode() -> None:
    two = build_bakeoff(
        [cell("chart", "all", traders=5, started=10, completed=2, repeat_traders=1)], START, END
    )
    assert next(r for r in two["rows"] if r["mode"] == "chart")["flagged"] is True
    safety = build_bakeoff(
        [
            cell(
                "manual",
                "all",
                traders=9,
                started=10,
                completed=9,
                repeat_traders=9,
                safety_incidents=1,
            )
        ],
        START,
        END,
    )
    assert next(r for r in safety["rows"] if r["mode"] == "manual")["flagged"] is True


def test_missing_tags_and_hours_are_said_out_loud() -> None:
    out = build_bakeoff(
        [cell("rules", "all", traders=3, started=3, completed=3, untagged_events=12)], START, END
    )
    assert out["warning"] == "12 events without a starting point"
    assert next(r for r in out["rows"] if r["mode"] == "rules")["hours_note"] == (
        "Hours to fix: not entered"
    )


def test_the_readout_is_one_select_with_ctes_and_no_app_side_joins() -> None:
    sql = re.sub(r"--[^\n]*", "", BAKEOFF_SQL).strip()
    assert ";" not in sql and sql.lower().startswith("with")
    assert len(re.findall(r"(?im)^select\b", sql)) >= 1
    for event in (
        "flow_started",
        "flow_completed",
        "clarity_answered",
        "card_shown",
        "card_expired",
        "safety_incident",
    ):
        assert event in sql


async def test_the_page_makes_one_query_and_a_range_is_passed_through(world: World) -> None:
    client, _ah, aid = await admin_client(world)
    world.store.add_user(email="a@example.com")
    world.store.state.r.bakeoff = [cell("rules", "all", traders=4, started=4, completed=4)]
    one = await client.get("/v1/admin/bakeoff?from=2026-11-24&to=2026-12-07")
    two = await client.get("/v1/admin/bakeoff?from=2026-12-01&to=2026-12-14")
    assert one.status_code == two.status_code == 200
    assert world.store.state.r.queries.count("bakeoff") == 2  # one per page, never more
    assert one.json()["from"] != two.json()["from"]
    assert [a for a in world.store.state.access_log if a["accessor"].id == str(aid)]
    csv_reply = await client.get("/v1/admin/bakeoff.csv")
    assert csv_reply.content.startswith(b"\xef\xbb\xbf") and b"rules,all" in csv_reply.content


async def test_fix_hours_are_stored_and_audited(world: World) -> None:
    client, ah, _ = await admin_client(world)
    reply = await client.put(
        "/v1/admin/bakeoff/fix-hours", json={"mode": "rules", "hours": "2.5"}, headers=ah
    )
    assert reply.status_code == 200
    assert world.store.state.r.fix_hours == {"rules": "2.5"}
    assert [a["action"] for a in world.store.state.audit][-1] == "admin.fix_hours"
    bad = await client.put(
        "/v1/admin/bakeoff/fix-hours", json={"mode": "news", "hours": "1"}, headers=ah
    )
    assert bad.status_code == 422


async def test_clarity_is_an_event_with_the_mode_on_it(world: World) -> None:
    client, ah, _ = await admin_client(world)
    trader, th = await invite_and_sign_in(world, ah, client)
    await finish_onboarding(trader, th)
    assert (
        await trader.post("/v1/clarity", json={"mode": "rules", "score": 5}, headers=th)
    ).status_code == 204
    ev = [e for e in world.store.state.events if e["name"] == "clarity_answered"]
    assert ev[0]["mode"] == "rules" and ev[0]["props"]["score"] == 5
    assert (
        await trader.post("/v1/clarity", json={"mode": "news", "score": 5}, headers=th)
    ).status_code == 422
    assert (
        await trader.post("/v1/clarity", json={"mode": "rules", "score": 6}, headers=th)
    ).status_code == 422
