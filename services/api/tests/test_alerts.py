"""The alerts centre (N1, N2) and rule 15: alerts show, they never approve."""

from __future__ import annotations

import re
from datetime import UTC, datetime, time, timedelta
from uuid import UUID

import httpx
import pytest
from api_helpers import World, finish_onboarding, invite_and_sign_in, sign_in
from fastapi import APIRouter, FastAPI

from fortitude_api import alerts, copy
from fortitude_api.alerts import chat_text, in_quiet_hours, push_payload, valid_deep_link
from fortitude_api.pushguard import CHANNELS, STOP_PATHS, PushOriginGuard, is_approval_path

IST_2AM = datetime(2026, 11, 8, 20, 30, tzinfo=UTC)  # 02:00 IST
IST_NOON = datetime(2026, 11, 9, 6, 30, tzinfo=UTC)  # 12:00 IST
IST_0705 = datetime(2026, 11, 9, 1, 35, tzinfo=UTC)  # 07:05 IST


@pytest.mark.parametrize(
    ("utc", "quiet"),
    [
        (datetime(2026, 11, 9, 17, 29, tzinfo=UTC), False),  # 22:59 IST
        (datetime(2026, 11, 9, 17, 30, tzinfo=UTC), True),  # 23:00 IST
        (datetime(2026, 11, 8, 20, 30, tzinfo=UTC), True),  # 02:00 IST
        (datetime(2026, 11, 9, 1, 29, tzinfo=UTC), True),  # 06:59 IST
        (datetime(2026, 11, 9, 1, 30, tzinfo=UTC), False),  # 07:00 IST
    ],
)
def test_quiet_hours_are_23_to_07_in_india(utc: datetime, quiet: bool) -> None:
    assert in_quiet_hours(utc, time(23, 0), time(7, 0)) is quiet


async def _trader_with_phone(w: World) -> UUID:
    uid = w.store.add_user(email="ravi@example.com")
    async with w.store.user(uid) as tx:
        await tx.upsert_prefs(
            decide_modes=("charts",),
            home_variant=None,
            quiet_start=None,
            quiet_end=None,
            now=w.clock(),
        )
        await tx.upsert_push(
            endpoint="https://fcm.googleapis.com/x",
            p256dh="k",
            auth="a",
            user_agent="t",
            now=w.clock(),
        )
    return uid


async def _raise(w: World, uid: UUID, **kw: object) -> UUID | None:
    async with w.store.user(uid) as tx:
        return await alerts.raise_alert(
            w.ctx,
            tx,
            kind="card_ready",
            title="Card ready",
            body="A card is waiting.",
            deep_link="/cards/abc",
            **kw,  # type: ignore[arg-type]
        )


async def test_an_alert_in_quiet_hours_is_held_not_dropped(world: World) -> None:
    uid = await _trader_with_phone(world)
    world.clock.now = IST_2AM
    aid = await _raise(world, uid)
    assert aid and world.push.sent == []
    async with world.store.user(uid) as tx:
        rows = await tx.list_alerts(10)
        assert [r.held for r in rows] == [True]
        # The centre shows it straight away, with a note.
        view = await alerts.list_alerts(world.ctx, tx, 10)
    assert view["alerts"][0]["held"] is True
    assert view["held_note"] == "1 alerts held during quiet hours"
    assert world.push.sent == []


async def test_held_alerts_go_out_when_the_window_ends(world: World) -> None:
    uid = await _trader_with_phone(world)
    world.clock.now = IST_2AM
    await _raise(world, uid)
    world.clock.now = IST_0705
    async with world.store.user(uid) as tx:
        assert await alerts.flush_held(world.ctx, tx) == 1
        assert await alerts.flush_held(world.ctx, tx) == 0
        row = (await tx.list_alerts(10))[0]
    assert not row.held and row.push_sent_at == IST_0705
    assert len(world.push.sent) == 1
    audit = [a["action"] for a in world.store.state.audit]
    assert audit.count("alert.raised") == 1 and audit.count("alert.released") == 1


