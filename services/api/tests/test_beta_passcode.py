"""The shared beta passcode (owner-accepted, beta only): who it lets in, and who not.

Off by default. When on, it stands in for the emailed code for an active,
approved trader whose role is ``user`` - never for an admin - through the same
route, throttles and audit as a code. The passcode is generated per test run,
so no value is committed (rule 12).
"""

from __future__ import annotations

import logging
import re
import secrets
from collections.abc import AsyncIterator
from uuid import UUID

import httpx
import pytest
import structlog
from api_helpers import World, build_world, finish_onboarding, invite_and_sign_in, sign_in

from fortitude_api.auth import passcode_matches
from fortitude_api.config import load_api_config
from fortitude_api.main import create_app
from fortitude_core.config import ConfigError
from fortitude_core.logging import configure_logging

ENV_BASE = {
    "FORTITUDE_ENV": "local",
    "SERVICE_NAME": "api",
    "DATABASE_URL_APP": "postgresql+psycopg://fortitude_app@localhost/test",
    "OTP_PEPPER": "unit-test-pepper",
}

PASSCODE = "beta-" + secrets.token_urlsafe(9)

TRADER = "ravi@example.com"


async def _world(extra: dict[str, str]) -> AsyncIterator[World]:
    ctx, store, clock, mailer, sms, push, wallet = build_world(extra)
    app = create_app(ctx)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.7", 1234)),
        base_url="http://test",
    ) as client:
        yield World(ctx, store, clock, mailer, sms, push, client, wallet)


@pytest.fixture
async def pworld() -> AsyncIterator[World]:
    """A world with the beta passcode switched on, and an admin."""
    async for w in _world({"BETA_PASSCODE_ENABLED": "true", "BETA_PASSCODE": PASSCODE}):
        w.store.add_user(email="founder@example.com", role="admin")
        yield w


async def _request(w: World, email: str = TRADER) -> str:
    r = await w.client.post(
        "/v1/access-requests", json={"email": email, "mobile": "9812345678", "name": "Ravi"}
    )
    assert r.status_code == 202
    pending = (await w.client.get("/v1/admin/access-requests")).json()["requests"]
    return str(next(p["id"] for p in pending if p["email"] == email))


async def _approve(w: World, admin_headers: dict[str, str], email: str = TRADER) -> httpx.Response:
    rid = await _request(w, email)
    return await w.client.post(f"/v1/admin/access-requests/{rid}/approve", headers=admin_headers)


async def _passcode(
    w: World, email: str, typed: str = PASSCODE, ip: str = "198.51.100.9"
) -> httpx.Response:
    trader = w.client_for(ip=ip)
    return await trader.post("/v1/auth/otp/verify", json={"identifier": email, "code": typed})


# ---------------------------------------------------------------------------
# Who it lets in
# ---------------------------------------------------------------------------


async def test_an_approved_trader_signs_in_with_the_passcode_right_after_approval(
    pworld: World,
) -> None:
    w = pworld
    admin_headers = await sign_in(w, w.client, "founder@example.com")
    mails_before = len(w.mailer.sent)
    approved = await _approve(w, admin_headers)
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["status"] == "approved"
    assert body["delivery"] == "passcode" and body["account_ready"] is True
    # No invite email: there is nothing that could carry it.
    assert len(w.mailer.sent) == mails_before

    trader = w.client_for(ip="198.51.100.9")
    r = await trader.post("/v1/auth/otp/verify", json={"identifier": TRADER, "code": PASSCODE})
    assert r.status_code == 200, r.text
    assert r.json()["next_step"] == "notice"
    headers = {"X-Fortitude-CSRF": r.json()["csrf"]}
    # The same session as a code gives: 30 days, http-only, and CSRF on writes.
    cookie = r.headers["set-cookie"]
    assert "HttpOnly" in cookie and f"Max-Age={30 * 86_400}" in cookie
    assert (await trader.get("/v1/me")).status_code == 200
    assert (await trader.post("/v1/me/notice-viewed")).status_code == 403
    await finish_onboarding(trader, headers)

    # Approval and redemption are audited, and so is the passcode sign-in.
    actions = [(a["action"], a["inputs"].get("channel")) for a in w.store.state.audit]
    assert ("admin.approve", None) in actions
    assert ("invite.redeemed", "passcode") in actions
    assert ("session.created", "passcode") in actions


