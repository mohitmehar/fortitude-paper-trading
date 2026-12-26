"""G1 and G2: invite, approval, one-time code, session. Spec 03 acceptance tests."""

from __future__ import annotations

from uuid import UUID

from api_helpers import World, invite_and_sign_in, sign_in


async def test_request_approve_redeem_code_session_me(world: World, admin_id: UUID) -> None:
    headers = await sign_in(world, world.client, "founder@example.com")
    trader, _th = await invite_and_sign_in(world, headers, world.client)
    me = await trader.get("/v1/me")
    assert me.status_code == 200
    body = me.json()
    assert body["email"] == "ravi@example.com"
    assert body["role"] == "user"
    assert body["next_step"] == "notice"
    # The cookie is HttpOnly and the CSRF value rides in the body only.


async def test_invite_works_once(world: World, admin_id: UUID) -> None:
    headers = await sign_in(world, world.client, "founder@example.com")
    await invite_and_sign_in(world, headers, world.client)
    invite = world.mailer.sent[-2]["body"]  # the invite email, before the code email
    link = invite.split("/invite/")[1].split()[0]
    again = await world.client_for().post("/v1/auth/invite/open", json={"invite": link})
    assert again.status_code == 410
    assert again.json()["error"]["message"] == "This invite has expired. Ask for a new one."


async def test_invite_fails_after_72_hours(world: World, admin_id: UUID) -> None:
    headers = await sign_in(world, world.client, "founder@example.com")
    await world.client.post(
        "/v1/access-requests", json={"email": "a@example.com", "mobile": "9812345670"}
    )
    rid = (await world.client.get("/v1/admin/access-requests")).json()["requests"][0]["id"]
    await world.client.post(f"/v1/admin/access-requests/{rid}/approve", headers=headers)
    link = world.mailer.last_invite()
    world.clock.advance(hours=71)
    ok = await world.client_for().post("/v1/auth/invite/open", json={"invite": link})
    assert ok.status_code == 200
    world.clock.advance(hours=2)
    late = await world.client_for().post("/v1/auth/invite/open", json={"invite": link})
    assert late.status_code == 410


async def test_no_code_without_approval(world: World) -> None:
    await world.client.post(
        "/v1/access-requests", json={"email": "b@example.com", "mobile": "9812345671"}
    )
    sent = await world.client.post(
        "/v1/auth/otp/send", json={"identifier": "b@example.com", "channel": "email"}
    )
    assert sent.status_code == 200
    assert world.mailer.sent == []


async def _trader(world: World, admin_id: UUID):  # type: ignore[no-untyped-def]
    headers = await sign_in(world, world.client, "founder@example.com")
    return await invite_and_sign_in(world, headers, world.client)


async def test_code_is_single_use(world: World, admin_id: UUID) -> None:
    await _trader(world, admin_id)
    code = world.mailer.last_code()
    other = world.client_for(ip="192.0.2.50")
    again = await other.post(
        "/v1/auth/otp/verify", json={"identifier": "ravi@example.com", "code": code}
    )
    assert again.status_code == 400
    assert again.json()["error"]["message"] == "That code did not work. Ask for a new code."


async def test_expired_code_sends_a_new_one(world: World, admin_id: UUID) -> None:
    await _trader(world, admin_id)
    other = world.client_for(ip="192.0.2.51")
    await other.post(
        "/v1/auth/otp/send", json={"identifier": "ravi@example.com", "channel": "email"}
    )
    old = world.mailer.last_code()
    world.clock.advance(minutes=11)
    res = await other.post(
        "/v1/auth/otp/verify", json={"identifier": "ravi@example.com", "code": old}
    )
    assert res.status_code == 400
    assert res.json()["error"]["message"] == "That code expired. We sent a new one."
    fresh = world.mailer.last_code()
    ok = await other.post(
        "/v1/auth/otp/verify", json={"identifier": "ravi@example.com", "code": fresh}
    )
    assert ok.status_code == 200


async def test_five_wrong_tries_kill_the_code(world: World, admin_id: UUID) -> None:
    await _trader(world, admin_id)
    other = world.client_for(ip="192.0.2.52")
    await other.post(
        "/v1/auth/otp/send", json={"identifier": "ravi@example.com", "channel": "email"}
    )
    good = world.mailer.last_code()
    wrong = "000000" if good != "000000" else "111111"
    last = None
    for _ in range(5):
        last = await other.post(
            "/v1/auth/otp/verify", json={"identifier": "ravi@example.com", "code": wrong}
        )
    assert last is not None and last.status_code == 429
    assert last.json()["error"]["message"] == "Too many tries. Ask for a new code."
    dead = await other.post(
        "/v1/auth/otp/verify", json={"identifier": "ravi@example.com", "code": good}
    )
    assert dead.status_code == 429
    # A new code works again within the hourly limit.
    world.clock.advance(minutes=11)
    await other.post(
        "/v1/auth/otp/send", json={"identifier": "ravi@example.com", "channel": "email"}
    )
    ok = await other.post(
        "/v1/auth/otp/verify",
        json={"identifier": "ravi@example.com", "code": world.mailer.last_code()},
    )
    assert ok.status_code == 200


