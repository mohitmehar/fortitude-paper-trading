"""Admin approval, revocation, and the audit row that goes with each (Rule 6)."""

from __future__ import annotations

from uuid import UUID, uuid4

from api_helpers import World, invite_and_sign_in, sign_in

ADMIN_CALLS = [
    ("get", "/v1/admin/access-requests"),
    ("get", "/v1/admin/users"),
    ("post", f"/v1/admin/access-requests/{uuid4()}/approve"),
    ("post", f"/v1/admin/access-requests/{uuid4()}/decline"),
    ("post", f"/v1/admin/users/{uuid4()}/revoke"),
]


async def test_non_admin_is_refused_on_every_admin_endpoint(world: World, admin_id: UUID) -> None:
    headers = await sign_in(world, world.client, "founder@example.com")
    trader, th = await invite_and_sign_in(world, headers, world.client)
    for method, path in ADMIN_CALLS:
        r = await getattr(trader, method)(path, **({"headers": th} if method == "post" else {}))
        assert r.status_code == 403, path
    anon = world.client_for(ip="192.0.2.77")
    for method, path in ADMIN_CALLS:
        r = await getattr(anon, method)(path)
        assert r.status_code == 401, path


def _actions(world: World) -> list[str]:
    return [a["action"] for a in world.store.state.audit]


async def test_approve_decline_revoke_each_write_an_audit_row(world: World, admin_id: UUID) -> None:
    headers = await sign_in(world, world.client, "founder@example.com")
    _trader, _th = await invite_and_sign_in(world, headers, world.client)
    assert "admin.approve" in _actions(world)

    await world.client.post(
        "/v1/access-requests", json={"email": "no@example.com", "mobile": "9812345679"}
    )
    pending = (await world.client.get("/v1/admin/access-requests?status=pending")).json()
    rid = pending["requests"][0]["id"]
    mails_before = len(world.mailer.sent)
    declined = await world.client.post(f"/v1/admin/access-requests/{rid}/decline", headers=headers)
    assert declined.status_code == 200
    assert "admin.decline" in _actions(world)
    assert len(world.mailer.sent) == mails_before  # a decline sends nothing

    ravi = next(u for u in world.store.state.users.values() if u.email == "ravi@example.com")
    revoked = await world.client.post(f"/v1/admin/users/{ravi.id}/revoke", headers=headers)
    assert revoked.status_code == 200
    assert "admin.revoke" in _actions(world)
    # And the admin read of that user's account is in the access log he can read.
    assert any(
        r["user_id"] == ravi.id and r["purpose"].strip() for r in world.store.state.access_log
    )


async def test_revoke_ends_every_session_in_one_request(world: World, admin_id: UUID) -> None:
    headers = await sign_in(world, world.client, "founder@example.com")
    trader, _th = await invite_and_sign_in(world, headers, world.client)
    second = world.client_for(ip="192.0.2.90")
    await second.post(
        "/v1/auth/otp/send", json={"identifier": "ravi@example.com", "channel": "email"}
    )
    await second.post(
        "/v1/auth/otp/verify",
        json={"identifier": "ravi@example.com", "code": world.mailer.last_code()},
    )
    assert (await trader.get("/v1/me")).status_code == 200
    assert (await second.get("/v1/me")).status_code == 200

    ravi = next(u for u in world.store.state.users.values() if u.email == "ravi@example.com")
    assert (
        await world.client.post(f"/v1/admin/users/{ravi.id}/revoke", headers=headers)
    ).status_code == 200

    assert (await trader.get("/v1/me")).status_code == 401
    assert (await second.get("/v1/me")).status_code == 401
    # No new code is sent to a revoked account, and the reply looks the same.
    before = len(world.mailer.sent)
    r = await world.client_for(ip="192.0.2.91").post(
        "/v1/auth/otp/send", json={"identifier": "ravi@example.com", "channel": "email"}
    )
    assert r.status_code == 200
    assert len(world.mailer.sent) == before


async def test_a_failed_email_rolls_the_approval_back(world: World, admin_id: UUID) -> None:
    headers = await sign_in(world, world.client, "founder@example.com")
    await world.client.post(
        "/v1/access-requests", json={"email": "c@example.com", "mobile": "9812345673"}
    )
    rid = (await world.client.get("/v1/admin/access-requests")).json()["requests"][0]["id"]
    audits = len(world.store.state.audit)
    world.mailer.fail = True
    r = await world.client.post(f"/v1/admin/access-requests/{rid}/approve", headers=headers)
    assert r.status_code == 503
    assert len(world.store.state.audit) == audits  # no audit row for a change that did not happen
    assert world.store.state.requests[UUID(rid)]["status"] == "pending"
    assert world.store.state.invites == {}
    world.mailer.fail = False
    ok = await world.client.post(f"/v1/admin/access-requests/{rid}/approve", headers=headers)
    assert ok.status_code == 200


async def test_counter_reads_eight_of_ten_style(world: World, admin_id: UUID) -> None:
    headers = await sign_in(world, world.client, "founder@example.com")
    await invite_and_sign_in(world, headers, world.client)
    body = (await world.client.get("/v1/admin/access-requests")).json()
    assert body["traders"] == {"active": 1, "of": 10}


async def test_resend_replaces_the_old_invite(world: World, admin_id: UUID) -> None:
    headers = await sign_in(world, world.client, "founder@example.com")
    await world.client.post(
        "/v1/access-requests", json={"email": "d@example.com", "mobile": "9812345674"}
    )
    rid = (await world.client.get("/v1/admin/access-requests")).json()["requests"][0]["id"]
    await world.client.post(f"/v1/admin/access-requests/{rid}/approve", headers=headers)
    first = world.mailer.last_invite()
    await world.client.post(f"/v1/admin/access-requests/{rid}/approve", headers=headers)
    second = world.mailer.last_invite()
    anon = world.client_for(ip="192.0.2.99")
    assert (await anon.post("/v1/auth/invite/open", json={"invite": first})).status_code == 410
    assert (await anon.post("/v1/auth/invite/open", json={"invite": second})).status_code == 200


async def test_the_admin_cannot_revoke_themselves(world: World, admin_id: UUID) -> None:
    headers = await sign_in(world, world.client, "founder@example.com")
    r = await world.client.post(f"/v1/admin/users/{admin_id}/revoke", headers=headers)
    assert r.status_code == 409
