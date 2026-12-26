"""G3, G4, G5, G6 and the settings that follow them."""

from __future__ import annotations

from uuid import UUID

import pytest
from api_helpers import World, finish_onboarding, invite_and_sign_in, sign_in

from fortitude_api import copy


async def _trader(world: World, admin_id: UUID):  # type: ignore[no-untyped-def]
    headers = await sign_in(world, world.client, "founder@example.com")
    return await invite_and_sign_in(world, headers, world.client)


async def test_gate_walks_notice_terms_decide_done(world: World, admin_id: UUID) -> None:
    trader, th = await _trader(world, admin_id)
    assert (await trader.get("/v1/me")).json()["next_step"] == "notice"
    await trader.post("/v1/me/notice-viewed", headers=th)
    assert (await trader.get("/v1/me")).json()["next_step"] == "terms"
    version = (await trader.get("/v1/terms")).json()["version"]
    r = await trader.post(
        "/v1/consents", json={"kind": "terms", "version": version, "accepted": True}, headers=th
    )
    assert r.json()["next_step"] == "decide"
    await trader.put("/v1/me/preferences", json={"decide": "news"}, headers=th)
    assert (await trader.get("/v1/me")).json()["next_step"] == "done"


async def test_me_carries_the_first_name_he_gave_and_no_more(world: World, admin_id: UUID) -> None:
    """Home greets him by the name from his access request; only its first word travels."""
    trader, _th = await _trader(world, admin_id)
    me = (await trader.get("/v1/me")).json()
    assert me["first_name"] == "Ravi"
    assert "display_name" not in me and "phone" not in me and "mobile" not in me


def test_first_name_is_the_first_word_or_nothing() -> None:
    from fortitude_api.onboarding import first_name

    assert first_name("Asha Rao") == "Asha"
    assert first_name("  Ravi  ") == "Ravi"
    assert first_name("") is None and first_name(None) is None
    assert first_name("asha@example.com") is None


async def test_app_routes_redirect_to_the_missing_step(world: World, admin_id: UUID) -> None:
    trader, th = await _trader(world, admin_id)
    for path in ("/v1/paper-account", "/v1/me/settings", "/v1/export/fills.csv"):
        r = await trader.get(path)
        assert r.status_code == 403, path
        assert r.json()["error"]["code"] == "gate"
        assert r.json()["error"]["next_step"] == "notice"
    reset = await trader.post("/v1/paper-account/reset", json={"confirm": True}, headers=th)
    assert reset.status_code == 403


