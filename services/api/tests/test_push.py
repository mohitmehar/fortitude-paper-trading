"""G10: web push setup. The transport is a fake; CI never reaches the network."""

from __future__ import annotations

from uuid import UUID

import pytest
from api_helpers import World, finish_onboarding, invite_and_sign_in, sign_in

from fortitude_api.pushsvc import validate_endpoint

GOOD = "https://fcm.googleapis.com/fcm/send/abc"
SUB = {"endpoint": GOOD, "keys": {"p256dh": "BPk", "auth": "au"}}


async def _trader(world: World, admin_id: UUID):  # type: ignore[no-untyped-def]
    headers = await sign_in(world, world.client, "founder@example.com")
    trader, th = await invite_and_sign_in(world, headers, world.client)
    await finish_onboarding(trader, th)
    return trader, th


async def test_subscribing_stores_the_device_and_sends_alerts_are_on(
    world: World, admin_id: UUID
) -> None:
    trader, th = await _trader(world, admin_id)
    r = await trader.post("/v1/push/subscriptions", json=SUB, headers=th)
    assert r.status_code == 201 and r.json()["sent"] == 1
    assert world.push.sent[0]["payload"]["body"] == "Alerts are on."
    # Payload carries a title, one line, a deep link: no secret, no cookie.
    assert set(world.push.sent[0]["payload"]) == {"title", "body", "deep_link"}
    devices = (await trader.get("/v1/me/settings")).json()["devices"]
    assert len(devices) == 1
    assert (await trader.get("/v1/me")).json()["alerts_banner"] is None


async def test_a_gone_device_is_removed(world: World, admin_id: UUID) -> None:
    trader, th = await _trader(world, admin_id)
    await trader.post("/v1/push/subscriptions", json=SUB, headers=th)
    world.push.outcome = "gone"
    r = await trader.post("/v1/push/test", headers=th)
    assert r.json() == {"sent": 0, "failed": 1}
    assert (await trader.get("/v1/me/settings")).json()["devices"] == []


async def test_five_failures_in_a_row_drop_a_device(world: World, admin_id: UUID) -> None:
    trader, th = await _trader(world, admin_id)
    await trader.post("/v1/push/subscriptions", json=SUB, headers=th)
    world.push.outcome = "failed"
    for _ in range(5):
        await trader.post("/v1/push/test", headers=th)
    assert (await trader.get("/v1/me/settings")).json()["devices"] == []


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://fcm.googleapis.com/x",
        "https://127.0.0.1/x",
        "https://evil.example/x",
        "https://fcm.googleapis.com.evil.example/x",
        "https://fcm.googleapis.com:8443/x",
    ],
)
async def test_endpoints_must_be_real_push_services(world: World, endpoint: str) -> None:
    assert not validate_endpoint(world.ctx, endpoint)


async def test_good_endpoints_pass(world: World) -> None:
    for ok in (
        GOOD,
        "https://updates.push.services.mozilla.com/wpush/v2/x",
        "https://web.push.apple.com/x",
        "https://wns2-par02p.notify.windows.com/x",
    ):
        assert validate_endpoint(world.ctx, ok)


async def test_a_bad_endpoint_is_refused(world: World, admin_id: UUID) -> None:
    trader, th = await _trader(world, admin_id)
    bad = {"endpoint": "https://internal.example/x", "keys": SUB["keys"]}
    r = await trader.post("/v1/push/subscriptions", json=bad, headers=th)
    assert r.status_code == 422


async def test_a_device_cannot_be_claimed_by_a_second_account(world: World, admin_id: UUID) -> None:
    trader, th = await _trader(world, admin_id)
    await trader.post("/v1/push/subscriptions", json=SUB, headers=th)
    world.store.add_user(email="other@example.com")
    other_client = world.client_for(ip="192.0.2.140")
    oh = await sign_in(world, other_client, "other@example.com")
    r = await other_client.post("/v1/push/subscriptions", json=SUB, headers=oh)
    assert r.status_code == 409


IPHONE_OLD = "Mozilla/5.0 (iPhone; CPU iPhone OS 16_3 like Mac OS X) AppleWebKit/605.1.15"
IPHONE_NEW = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) AppleWebKit/605.1.15"
ANDROID = "Mozilla/5.0 (Linux; Android 14) Chrome/120"


async def test_device_guidance(world: World, admin_id: UUID) -> None:
    trader, _th = await _trader(world, admin_id)

    old = (await trader.get("/v1/push/config", headers={"user-agent": IPHONE_OLD})).json()
    assert old["push_possible"] is False
    assert old["message"] == "Update iOS to 16.4 or later to get alerts on this phone."

    new = (await trader.get("/v1/push/config", headers={"user-agent": IPHONE_NEW})).json()
    assert new["push_possible"] is True and new["needs_install"] is True

    android = (await trader.get("/v1/push/config", headers={"user-agent": ANDROID})).json()
    assert android["platform"] == "android" and android["needs_install"] is False


async def test_denied_is_recorded_and_the_banner_shows(world: World, admin_id: UUID) -> None:
    trader, th = await _trader(world, admin_id)
    assert (await trader.get("/v1/me")).json()[
        "alerts_banner"
    ] == "Turn on alerts to approve trades on your phone"
    await trader.post("/v1/push/permission", json={"state": "denied"}, headers=th)
    events = [e for e in world.store.state.events if e["name"] == "push_permission"]
    assert events[-1]["props"] == {"state": "denied"}
    assert (await trader.get("/v1/me")).json()["alerts_banner"] is not None


async def test_dismissing_hides_the_banner_for_seven_days(world: World, admin_id: UUID) -> None:
    trader, th = await _trader(world, admin_id)
    await trader.post("/v1/push/permission", json={"state": "dismissed"}, headers=th)
    assert (await trader.get("/v1/me")).json()["alerts_banner"] is None
    world.clock.advance(days=8)
    assert (await trader.get("/v1/me")).json()["alerts_banner"] is not None