async def test_what_a_run_asks_is_pushed_once_and_only_while_it_is_worth_it(world: World) -> None:
    """The engine writes the row and cannot push, so the worker's pass does."""
    uid = await _trader_with_phone(world)
    world.clock.now = IST_NOON

    async def engine_writes(kind: str, *, held: bool = False, age: int = 0) -> None:
        async with world.store.user(uid) as tx:
            await tx.insert_alert(
                kind=kind,
                severity="normal",
                ignores_quiet_hours=False,
                title="Gold: your strategy says buy",
                body="b",
                deep_link="/automate/review/1",
                payload={},
                held=held,
                now=IST_NOON - timedelta(minutes=age),
            )

    await engine_writes("strategy_signal")
    await engine_writes("strategy_signal", held=True)
    await engine_writes("strategy_exit", age=11)
    await engine_writes("daily_summary")
    async with world.store.user(uid) as tx:
        assert await alerts.push_unsent_runs(world.ctx, tx) == 1
        assert await alerts.push_unsent_runs(world.ctx, tx) == 0
    assert len(world.push.sent) == 1


async def test_a_held_alert_is_not_dropped_if_he_has_no_phone_yet(world: World) -> None:
    uid = world.store.add_user(email="ravi@example.com")
    async with world.store.user(uid) as tx:
        await tx.upsert_prefs(
            decide_modes=None,
            home_variant=None,
            quiet_start=None,
            quiet_end=None,
            now=world.clock(),
        )
    world.clock.now = IST_2AM
    await _raise(world, uid)
    world.clock.now = IST_0705
    async with world.store.user(uid) as tx:
        await alerts.flush_held(world.ctx, tx)
        rows = await tx.list_alerts(10)
    assert len(rows) == 1 and not rows[0].held and rows[0].push_sent_at is None


async def test_a_critical_alert_ignores_quiet_hours(world: World) -> None:
    uid = await _trader_with_phone(world)
    world.clock.now = IST_2AM
    await _raise(world, uid, critical=True)
    assert len(world.push.sent) == 1


async def test_a_repeat_with_the_same_key_is_one_alert(world: World) -> None:
    uid = await _trader_with_phone(world)
    world.clock.now = IST_NOON
    assert await _raise(world, uid, dedupe_key="k1")
    assert await _raise(world, uid, dedupe_key="k1") is None
    async with world.store.user(uid) as tx:
        assert len(await tx.list_alerts(10)) == 1


async def test_the_alert_row_and_its_audit_row_commit_together(world: World) -> None:
    uid = await _trader_with_phone(world)
    world.clock.now = IST_NOON
    async with world.store.user(uid) as tx:
        await alerts.raise_alert(world.ctx, tx, kind="x", title="t", body="b")
        raise_on_exit = RuntimeError("boom")
    del raise_on_exit
    before = len(world.store.state.audit)
    with pytest.raises(RuntimeError):
        async with world.store.user(uid) as tx:
            await alerts.raise_alert(world.ctx, tx, kind="y", title="t", body="b")
            raise RuntimeError("rolled back")
    assert len(world.store.state.audit) == before
    assert len(world.store.state.r.alerts[uid]) == 1


async def test_tapping_an_alert_opens_the_exact_card_and_marks_it_read(world: World) -> None:
    admin = world.store.add_user(email="founder@example.com", role="admin")
    ah = await sign_in(world, world.client, "founder@example.com")
    client, th = await invite_and_sign_in(world, ah, world.client)
    await finish_onboarding(client, th)
    uid = next(u.id for u in world.store.state.users.values() if u.email == "ravi@example.com")
    world.clock.now = IST_NOON
    aid = await _raise(world, uid)
    listing = (await client.get("/v1/alerts")).json()
    assert listing["unread"] == 1 and listing["alerts"][0]["link"] == "/cards/abc"
    opened = await client.get(f"/v1/alerts/{aid}")
    assert opened.status_code == 200 and opened.json()["open"] == "/cards/abc"
    assert (await client.get("/v1/alerts")).json()["unread"] == 0
    # Not someone else's, and not a made-up id.
    other = world.store.add_user(email="other@example.com")
    async with world.store.user(other) as tx:
        foreign = await alerts.raise_alert(world.ctx, tx, kind="x", title="t", body="b")
    assert (await client.get(f"/v1/alerts/{foreign}")).status_code == 404
    assert admin