async def test_terms_acceptance_is_versioned_logged_and_audited(
    world: World, admin_id: UUID
) -> None:
    trader, th = await _trader(world, admin_id)
    await trader.post("/v1/me/notice-viewed", headers=th)
    stale = await trader.post(
        "/v1/consents", json={"kind": "terms", "version": "terms-old", "accepted": True}, headers=th
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["message"] == "We updated the terms."
    version = world.ctx.config.terms_version
    body = {"kind": "terms", "version": version, "accepted": True}
    assert (await trader.post("/v1/consents", json=body, headers=th)).status_code == 200
    assert (await trader.post("/v1/consents", json=body, headers=th)).status_code == 200
    consents = [c for c in world.store.state.consents if c[1] == "terms"]
    assert len(consents) == 1 and consents[0][2] == version
    assert [a["action"] for a in world.store.state.audit].count("consent.accepted") == 1


async def test_decide_requires_the_terms(world: World, admin_id: UUID) -> None:
    trader, th = await _trader(world, admin_id)
    r = await trader.put("/v1/me/preferences", json={"decide": "charts"}, headers=th)
    assert r.status_code == 403


ROUTES = [
    ("charts", "gold_chart", "S12", "chart_trading", "S12"),
    ("news", "headlines", "S16", "news_view", "S16"),
    ("research", "research_view", "S16", "news_view", "S16"),
    ("link", "chart_trading", "S12", "chart_trading", "S12"),
    ("strategy", "strategy_marketplace", "S17", "strategy_on_paper", "S17"),
]


@pytest.mark.parametrize(("answer", "home", "home_screen", "first", "first_screen"), ROUTES)
async def test_each_answer_routes_per_the_table(
    world: World,
    admin_id: UUID,
    answer: str,
    home: str,
    home_screen: str,
    first: str,
    first_screen: str,
) -> None:
    trader, th = await _trader(world, admin_id)
    await finish_onboarding(trader, th, answer)
    me = (await trader.get("/v1/me")).json()
    assert me["route"] == {
        "home": home,
        "home_screen": home_screen,
        "first_trade": first,
        "first_trade_screen": first_screen,
    }
    prefs = next(iter(world.store.state.prefs.values()))
    assert prefs.decide_modes == (answer,)
    assert prefs.home_variant == home


async def test_decide_copy_is_exact(world: World) -> None:
    body = (await world.client.get("/v1/copy/decide")).json()
    assert (
        body["reassurance"]
        == "Don't worry, you can change this later. For now, let's get you started."
    )
    assert body["answers"] == ["charts", "news", "research", "link", "strategy"]


async def test_events_carry_starting_point_and_stated_preference(
    world: World, admin_id: UUID
) -> None:
    trader, th = await _trader(world, admin_id)
    await finish_onboarding(trader, th, "news")
    ev = next(e for e in world.store.state.events if e["name"] == "decide_answered")
    assert ev["starting_point"] == "news" and ev["stated_preference"] == ["news"]

    # Changing the answer: home changes, old events stay, starting point stays "news".
    await trader.put("/v1/me/preferences", json={"decide": "strategy"}, headers=th)
    me = (await trader.get("/v1/me")).json()
    assert me["route"]["home"] == "strategy_marketplace"
    assert me["starting_point"] == "news"
    events = [e for e in world.store.state.events if e["name"] == "decide_answered"]
    assert events[0]["stated_preference"] == ["news"]
    assert events[1]["stated_preference"] == ["strategy"]
    assert events[1]["starting_point"] == "news"


async def test_unbuilt_screen_falls_back_to_the_chart(admin_id: UUID) -> None:
    from fortitude_api.routing import home_route

    route, fell = home_route("strategy", ("S17",))
    assert fell and route["home_screen"] == "S12" and route["first_trade_screen"] == "S12"
    route, fell = home_route("charts", ("S17",))
    assert not fell


async def test_paper_account_is_25000_rupees_and_500_default_risk(
    world: World, admin_id: UUID
) -> None:
    trader, th = await _trader(world, admin_id)
    await finish_onboarding(trader, th)
    assert len(world.store.state.accounts) == 1
    acct = (await trader.get("/v1/paper-account")).json()
    assert acct == {"starting_paise": 2_500_000, "default_risk_paise": 50_000, "reset_count": 0}
    created = [e for e in world.store.state.events if e["name"] == "paper_account_created"]
    assert len(created) == 1
    assert created[0]["props"]["seconds_since_invite_opened"] >= 0


async def test_reset_needs_confirm_and_restores_the_amount(world: World, admin_id: UUID) -> None:
    trader, th = await _trader(world, admin_id)
    await finish_onboarding(trader, th)
    preview = await trader.post(
        "/v1/paper-account/reset", json={"amount_rupees": 50_000}, headers=th
    )
    assert preview.json()["needs_confirm"] is True
    assert world.store.state.accounts[next(iter(world.store.state.accounts))].reset_count == 0
    done = await trader.post(
        "/v1/paper-account/reset", json={"amount_rupees": 50_000, "confirm": True}, headers=th
    )
    body = done.json()
    assert body["starting_paise"] == 5_000_000 and body["default_risk_paise"] == 100_000
    assert body["reset_count"] == 1
    assert world.store.state.resets[0]["old"] == 2_500_000
    assert "paper_account.reset" in [a["action"] for a in world.store.state.audit]


@pytest.mark.parametrize("rupees", [9_000, 10_500, 1_000_001, 2_000_000])
async def test_reset_refuses_amounts_off_the_grid(
    world: World, admin_id: UUID, rupees: int
) -> None:
    trader, th = await _trader(world, admin_id)
    await finish_onboarding(trader, th)
    r = await trader.post(
        "/v1/paper-account/reset", json={"amount_rupees": rupees, "confirm": True}, headers=th
    )
    assert r.status_code == 422
    assert r.json()["error"]["message"] == copy.BAD_AMOUNT


async def test_reset_with_open_positions_lists_them_first(world: World, admin_id: UUID) -> None:
    from fortitude_api.wallet import OpenPosition, ResetPreview, ResetResult

    class Wallet:
        closed = 0

        async def open_wallet(self, user_id: UUID, starting_paise: int) -> None: ...

        async def preview_reset(self, user_id: UUID) -> ResetPreview:
            return ResetPreview(
                (OpenPosition("Gold, up", -20_000), OpenPosition("Silver, down", -11_000))
            )

        async def reset_wallet(self, user_id: UUID, starting_paise: int) -> ResetResult:
            Wallet.closed += 1
            return ResetResult(2, -31_000)

    world.ctx.wallet = Wallet()  # type: ignore[assignment]
    trader, th = await _trader(world, admin_id)
    await finish_onboarding(trader, th)
    first = (
        await trader.post("/v1/paper-account/reset", json={"confirm": True}, headers=th)
    ).json()
    assert first["needs_position_confirm"] is True
    assert first["result_paise"] == -31_000 and len(first["open_positions"]) == 2
    assert Wallet.closed == 0
    final = await trader.post(
        "/v1/paper-account/reset", json={"confirm": True, "confirm_positions": True}, headers=th
    )
    assert final.json()["positions_closed"] == 2 and Wallet.closed == 1


async def test_reset_is_refused_while_prices_are_stale(world: World, admin_id: UUID) -> None:
    from fortitude_api.wallet import ResetPreview

    class Wallet:
        async def open_wallet(self, user_id: UUID, starting_paise: int) -> None: ...

        async def preview_reset(self, user_id: UUID) -> ResetPreview:
            return ResetPreview(blocked="stale_price", price_age_seconds=40)

    world.ctx.wallet = Wallet()  # type: ignore[assignment]
    trader, th = await _trader(world, admin_id)
    await finish_onboarding(trader, th)
    r = await trader.post("/v1/paper-account/reset", json={"confirm": True}, headers=th)
    assert r.status_code == 409
    assert r.json()["error"]["message"] == "Prices are 40 seconds old. Try again shortly."


async def test_account_opens_even_when_the_wallet_port_is_down_is_not_swallowed(
    world: World, admin_id: UUID
) -> None:
    """If the wallet cannot open, the whole answer rolls back: no half-made account."""

    class Broken:
        async def open_wallet(self, user_id: UUID, starting_paise: int) -> None:
            raise RuntimeError("wallet down")

    world.ctx.wallet = Broken()  # type: ignore[assignment]
    trader, th = await _trader(world, admin_id)
    await trader.post("/v1/me/notice-viewed", headers=th)
    version = world.ctx.config.terms_version
    await trader.post(
        "/v1/consents", json={"kind": "terms", "version": version, "accepted": True}, headers=th
    )
    with pytest.raises(RuntimeError):
        await trader.put("/v1/me/preferences", json={"decide": "charts"}, headers=th)
    assert world.store.state.accounts == {}
    assert world.store.state.prefs == {}


async def test_quiet_hours_persist_and_audit(world: World, admin_id: UUID) -> None:
    trader, th = await _trader(world, admin_id)
    await finish_onboarding(trader, th)
    ok = await trader.put("/v1/me/quiet-hours", json={"start": "22:30", "end": "06:00"}, headers=th)
    assert ok.json() == {"start": "22:30", "end": "06:00"}
    s = (await trader.get("/v1/me/settings")).json()
    assert s["quiet_hours"] == {"start": "22:30", "end": "06:00"}
    assert "settings.changed" in [a["action"] for a in world.store.state.audit]
    bad = await trader.put(
        "/v1/me/quiet-hours", json={"start": "22:15", "end": "06:00"}, headers=th
    )
    assert bad.status_code == 422
    same = await trader.put(
        "/v1/me/quiet-hours", json={"start": "22:00", "end": "22:00"}, headers=th
    )
    assert same.status_code == 422


async def test_sign_out_one_device_leaves_the_other(world: World, admin_id: UUID) -> None:
    trader, th = await _trader(world, admin_id)
    await finish_onboarding(trader, th)
    second = world.client_for(ip="192.0.2.120")
    await second.post(
        "/v1/auth/otp/send", json={"identifier": "ravi@example.com", "channel": "email"}
    )
    await second.post(
        "/v1/auth/otp/verify",
        json={"identifier": "ravi@example.com", "code": world.mailer.last_code()},
    )
    sessions = (await trader.get("/v1/me/settings")).json()["sessions"]
    assert len(sessions) == 2
    other = next(s for s in sessions if not s["current"])
    assert (await trader.delete(f"/v1/me/sessions/{other['id']}", headers=th)).status_code == 204
    assert (await second.get("/v1/me")).status_code == 401
    assert (await trader.get("/v1/me")).status_code == 200


async def test_a_fourth_device_ends_the_oldest(world: World, admin_id: UUID) -> None:
    trader, _th = await _trader(world, admin_id)
    clients = [trader]
    for i in range(3):
        world.clock.advance(minutes=1)
        c = world.client_for(ip=f"192.0.2.{130 + i}")
        await c.post(
            "/v1/auth/otp/send", json={"identifier": "ravi@example.com", "channel": "email"}
        )
        await c.post(
            "/v1/auth/otp/verify",
            json={"identifier": "ravi@example.com", "code": world.mailer.last_code()},
        )
        clients.append(c)
    assert (await clients[0].get("/v1/me")).status_code == 401
    assert (await clients[3].get("/v1/me")).status_code == 200


async def test_access_log_shows_the_trader_who_looked(world: World, admin_id: UUID) -> None:
    headers = await sign_in(world, world.client, "founder@example.com")
    trader, th = await invite_and_sign_in(world, headers, world.client)
    await finish_onboarding(trader, th)
    await world.client.get("/v1/admin/users")
    entries = (await trader.get("/v1/me/access-log")).json()["entries"]
    assert entries and entries[0]["who"] == "admin" and entries[0]["why"]


async def test_csv_export_escapes_formulas_and_logs_the_download(
    world: World, admin_id: UUID
) -> None:
    from datetime import UTC, datetime
    from uuid import uuid4

    from fortitude_api.store import FillExportRow

    trader, th = await _trader(world, admin_id)
    await finish_onboarding(trader, th)
    uid = next(iter(world.store.state.accounts))
    world.store.state.fills[uid] = [
        FillExportRow(
            datetime(2026, 11, 9, 5, 0, tzinfo=UTC),
            uuid4(),
            "=HYPERLINK(1)",
            "long",
            3,
            "2650.5",
            1234,
            "taker",
        )
    ]
    r = await trader.get("/v1/export/fills.csv")
    assert r.status_code == 200
    assert r.content.startswith(b"\xef\xbb\xbf")
    text = r.content.decode("utf-8-sig")
    assert "'=HYPERLINK(1)" in text
    assert "12.34" in text and "+05:30" in text and ",paper" in text
    assert any(a["resource"].kind == "export" for a in world.store.state.access_log)


async def test_real_money_request_gets_the_exact_sentence(world: World) -> None:
    r = await world.client.get("/v1/real-money")
    assert r.json()["message"] == "Fortitude is paper trading only: no real money."