async def test_sixth_send_in_an_hour_is_refused(world: World, admin_id: UUID) -> None:
    await _trader(world, admin_id)  # one code already sent at invite redeem
    other = world.client_for(ip="192.0.2.53")
    statuses = []
    for _ in range(6):
        r = await other.post(
            "/v1/auth/otp/send", json={"identifier": "ravi@example.com", "channel": "email"}
        )
        statuses.append(r.status_code)
    assert statuses[:4] == [200, 200, 200, 200]
    assert statuses[4] == 429
    assert "Too many codes. Try again in" in r.json()["error"]["message"]
    assert "Retry-After" in r.headers


async def test_unknown_revoked_and_known_look_the_same(world: World, admin_id: UUID) -> None:
    await _trader(world, admin_id)
    world.store.add_user(email="gone@example.com")
    gone = next(u for u in world.store.state.users.values() if u.email == "gone@example.com")
    from api_fakes import UserRow

    world.store.state.users[gone.id] = UserRow(gone.id, gone.email, None, "G", "user", "revoked")
    bodies = []
    for who in ("ravi@example.com", "nobody@example.com", "gone@example.com"):
        r = await world.client_for(ip="192.0.2.60").post(
            "/v1/auth/otp/send", json={"identifier": who, "channel": "email"}
        )
        bodies.append((r.status_code, r.content))
    assert len({b for b in bodies}) == 1
    # And the same wrong-code answer for all three.
    answers = []
    for who in ("ravi@example.com", "nobody@example.com", "gone@example.com"):
        r = await world.client_for(ip="192.0.2.61").post(
            "/v1/auth/otp/verify", json={"identifier": who, "code": "123456"}
        )
        answers.append((r.status_code, r.content))
    assert len(set(answers)) == 1


async def test_session_lasts_30_days_and_logout_ends_it(world: World, admin_id: UUID) -> None:
    trader, _th = await _trader(world, admin_id)
    world.clock.advance(days=29)
    assert (await trader.get("/v1/me")).status_code == 200
    world.clock.advance(days=2)
    assert (await trader.get("/v1/me")).status_code == 401


async def test_logout_ends_the_session(world: World, admin_id: UUID) -> None:
    trader, th = await _trader(world, admin_id)
    assert (await trader.post("/v1/auth/logout", headers=th)).status_code == 204
    assert (await trader.get("/v1/me")).status_code == 401


async def test_writes_need_the_csrf_header(world: World, admin_id: UUID) -> None:
    trader, th = await _trader(world, admin_id)
    assert (await trader.post("/v1/me/notice-viewed")).status_code == 403
    assert (
        await trader.post("/v1/me/notice-viewed", headers={"X-Fortitude-CSRF": "x"})
    ).status_code == 403
    assert (await trader.post("/v1/me/notice-viewed", headers=th)).status_code == 204


async def test_foreign_origin_is_refused_before_sign_in(world: World) -> None:
    r = await world.client.post(
        "/v1/auth/otp/send",
        json={"identifier": "x@example.com", "channel": "email"},
        headers={"Origin": "https://evil.example"},
    )
    assert r.status_code == 403


async def test_phone_code_is_unavailable_without_a_provider(world: World, admin_id: UUID) -> None:
    r = await world.client.post(
        "/v1/auth/otp/send", json={"identifier": "9812345678", "channel": "phone"}
    )
    assert r.status_code == 409
    assert r.json()["error"]["message"] == "Try the email code instead."


async def test_phone_code_goes_by_sms_when_enabled(admin_id: UUID) -> None:
    import httpx
    from api_helpers import build_world

    from fortitude_api.main import create_app

    ctx, store, _clock, _mailer, sms, _push, _wallet = build_world({"SMS_OTP_ENABLED": "true"})
    uid = store.add_user(email="m@example.com", phone="+919812345678")
    app = create_app(ctx)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.1", 1)), base_url="http://test"
    ) as c:
        r = await c.post("/v1/auth/otp/send", json={"identifier": "9812345678", "channel": "phone"})
        assert r.status_code == 200
        assert len(sms.sent) == 1 and sms.sent[0]["to"] == "+919812345678"
        import re

        code = re.search(r"code (\d{6})", sms.sent[0]["body"]).group(1)  # type: ignore[union-attr]
        ok = await c.post("/v1/auth/otp/verify", json={"identifier": "+919812345678", "code": code})
        assert ok.status_code == 200
    assert uid


async def test_access_request_rate_limit_and_duplicates(world: World) -> None:
    body = {"email": "dup@example.com", "mobile": "9812345672"}
    first = await world.client.post("/v1/access-requests", json=body)
    second = await world.client.post("/v1/access-requests", json=body)
    assert first.json() == second.json()
    assert len(world.store.state.requests) == 1
    third = await world.client.post("/v1/access-requests", json=body)
    assert third.status_code == 202
    fourth = await world.client.post("/v1/access-requests", json=body)
    assert fourth.status_code == 429


async def test_someone_elses_mobile_is_refused_without_saying_whose(world: World) -> None:
    """The email is the identity; a number already on another account is refused."""
    world.store.add_user(email="asha@example.com", phone="+919812345673")
    r = await world.client.post(
        "/v1/access-requests", json={"email": "ravi@example.com", "mobile": "9812345673"}
    )
    assert r.status_code == 409
    error = r.json()["error"]
    assert error["code"] == "contact_in_use"
    assert "asha" not in error["message"].lower()
    assert not world.store.state.requests


async def test_access_request_validates_contact(world: World) -> None:
    r = await world.client.post(
        "/v1/access-requests", json={"email": "not-an-email", "mobile": "12345"}
    )
    assert r.status_code == 422