# --- rule 15 ----------------------------------------------------------------


def test_a_push_carries_only_title_body_and_a_page_link() -> None:
    out = push_payload(title="Card ready", body="Open it.", deep_link="/cards/abc")
    assert set(out) == {"title", "body", "deep_link"}
    assert set(push_payload(title="a", body="b", deep_link=None)) == {"title", "body"}


@pytest.mark.parametrize(
    "link",
    [
        "/cards/abc/approve",
        "/v1/cards/abc/approve",
        "https://evil.example/x",
        "//evil",
        "/cards/../x",
        "/mandates/sign",
        "/limits/widen",
        "/cards/abc?approve=1",
    ],
)
def test_a_link_that_could_act_is_refused(link: str) -> None:
    assert not valid_deep_link(link)
    with pytest.raises(ValueError):
        push_payload(title="t", body="b", deep_link=link)


def test_the_page_links_alerts_use_are_accepted() -> None:
    for link in (
        "/home",
        "/alerts",
        "/cards/abc",
        "/orders/FT-1124-0047/why",
        "/summary/2026-11-09",
        "/positions/p1",
        "/automate/review/6a251d62-715c-46d0-9a3a-5f9d273131e0",
        None,
    ):
        assert valid_deep_link(link)


def test_a_chat_message_is_the_alert_a_link_and_the_stop_word() -> None:
    text = chat_text(title="Card ready", body="A card is waiting.", link="/cards/abc")
    assert "STOP" in text and "/cards/abc" in text
    assert "approve" not in text.lower() and "sign" not in text.lower()


def _app_with_approval_routes() -> FastAPI:
    app = FastAPI()
    router = APIRouter()
    hits: list[str] = []

    @router.post("/v1/cards/{card_id}/approve")
    async def approve(card_id: str) -> dict[str, bool]:
        hits.append(card_id)
        return {"ok": True}

    @router.post("/v1/mandates/sign")
    async def sign() -> dict[str, bool]:
        hits.append("sign")
        return {"ok": True}

    @router.put("/v1/limits")
    async def widen() -> dict[str, bool]:
        hits.append("limits")
        return {"ok": True}

    @router.post("/v1/stop")
    async def stop() -> dict[str, bool]:
        return {"ok": True}

    app.include_router(router)
    app.add_middleware(PushOriginGuard)
    app.state.hits = hits
    return app


@pytest.mark.parametrize("channel", sorted(CHANNELS))
async def test_no_approval_route_accepts_a_push_originated_request(channel: str) -> None:
    app = _app_with_approval_routes()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        for method, path in (
            ("POST", "/v1/cards/1/approve"),
            ("POST", "/v1/mandates/sign"),
            ("PUT", "/v1/limits"),
        ):
            by_header = await c.request(method, path, headers={"X-Fortitude-Channel": channel})
            by_link = await c.request(method, path + f"?src={channel}")
            assert by_header.status_code == by_link.status_code == 403, (method, path)
            assert by_header.json()["error"]["message"] == copy.ALERT_NOT_ACTION
        assert app.state.hits == []
        # The same request from the app itself is not touched by the guard.
        assert (await c.post("/v1/cards/1/approve")).status_code == 200


async def test_stop_is_the_one_thing_a_phone_channel_may_do() -> None:
    app = _app_with_approval_routes()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (
            await c.post("/v1/stop", headers={"X-Fortitude-Channel": "whatsapp"})
        ).status_code == 200


