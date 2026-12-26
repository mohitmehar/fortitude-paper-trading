"""The open beta (``BETA_AUTO_APPROVE``): a request is let in on the spot.

Off by default, and honoured only while the beta passcode is on. When on, a new
access request is approved in the request's own transaction, with the audit
rows an admin approval writes, attributed to the system rather than to a
person. Everything else holds: unique email and mobile, the per-IP limit, the
passcode never for an admin, wrong codes throttled, an unknown address refused
the same way. The passcode is generated per test run (rule 12).
"""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator

import httpx
import pytest
from api_helpers import World, build_world, sign_in
from structlog.testing import capture_logs

from fortitude_api import copy
from fortitude_api.config import load_api_config
from fortitude_api.main import create_app
from fortitude_api.store import UserRow

PASSCODE = "beta-" + secrets.token_urlsafe(9)
PASSCODE_ON = {"BETA_PASSCODE_ENABLED": "true", "BETA_PASSCODE": PASSCODE}
OPEN = {**PASSCODE_ON, "BETA_AUTO_APPROVE": "true"}

ENV_BASE = {
    "FORTITUDE_ENV": "local",
    "SERVICE_NAME": "api",
    "DATABASE_URL_APP": "postgresql+psycopg://fortitude_app@localhost/test",
    "OTP_PEPPER": "unit-test-pepper",
}

TRADER = "meera@example.com"


async def _world(extra: dict[str, str]) -> AsyncIterator[World]:
    ctx, store, clock, mailer, sms, push, wallet = build_world(extra)
    app = create_app(ctx)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.7", 1234)),
        base_url="http://test",
    ) as client:
        w = World(ctx, store, clock, mailer, sms, push, client, wallet)
        w.store.add_user(email="founder@example.com", role="admin")
        yield w


@pytest.fixture
async def open_beta() -> AsyncIterator[World]:
    async for w in _world(OPEN):
        yield w


async def _ask(
    w: World, email: str = TRADER, mobile: str = "9812345670", ip: str = "198.51.100.30"
) -> httpx.Response:
    return await w.client_for(ip=ip).post(
        "/v1/access-requests", json={"email": email, "mobile": mobile, "name": "Meera"}
    )


async def _passcode(w: World, email: str, typed: str = PASSCODE) -> httpx.Response:
    return await w.client_for(ip="198.51.100.31").post(
        "/v1/auth/otp/verify", json={"identifier": email, "code": typed}
    )


def _request_status(w: World, email: str) -> str:
    return next(r["status"] for r in w.store.state.requests.values() if r["email"] == email)


# ---------------------------------------------------------------------------
# The switch
# ---------------------------------------------------------------------------


def test_it_is_off_by_default_and_needs_the_passcode() -> None:
    assert not load_api_config({**ENV_BASE, **PASSCODE_ON}).open_beta_on
    assert load_api_config({**ENV_BASE, **OPEN}).open_beta_on
    with capture_logs() as logs:
        cfg = load_api_config({**ENV_BASE, "BETA_AUTO_APPROVE": "true"})
    assert not cfg.open_beta_on
    ignored = [e for e in logs if e["event"] == "beta_auto_approve_ignored"]
    assert len(ignored) == 1
    assert PASSCODE not in repr(logs)


# ---------------------------------------------------------------------------
# On: in on the spot
# ---------------------------------------------------------------------------


async def test_a_new_request_is_approved_and_signs_in_with_the_passcode(
    open_beta: World,
) -> None:
    w = open_beta
    r = await _ask(w)
    assert r.status_code == 202, r.text
    assert r.json() == {"message": copy.OPEN_BETA_IN, "approved": True}
    # Nothing to email, and no admin did anything.
    assert w.mailer.sent == []
    assert _request_status(w, TRADER) == "approved"

    signed = await _passcode(w, TRADER)
    assert signed.status_code == 200, signed.text
    assert signed.json()["next_step"] == "notice"


async def test_the_approval_is_audited_as_the_system_not_as_an_admin(open_beta: World) -> None:
    w = open_beta
    await _ask(w)
    user = next(u for u in w.store.state.users.values() if u.email == TRADER)
    rows = [a for a in w.store.state.audit if a["action"] in ("admin.approve", "invite.redeemed")]
    assert [a["action"] for a in rows] == ["admin.approve", "invite.redeemed"]
    for row in rows:
        assert (row["actor"].kind, row["actor"].id) == ("system", "open_beta")
        assert row["user_id"] == user.id
    assert rows[1]["inputs"]["channel"] == "passcode"
    assert not any(a["actor"].kind == "admin" for a in w.store.state.audit)
    assert PASSCODE not in repr(w.store.state.audit)


async def test_asking_twice_makes_one_account(open_beta: World) -> None:
    w = open_beta
    assert (await _ask(w)).json()["approved"] is True
    again = await _ask(w, ip="198.51.100.32")
    assert again.status_code == 202 and again.json()["approved"] is True
    assert sum(1 for u in w.store.state.users.values() if u.email == TRADER) == 1