async def test_the_passcode_works_again_on_a_later_visit(pworld: World) -> None:
    w = pworld
    admin_headers = await sign_in(w, w.client, "founder@example.com")
    await _approve(w, admin_headers)
    assert (await _passcode(w, TRADER)).status_code == 200
    assert (await _passcode(w, TRADER, ip="198.51.100.10")).status_code == 200
    # Surrounding spaces from a paste are forgiven; the case is not.
    assert (await _passcode(w, TRADER, typed=f" {PASSCODE} ")).status_code == 200
    assert (await _passcode(w, TRADER, typed=PASSCODE.upper())).status_code == 400


async def test_an_invite_link_trader_can_also_use_it() -> None:
    """Approved before the switch, through the link: still an approved trader."""
    async for off in _world({}):
        off.store.add_user(email="founder@example.com", role="admin")
        headers = await sign_in(off, off.client, "founder@example.com")
        await invite_and_sign_in(off, headers, off.client)
        # Same store, now read by an api with the passcode on.
        ctx, *_ = build_world({"BETA_PASSCODE_ENABLED": "true", "BETA_PASSCODE": PASSCODE})
        on_ctx = type(off.ctx)(
            config=ctx.config,
            store=off.store,
            mailer=off.mailer,
            sms=off.sms,
            push=off.push,
            wallet=off.wallet,
            clock=off.clock,
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(on_ctx), client=("198.51.100.20", 1)),
            base_url="http://test",
        ) as c:
            r = await c.post("/v1/auth/otp/verify", json={"identifier": TRADER, "code": PASSCODE})
            assert r.status_code == 200, r.text


# ---------------------------------------------------------------------------
# Who it does not
# ---------------------------------------------------------------------------


async def test_an_admin_never_signs_in_with_the_passcode(pworld: World) -> None:
    w = pworld
    r = await _passcode(w, "founder@example.com")
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "bad_code"
    # Even with a live code waiting for him.
    await w.client_for(ip="192.0.2.5").post(
        "/v1/auth/otp/send", json={"identifier": "founder@example.com", "channel": "email"}
    )
    r = await _passcode(w, "founder@example.com")
    assert r.status_code == 400
    assert not any(a["action"] == "session.created" for a in w.store.state.audit)
    # The emailed code still works for him.
    ok = await w.client.post(
        "/v1/auth/otp/verify",
        json={"identifier": "founder@example.com", "code": w.mailer.last_code()},
    )
    assert ok.status_code == 200


async def test_an_unknown_address_gets_the_same_refusal_as_a_wrong_passcode(
    pworld: World,
) -> None:
    w = pworld
    admin_headers = await sign_in(w, w.client, "founder@example.com")
    await _approve(w, admin_headers)
    unknown = await _passcode(w, "nobody@example.com", ip="192.0.2.30")
    wrong = await _passcode(w, TRADER, typed="not-the-passcode", ip="192.0.2.31")
    assert unknown.status_code == wrong.status_code == 400
    assert unknown.json() == wrong.json()


async def test_a_pending_request_cannot_use_it(pworld: World) -> None:
    w = pworld
    await sign_in(w, w.client, "founder@example.com")
    await _request(w)  # asked, not approved
    r = await _passcode(w, TRADER)
    assert r.status_code == 400


async def test_a_declined_request_cannot_use_it(pworld: World) -> None:
    w = pworld
    admin_headers = await sign_in(w, w.client, "founder@example.com")
    rid = await _request(w)
    declined = await w.client.post(
        f"/v1/admin/access-requests/{rid}/decline", headers=admin_headers
    )
    assert declined.status_code == 200
    assert (await _passcode(w, TRADER)).status_code == 400