async def test_the_real_app_refuses_every_state_change_from_a_push(world: World) -> None:
    """Whatever a later module adds, the guard is installed on the whole app.

    ``STOP_PATHS`` is the single exemption, and it is asserted rather than
    skipped: K5 puts STOP on every push alert, so the guard has to let that one
    path through, and what stops a stranger pressing it is the session. Note
    which paths are *not* exempt - resume and close-all change state with a
    figure in front of him, so a push channel is refused them like any other.
    """
    app = world.client._transport.app  # type: ignore[attr-defined]
    unsafe = {"post", "put", "patch", "delete"}
    checked = 0
    exempted = 0
    for path, ops in app.openapi()["paths"].items():
        if not path.startswith("/v1/"):
            continue
        concrete = re.sub(r"\{[^}]+\}", "x", path)
        for method in set(ops) & unsafe:
            reply = await world.client.request(
                method.upper(), concrete, headers={"X-Fortitude-Channel": "push"}
            )
            if path in STOP_PATHS:
                # Through the guard and straight into the auth check, because
                # this client carries no session.
                assert reply.status_code == 401, (method, path)
                exempted += 1
                continue
            assert reply.status_code == 403, (method, path)
            assert reply.json()["error"]["code"] == "not_from_here"
            checked += 1
    assert exempted == 1, "STOP is the only path a phone channel may post to"
    assert checked > 10


def test_the_only_approval_shaped_routes_are_the_ones_named_here(world: World) -> None:
    """A new card or mandate approval route is a visible change in review.

    ``POST /v1/agent/mandate``, ``POST /v1/strategies/{slug}/switch-on`` and
    ``POST /v1/rules/{rule_id}/switch-on`` do sign something, from the app only;
    ``GET /v1/limits`` and ``GET /v1/agent/mandate`` read. Each is refused from a
    push or chat origin by the whole-app test above and by the cases below.

    The third is Module 8's "Run on paper" (spec 08, P3): it signs the same
    limits row and mandate for one of his own rules that the marketplace signs
    for a strategy, which is why it is named here as well.

    ``POST /v1/signals/{signal_id}/card`` builds the card for a trade a run is
    asking about (ADR 0015). It places nothing: the slide is ``POST /v1/orders``.
    """
    app = world.client._transport.app  # type: ignore[attr-defined]
    paths = list(app.openapi()["paths"])
    approvals = [
        p
        for p in paths
        if p.startswith("/v1/")
        and is_approval_path(p)
        and not p.startswith("/v1/admin/access-requests/")
    ]
    assert sorted(approvals) == [
        "/v1/agent/mandate",
        "/v1/limits",
        "/v1/signals/{signal_id}/card",
    ]
    signs = [
        (m, p)
        for p, ops in app.openapi()["paths"].items()
        for m in ops
        if m == "post" and p.startswith("/v1/") and ("switch-on" in p or p == "/v1/agent/mandate")
    ]
    assert sorted(signs) == [
        ("post", "/v1/agent/mandate"),
        ("post", "/v1/rules/{rule_id}/switch-on"),
        ("post", "/v1/strategies/{slug}/switch-on"),
    ]


@pytest.mark.parametrize("channel", sorted(CHANNELS))
async def test_signing_and_clearing_routes_refuse_a_push_origin(world: World, channel: str) -> None:
    from trader_helpers import row, seed_gold, trader

    client, th, _ = await trader(world)
    seed_gold(world)
    world.store.state.t.catalogue.append(row("gold", "Gold trend-follower"))
    sign = {"budget_rupees": 10_000, "confirm": True}
    mandate = {
        "event_types": ["FOMC"],
        "instruments": ["XAUTUSD"],
        "budget_rupees": 10_000,
        "confirm": True,
    }
    for path, body in (
        ("/v1/strategies/gold/switch-on", sign),
        ("/v1/agent/mandate", mandate),
        ("/v1/habit-profile/clear", None),
        ("/v1/rules/readback", {"text": "buy gold"}),
    ):
        by_header = await client.post(
            path, json=body, headers={**th, "X-Fortitude-Channel": channel}
        )
        by_link = await client.post(f"{path}?src={channel}", json=body, headers=th)
        assert by_header.status_code == by_link.status_code == 403, path
        assert by_header.json()["error"]["code"] == "not_from_here"
    t = world.store.state.t
    assert t.runs == [] and t.mandates == [] and t.limit_rows == []