# ---------------------------------------------------------------------------
# On: what still holds
# ---------------------------------------------------------------------------


async def test_an_admins_email_waits_for_a_person_and_never_takes_the_passcode(
    open_beta: World,
) -> None:
    w = open_beta
    r = await _ask(w, email="founder@example.com")
    # The same answer as anyone gets, so the page cannot tell who is staff.
    assert r.status_code == 202 and r.json()["approved"] is True
    assert _request_status(w, "founder@example.com") == "pending"
    assert not any(a["action"] == "admin.approve" for a in w.store.state.audit)
    assert (await _passcode(w, "founder@example.com")).status_code == 400


async def test_a_revoked_trader_is_not_let_back_in(open_beta: World) -> None:
    w = open_beta
    uid = w.store.add_user(email="gone@example.com")
    u = w.store.state.users[uid]
    w.store.state.users[uid] = UserRow(u.id, u.email, None, u.display_name, u.role, "revoked")
    r = await _ask(w, email="gone@example.com", mobile="9812345671")
    assert r.status_code == 202 and r.json()["approved"] is True
    assert _request_status(w, "gone@example.com") == "pending"
    assert (await _passcode(w, "gone@example.com")).status_code == 400


async def test_a_strangers_request_never_writes_into_an_existing_traders_trail(
    open_beta: World,
) -> None:
    w = open_beta
    uid = w.store.add_user(email="taken@example.com")
    before = len(w.store.state.audit)
    r = await _ask(w, email="taken@example.com", mobile="9812345672", ip="198.51.100.34")
    # The same answer as anyone gets, so the page cannot tell whose email has an account.
    assert r.status_code == 202 and r.json()["approved"] is True
    assert _request_status(w, "taken@example.com") == "pending"
    assert not any(a["user_id"] == uid for a in w.store.state.audit[before:])
    assert sum(1 for u in w.store.state.users.values() if u.email == "taken@example.com") == 1
    # The trader who owns it still signs in as before.
    assert (await _passcode(w, "taken@example.com")).status_code == 200


async def test_someone_elses_mobile_is_still_refused(open_beta: World) -> None:
    w = open_beta
    await _ask(w)
    r = await _ask(w, email="other@example.com", ip="198.51.100.33")
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "contact_in_use"
    assert all(u.email != "other@example.com" for u in w.store.state.users.values())


async def test_the_per_ip_request_limit_still_applies(open_beta: World) -> None:
    w = open_beta
    limit = w.ctx.config.access_requests_per_ip_hour
    for n in range(limit):
        ok = await _ask(w, email=f"t{n}@example.com", mobile=f"981234560{n}", ip="198.51.100.34")
        assert ok.status_code == 202
    over = await _ask(w, email="late@example.com", mobile="9812345699", ip="198.51.100.34")
    assert over.status_code == 429
    assert all(u.email != "late@example.com" for u in w.store.state.users.values())


async def test_wrong_codes_are_throttled_and_an_unknown_email_gets_the_same_refusal(
    open_beta: World,
) -> None:
    w = open_beta
    await _ask(w)
    unknown = await _passcode(w, "nobody@example.com")
    wrong = await _passcode(w, TRADER, typed="not-the-code")
    assert unknown.status_code == wrong.status_code == 400
    assert unknown.json() == wrong.json()
    statuses = [(await _passcode(w, TRADER, typed="still-wrong")).status_code for _ in range(10)]
    assert 429 in statuses
    # Throttled means throttled, even for the right passcode.
    assert (await _passcode(w, TRADER)).status_code == 429


# ---------------------------------------------------------------------------
# Off, or passcode off: nothing changes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "env",
    [PASSCODE_ON, {"BETA_AUTO_APPROVE": "true"}, {}],
    ids=["switch-off", "passcode-off", "both-off"],
)
async def test_without_both_switches_a_request_waits_for_the_admin(env: dict[str, str]) -> None:
    async for w in _world(env):
        r = await _ask(w)
        assert r.status_code == 202
        assert r.json() == {"message": copy.REQUEST_RECEIVED, "approved": False}
        assert _request_status(w, TRADER) == "pending"
        assert all(u.email != TRADER for u in w.store.state.users.values())
        assert not any(a["action"] == "admin.approve" for a in w.store.state.audit)
        assert (await _passcode(w, TRADER)).status_code == 400


async def test_admin_approval_still_works_beside_the_open_beta(open_beta: World) -> None:
    """A request left pending (here: before the switch) is still the admin's to approve."""
    w = open_beta
    rid = next(iter(w.store.state.requests), None)
    assert rid is None
    headers = await sign_in(w, w.client, "founder@example.com")
    # Filed straight into the store, as one made before the switch was.
    async with w.store.anon() as tx:
        rid = await tx.request_access(
            name="Old", email="old@example.com", phone_e164="+919812345672", note=None
        )
    ok = await w.client.post(f"/v1/admin/access-requests/{rid}/approve", headers=headers)
    assert ok.status_code == 200 and ok.json()["account_ready"] is True
    assert (await _passcode(w, "old@example.com")).status_code == 200
