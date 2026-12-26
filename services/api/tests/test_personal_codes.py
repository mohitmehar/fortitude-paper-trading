"""Personal activation codes (ADR 0014): each trader's own code, and nobody else's."""

from __future__ import annotations

from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import pytest
from api_helpers import World, sign_in
from test_beta_passcode import ENV_BASE, PASSCODE, _passcode, _world

from fortitude_api.config import load_api_config
from fortitude_api.security import normalise_personal_code, personal_code

ON = {"BETA_PASSCODE_ENABLED": "true", "BETA_PASSCODE": PASSCODE, "BETA_PERSONAL_CODES": "true"}
RAVI, ASHA = "ravi@example.com", "asha@example.com"


@pytest.fixture
async def cworld() -> AsyncIterator[World]:
    async for w in _world(ON):
        w.store.add_user(email="founder@example.com", role="admin")
        yield w


async def _let_in(w: World, headers: dict[str, str], email: str, mobile: str) -> str:
    sent = await w.client.post(
        "/v1/access-requests", json={"email": email, "mobile": mobile, "name": "Someone"}
    )
    assert sent.status_code == 202
    rows = (await w.client.get("/v1/admin/access-requests?status=pending")).json()["requests"]
    rid = next(r["id"] for r in rows if r["email"] == email)
    done = await w.client.post(f"/v1/admin/access-requests/{rid}/approve", headers=headers)
    assert done.status_code == 200, done.text
    return str(done.json()["activation_code"])


async def test_a_code_opens_its_own_account_and_no_other(cworld: World) -> None:
    w = cworld
    headers = await sign_in(w, w.client, "founder@example.com")
    ravi = await _let_in(w, headers, RAVI, "9812345678")
    asha = await _let_in(w, headers, ASHA, "9812345679")
    assert ravi != asha

    assert (await _passcode(w, RAVI, typed=asha)).status_code == 400
    assert (await _passcode(w, ASHA, typed=ravi)).status_code == 400
    assert (await _passcode(w, RAVI, typed=ravi)).status_code == 200
    # Again on a later visit, and typed the way people type.
    sloppy = f" {ravi.replace('-', ' ').lower()} "
    assert (await _passcode(w, RAVI, typed=sloppy, ip="198.51.100.10")).status_code == 200


async def test_the_shared_passcode_lets_nobody_in(cworld: World) -> None:
    w = cworld
    headers = await sign_in(w, w.client, "founder@example.com")
    await _let_in(w, headers, RAVI, "9812345678")
    assert (await _passcode(w, RAVI, typed=PASSCODE)).status_code == 400


async def test_an_admin_a_revoked_trader_and_a_stranger_get_the_same_refusal(
    cworld: World,
) -> None:
    w = cworld
    headers = await sign_in(w, w.client, "founder@example.com")
    code = await _let_in(w, headers, RAVI, "9812345678")
    users = (await w.client.get("/v1/admin/users")).json()["users"]
    by_email = {u["email"]: u for u in users}
    # The admin's list carries his code, so it can be sent again; an admin has none.
    assert by_email[RAVI]["activation_code"] == code
    assert by_email["founder@example.com"]["activation_code"] is None

    cfg = w.ctx.config
    founder = UUID(by_email["founder@example.com"]["id"])
    forged = personal_code(cfg.pepper, cfg.beta_passcode_hash, founder)
    admin_try = await _passcode(w, "founder@example.com", typed=forged)
    stranger = await _passcode(w, "nobody@example.com", typed=code, ip="192.0.2.30")

    uid = by_email[RAVI]["id"]
    assert (await w.client.post(f"/v1/admin/users/{uid}/revoke", headers=headers)).is_success
    revoked = await _passcode(w, RAVI, typed=code, ip="192.0.2.31")
    assert admin_try.status_code == stranger.status_code == revoked.status_code == 400
    assert admin_try.json() == stranger.json() == revoked.json()


async def test_wrong_codes_lock_the_account(cworld: World) -> None:
    w = cworld
    headers = await sign_in(w, w.client, "founder@example.com")
    code = await _let_in(w, headers, RAVI, "9812345678")
    for i in range(w.ctx.config.otp_max_attempts):
        await _passcode(w, RAVI, typed=f"AAAA-22{22 + i}", ip=f"192.0.2.{40 + i}")
    assert (await _passcode(w, RAVI, typed=code, ip="192.0.2.99")).status_code == 429


async def test_the_code_is_in_no_audit_row_or_log(
    cworld: World, capsys: pytest.CaptureFixture[str]
) -> None:
    w = cworld
    headers = await sign_in(w, w.client, "founder@example.com")
    code = await _let_in(w, headers, RAVI, "9812345678")
    assert (await _passcode(w, RAVI, typed=code)).status_code == 200
    out = capsys.readouterr()
    assert code not in str(w.store.state.audit) and code not in out.out + out.err


def test_the_switch_needs_the_passcode_and_turns_auto_approve_off() -> None:
    assert not load_api_config({**ENV_BASE, "BETA_PERSONAL_CODES": "true"}).personal_codes_on
    both = load_api_config({**ENV_BASE, **ON, "BETA_AUTO_APPROVE": "true"})
    assert both.personal_codes_on and not both.open_beta_on


def test_a_new_passcode_changes_every_code_and_typing_is_forgiven() -> None:
    uid = uuid4()
    a = personal_code(b"pepper", b"one", uid)
    assert a == personal_code(b"pepper", b"one", uid) != personal_code(b"pepper", b"two", uid)
    assert normalise_personal_code(a.lower().replace("-", " ")) == a
