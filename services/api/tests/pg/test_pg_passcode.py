"""The beta passcode over the real Postgres store, as the real runtime roles.

Approval redeems the invite through the real ``app.redeem_invite`` definer
function, so this is what proves the trader's row exists for the passcode the
moment an admin approves, with no email in between.
"""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import httpx
import pytest
from api_fakes import FakeMailer, FakePush, FakeSms
from sqlalchemy import text

from fortitude_api.cli import create_admin
from fortitude_api.config import load_api_config
from fortitude_api.context import Ctx
from fortitude_api.main import create_app
from fortitude_api.store_pg import PgStore
from fortitude_api.wallet import NullWallet
from fortitude_core.db import dispose_engines, get_engine
from fortitude_core.timeutil import utc_now

pytestmark = pytest.mark.db

PASSCODE = "beta-" + secrets.token_urlsafe(9)


def _phone() -> str:
    return "9" + str(uuid4().int)[:9]


@pytest.fixture
async def setup(
    pg: dict[str, str],
) -> AsyncIterator[tuple[httpx.AsyncClient, FakeMailer, str, dict[str, str]]]:
    env = {
        "FORTITUDE_ENV": "ci",
        "SERVICE_NAME": "api",
        "DATABASE_URL_APP": pg["app"],
        "DATABASE_URL_ADMIN": pg["admin"],
        "OTP_PEPPER": "pg-test-pepper",
        "BETA_PASSCODE_ENABLED": "true",
        "BETA_PASSCODE": PASSCODE,
    }
    mailer = FakeMailer()
    ctx = Ctx(
        config=load_api_config(env),
        store=PgStore(get_engine(pg["app"]), get_engine(pg["admin"])),
        mailer=mailer,
        sms=FakeSms(),
        push=FakePush(),
        wallet=NullWallet(),
        clock=utc_now,
    )
    admin_email = f"admin-{uuid4().hex[:8]}@example.com"
    await create_admin(pg["migrator"], admin_email, "Founder")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(ctx), client=("203.0.113.6", 1)),
        base_url="http://test",
    ) as client:
        yield client, mailer, admin_email, pg
    await dispose_engines()


def _other(client: httpx.AsyncClient, ip: str) -> httpx.AsyncClient:
    app = client._transport.app  # type: ignore[attr-defined]
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=(ip, 1)), base_url="http://test"
    )


async def test_approval_lets_the_trader_in_with_the_passcode_on_real_postgres(
    setup: tuple[httpx.AsyncClient, FakeMailer, str, dict[str, str]],
) -> None:
    client, mailer, admin_email, pg = setup
    sent = await client.post(
        "/v1/auth/otp/send", json={"identifier": admin_email, "channel": "email"}
    )
    assert sent.status_code == 200
    ok = await client.post(
        "/v1/auth/otp/verify", json={"identifier": admin_email, "code": mailer.last_code()}
    )
    assert ok.status_code == 200, ok.text
    admin_h = {"X-Fortitude-CSRF": ok.json()["csrf"]}

    # The admin's own account never takes the passcode.
    refused = await _other(client, "198.51.100.40").post(
        "/v1/auth/otp/verify", json={"identifier": admin_email, "code": PASSCODE}
    )
    assert refused.status_code == 400

    email = f"trader-{uuid4().hex[:8]}@example.com"
    trader = _other(client, "198.51.100.41")
    # Before approval there is no account, so the passcode is refused.
    r = await client.post(
        "/v1/access-requests", json={"email": email, "mobile": _phone(), "name": "Ravi"}
    )
    assert r.status_code == 202
    early = await trader.post("/v1/auth/otp/verify", json={"identifier": email, "code": PASSCODE})
    assert early.status_code == 400

    pending = (await client.get("/v1/admin/access-requests?status=pending")).json()
    rid = next(x["id"] for x in pending["requests"] if x["email"] == email)
    mails = len(mailer.sent)
    approved = await client.post(f"/v1/admin/access-requests/{rid}/approve", headers=admin_h)
    assert approved.status_code == 200, approved.text
    assert approved.json()["delivery"] == "passcode"
    assert approved.json()["account_ready"] is True
    assert len(mailer.sent) == mails

    verified = await _other(client, "198.51.100.42").post(
        "/v1/auth/otp/verify", json={"identifier": email, "code": PASSCODE}
    )
    assert verified.status_code == 200, verified.text
    assert verified.json()["next_step"] == "notice"

    # The cookie is "<user id>.<token>"; only the id is used here.
    cookie_value = verified.headers["set-cookie"].split(";", 1)[0].split("=", 1)[1]
    uid = UUID(cookie_value.split(".", 1)[0])
    engine = get_engine(pg["migrator"])
    async with engine.begin() as conn:
        await conn.execute(text("set local role fortitude_system"))
        rows = (
            await conn.execute(
                text(
                    "select action, inputs::text from audit_events where user_id = :u order by id"
                ),
                {"u": uid},
            )
        ).all()
    actions = [row[0] for row in rows]
    assert "invite.redeemed" in actions and "session.created" in actions
    assert any('"passcode"' in row[1] for row in rows if row[0] == "session.created")
    assert not any(PASSCODE in row[1] for row in rows)