async def test_a_revoked_trader_cannot_use_it(pworld: World) -> None:
    w = pworld
    admin_headers = await sign_in(w, w.client, "founder@example.com")
    await _approve(w, admin_headers)
    ravi = next(u for u in w.store.state.users.values() if u.email == TRADER)
    revoked = await w.client.post(f"/v1/admin/users/{ravi.id}/revoke", headers=admin_headers)
    assert revoked.status_code == 200
    assert (await _passcode(w, TRADER)).status_code == 400


async def test_it_is_refused_when_the_feature_is_off(world: World, admin_id: UUID) -> None:
    headers = await sign_in(world, world.client, "founder@example.com")
    await invite_and_sign_in(world, headers, world.client)
    r = await _passcode(world, TRADER)
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "bad_code"


@pytest.mark.parametrize(
    "env",
    [
        {},
        {"BETA_PASSCODE": PASSCODE},  # set, but not enabled
        {"BETA_PASSCODE_ENABLED": "true"},  # enabled, but no passcode
        {"BETA_PASSCODE_ENABLED": "false", "BETA_PASSCODE": PASSCODE},
    ],
)
def test_it_is_off_unless_both_settings_are_given(env: dict[str, str]) -> None:
    cfg = load_api_config({**ENV_BASE, **env})
    assert cfg.beta_passcode_on is False
    assert passcode_matches(cfg, PASSCODE) is False


def test_a_short_or_spaced_passcode_refuses_to_start_without_echoing_it() -> None:
    for bad in ("short1", "has a space"):
        with pytest.raises(ConfigError) as caught:
            load_api_config({**ENV_BASE, "BETA_PASSCODE_ENABLED": "true", "BETA_PASSCODE": bad})
        assert bad not in str(caught.value)


def test_only_a_keyed_hash_is_held() -> None:
    cfg = load_api_config({**ENV_BASE, "BETA_PASSCODE_ENABLED": "true", "BETA_PASSCODE": PASSCODE})
    assert cfg.beta_passcode_on
    assert PASSCODE not in repr(cfg)
    assert PASSCODE.encode() not in cfg.beta_passcode_hash
    assert len(cfg.beta_passcode_hash) == 32


async def test_wrong_guesses_are_throttled_per_address_and_then_the_right_one_too(
    pworld: World,
) -> None:
    w = pworld
    admin_headers = await sign_in(w, w.client, "founder@example.com")
    await _approve(w, admin_headers)
    limit = w.ctx.config.otp_max_attempts
    codes = []
    for i in range(limit):
        r = await _passcode(w, TRADER, typed=f"wrong-guess-{i}", ip=f"192.0.2.{40 + i}")
        codes.append(r.status_code)
    assert codes[-1] == 429 and set(codes[:-1]) == {400}
    # Locked: even the right passcode, from a fresh address, waits.
    r = await _passcode(w, TRADER, ip="192.0.2.99")
    assert r.status_code == 429
    w.clock.advance(seconds=w.ctx.config.otp_ttl_seconds + 1)
    assert (await _passcode(w, TRADER, ip="192.0.2.99")).status_code == 200


async def test_one_address_cannot_spray_passcodes_across_accounts(pworld: World) -> None:
    w = pworld
    ip_limit = w.ctx.config.otp_max_verifies_per_ip_hour
    attacker = w.client_for(ip="192.0.2.200")
    last = None
    for i in range(ip_limit + 1):
        last = await attacker.post(
            "/v1/auth/otp/verify", json={"identifier": f"u{i}@example.com", "code": PASSCODE}
        )
    assert last is not None and last.status_code == 429
    assert last.json()["error"]["code"] == "rate_limited"


# ---------------------------------------------------------------------------
# What the screens see
# ---------------------------------------------------------------------------


async def test_the_notice_says_whether_it_is_on_and_never_carries_it(pworld: World) -> None:
    r = await pworld.client.get("/v1/copy/notice")
    assert r.status_code == 200
    assert r.json()["beta_passcode"] is True
    assert PASSCODE not in r.text