async def _admin_headers(
    client: httpx.AsyncClient, mailer: FakeMailer, email: str
) -> dict[str, str]:
    await client.post("/v1/auth/otp/send", json={"identifier": email, "channel": "email"})
    ok = await client.post(
        "/v1/auth/otp/verify", json={"identifier": email, "code": mailer.last_code()}
    )
    assert ok.status_code == 200, ok.text
    return {"X-Fortitude-CSRF": ok.json()["csrf"]}


async def _approved_trader(
    client: httpx.AsyncClient, admin_h: dict[str, str], email: str, phone: str
) -> None:
    r = await client.post(
        "/v1/access-requests", json={"email": email, "mobile": phone, "name": "Asha"}
    )
    assert r.status_code == 202, r.text
    pending = (await client.get("/v1/admin/access-requests?status=pending")).json()
    rid = next(x["id"] for x in pending["requests"] if x["email"] == email)
    approved = await client.post(f"/v1/admin/access-requests/{rid}/approve", headers=admin_h)
    assert approved.json()["account_ready"] is True


async def test_a_new_email_with_someone_elses_mobile_is_refused_at_request(
    setup: tuple[httpx.AsyncClient, FakeMailer, str, dict[str, str]],
) -> None:
    """User testing (P1): the request was "approved" and linked to the other account."""
    client, mailer, admin_email, _ = setup
    admin_h = await _admin_headers(client, mailer, admin_email)
    phone = _phone()
    await _approved_trader(client, admin_h, f"asha-{uuid4().hex[:8]}@example.com", phone)

    newcomer = f"new-{uuid4().hex[:8]}@example.com"
    r = await _other(client, "198.51.100.50").post(
        "/v1/access-requests", json={"email": newcomer, "mobile": phone, "name": "Ravi"}
    )
    assert r.status_code == 409, r.text
    error = r.json()["error"]
    assert error["code"] == "contact_in_use"
    assert "asha" not in error["message"].lower()  # names nobody
    pending = (await client.get("/v1/admin/access-requests?status=pending")).json()
    assert all(x["email"] != newcomer for x in pending["requests"])


async def test_the_same_person_asking_again_is_not_a_conflict(
    setup: tuple[httpx.AsyncClient, FakeMailer, str, dict[str, str]],
) -> None:
    client, _, _, _ = setup
    email, phone = f"twice-{uuid4().hex[:8]}@example.com", _phone()
    body = {"email": email, "mobile": phone, "name": "Ravi"}
    assert (await client.post("/v1/access-requests", json=body)).status_code == 202
    again = await _other(client, "198.51.100.51").post("/v1/access-requests", json=body)
    assert again.status_code == 202


async def test_approval_never_hands_one_traders_account_to_another_email(
    setup: tuple[httpx.AsyncClient, FakeMailer, str, dict[str, str]],
) -> None:
    """An old request already in the table, sharing A's number: approving it must not
    attach it to A, and the passcode must not let email B in as anybody."""
    client, mailer, admin_email, pg = setup
    admin_h = await _admin_headers(client, mailer, admin_email)
    phone = _phone()
    owner = f"owner-{uuid4().hex[:8]}@example.com"
    await _approved_trader(client, admin_h, owner, phone)

    stranger = f"stranger-{uuid4().hex[:8]}@example.com"
    engine = get_engine(pg["migrator"])
    async with engine.begin() as conn:
        rid = (
            await conn.execute(
                text(
                    "insert into access_requests (display_name, email, phone_e164) "
                    "values ('Stranger', :e, :p) returning id"
                ),
                {"e": stranger, "p": "+91" + phone},  # stored as E.164
            )
        ).scalar_one()
    approved = await client.post(f"/v1/admin/access-requests/{rid}/approve", headers=admin_h)
    assert approved.status_code == 200, approved.text
    assert approved.json()["account_ready"] is False
    async with engine.begin() as conn:
        linked = (
            await conn.execute(
                text("select user_id from access_requests where id = :r"), {"r": rid}
            )
        ).scalar_one()
    assert linked is None
    signed = await _other(client, "198.51.100.52").post(
        "/v1/auth/otp/verify", json={"identifier": stranger, "code": PASSCODE}
    )
    assert signed.status_code == 400