async def test_the_notice_says_off_by_default(world: World) -> None:
    assert (await world.client.get("/v1/copy/notice")).json()["beta_passcode"] is False


async def test_approval_with_the_passcode_off_still_emails_the_invite(
    world: World, admin_id: UUID
) -> None:
    headers = await sign_in(world, world.client, "founder@example.com")
    approved = await _approve(world, headers)
    assert approved.json()["delivery"] == "email"
    assert world.mailer.last_invite()
    # And no account exists until the link is redeemed.
    assert not any(u.email == TRADER for u in world.store.state.users.values())


# ---------------------------------------------------------------------------
# Rule 12: nothing secret is logged, returned or audited
# ---------------------------------------------------------------------------


async def test_the_passcode_never_reaches_a_log_a_response_or_an_audit_row(
    pworld: World, capsys: pytest.CaptureFixture[str]
) -> None:
    root = logging.getLogger()
    saved_handlers, saved_level = list(root.handlers), root.level
    configure_logging(service="api", env="ci", level="DEBUG", fmt="json")
    try:
        w = pworld
        admin_headers = await sign_in(w, w.client, "founder@example.com")
        approved = await _approve(w, admin_headers)
        bodies = [approved.text]
        ok = await _passcode(w, TRADER)
        bodies.append(ok.text)
        bodies.extend(ok.headers.values())
        bodies.append((await _passcode(w, TRADER, typed=PASSCODE + "x")).text)
        bodies.append((await _passcode(w, "admin@example.com", ip="192.0.2.70")).text)
        bodies.append((await _passcode(w, "founder@example.com", ip="192.0.2.71")).text)
        out = capsys.readouterr().out
    finally:
        root.handlers, root.level = saved_handlers, saved_level
        structlog.reset_defaults()
    assert out.strip(), "the flow should have logged something"
    assert not re.search(re.escape(PASSCODE), out), "the passcode was logged"
    for text in bodies:
        assert PASSCODE not in text
    for row in w.store.state.audit:
        assert PASSCODE not in repr(row)
    for event in w.store.state.events:
        assert PASSCODE not in repr(event)
    for mail in w.mailer.sent:
        assert PASSCODE not in mail["body"]


# ---------------------------------------------------------------------------
# Brute force (security review 26 Nov, R2)
# ---------------------------------------------------------------------------


async def test_asking_for_a_new_code_does_not_lift_a_passcode_lockout(pworld: World) -> None:
    w = pworld
    admin_headers = await sign_in(w, w.client, "founder@example.com")
    await _approve(w, admin_headers)
    for i in range(w.ctx.config.otp_max_attempts):
        await _passcode(w, TRADER, typed=f"wrong-guess-{i}", ip=f"192.0.2.{60 + i}")
    sender = w.client_for(ip="192.0.2.80")
    sent = await sender.post("/v1/auth/otp/send", json={"identifier": TRADER, "channel": "email"})
    assert sent.status_code == 200
    # Still locked: a send used to wipe the count, giving endless guesses.
    assert (await _passcode(w, TRADER, ip="192.0.2.81")).status_code == 429
    w.clock.advance(seconds=w.ctx.config.otp_ttl_seconds + 1)
    assert (await _passcode(w, TRADER, ip="192.0.2.81")).status_code == 200


def _audits(w: World, action: str) -> int:
    return len([a for a in w.store.state.audit if a["action"] == action])


async def test_one_address_spamming_wrong_passcodes_does_not_lock_out_anyone_else(
    pworld: World,
) -> None:
    w = pworld
    admin_headers = await sign_in(w, w.client, "founder@example.com")
    await _approve(w, admin_headers)
    per_ip = w.ctx.config.passcode_max_failures_per_ip_hour
    # Different accounts, so the per-account lockout is not what stops it.
    for i in range(per_ip):
        r = await _passcode(w, f"spam{i}@example.com", typed=f"wrong-{i}", ip="192.0.2.200")
        assert r.status_code == 400
    # That address is now blocked, even with the right passcode...
    blocked = await _passcode(w, TRADER, ip="192.0.2.200")
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "rate_limited"
    # ...but any other address signs in exactly as before.
    assert (await _passcode(w, TRADER, ip="198.51.100.20")).status_code == 200
    # An hour on, the blocked address may try again.
    w.clock.advance(seconds=3601)
    assert (await _passcode(w, TRADER, ip="192.0.2.200")).status_code == 200


async def test_many_wrong_passcodes_raise_one_alert_and_sign_in_keeps_working(
    pworld: World,
) -> None:
    w = pworld
    admin_headers = await sign_in(w, w.client, "founder@example.com")
    await _approve(w, admin_headers)
    alert = w.ctx.config.passcode_alert_failures_per_hour
    per_ip = w.ctx.config.passcode_max_failures_per_ip_hour
    # Spread across addresses so no single address is blocked.
    for i in range(alert + 5):
        ip = f"10.0.{i // per_ip}.1"
        r = await _passcode(w, f"guess{i}@example.com", typed=f"wrong-{i}", ip=ip)
        assert r.status_code == 400
    # Written down once, not once per guess.
    assert _audits(w, "auth.passcode_alert") == 1
    assert _audits(w, "auth.passcode_paused") == 0
    # Nobody is locked out by it.
    assert (await _passcode(w, TRADER, ip="198.51.100.30")).status_code == 200


async def test_only_a_very_high_overall_ceiling_pauses_the_passcode() -> None:
    env = {
        "BETA_PASSCODE_ENABLED": "true",
        "BETA_PASSCODE": PASSCODE,
        "PASSCODE_MAX_FAILURES_PER_IP_HOUR": "3",
        "PASSCODE_ALERT_FAILURES_PER_HOUR": "4",
        "PASSCODE_MAX_FAILURES_PER_HOUR": "12",
    }
    async for w in _world(env):
        w.store.add_user(email="founder@example.com", role="admin")
        admin_headers = await sign_in(w, w.client, "founder@example.com")
        await _approve(w, admin_headers)
        for i in range(12):
            r = await _passcode(w, f"g{i}@example.com", typed=f"wrong-{i}", ip=f"10.1.{i}.1")
            assert r.status_code == 400
        paused = await _passcode(w, TRADER, ip="198.51.100.40")
        assert paused.status_code == 429
        assert paused.json()["error"]["code"] == "passcode_paused"
        assert _audits(w, "auth.passcode_alert") == 1
        assert _audits(w, "auth.passcode_paused") == 1
        # The emailed code still works while the passcode is paused.
        other = w.client_for(ip="198.51.100.41")
        await other.post("/v1/auth/otp/send", json={"identifier": TRADER, "channel": "email"})
        ok = await other.post(
            "/v1/auth/otp/verify", json={"identifier": TRADER, "code": w.mailer.last_code()}
        )
        assert ok.status_code == 200, ok.text
        w.clock.advance(seconds=3601)
        assert (await _passcode(w, TRADER, ip="198.51.100.42")).status_code == 200


def test_the_passcode_limits_are_configurable_and_sensible() -> None:
    config = load_api_config(ENV_BASE)
    assert config.passcode_max_failures_per_ip_hour == 10
    assert config.passcode_alert_failures_per_hour == 50
    assert config.passcode_max_failures_per_hour == 1000
    env = {
        **ENV_BASE,
        "PASSCODE_MAX_FAILURES_PER_IP_HOUR": "7",
        "PASSCODE_ALERT_FAILURES_PER_HOUR": "20",
        "PASSCODE_MAX_FAILURES_PER_HOUR": "300",
    }
    config = load_api_config(env)
    assert (
        config.passcode_max_failures_per_ip_hour,
        config.passcode_alert_failures_per_hour,
        config.passcode_max_failures_per_hour,
    ) == (7, 20, 300)
    with pytest.raises(ConfigError):
        load_api_config({**ENV_BASE, "PASSCODE_ALERT_FAILURES_PER_HOUR": "2000"})
