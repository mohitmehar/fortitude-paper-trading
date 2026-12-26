"""The open beta over the real Postgres store, as the real runtime roles.

What only a real database can show: ``app.admit_open_beta`` (0038) runs as
``fortitude_app``, the approval and both audit rows pass forced RLS on the
request's own anonymous transaction, nobody is recorded as having decided, and
the request, the account and the audit rows commit or roll back together
(rule 6).
"""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator
from uuid import uuid4

import httpx
import pytest
from api_fakes import FakeMailer, FakePush, FakeSms
from sqlalchemy import text

from fortitude_api import auth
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
) -> AsyncIterator[tuple[httpx.AsyncClient, Ctx, str, dict[str, str]]]:
    env = {
        "FORTITUDE_ENV": "ci",
        "SERVICE_NAME": "api",
        "DATABASE_URL_APP": pg["app"],
        "DATABASE_URL_ADMIN": pg["admin"],
        "OTP_PEPPER": "pg-test-pepper",
        "BETA_PASSCODE_ENABLED": "true",
        "BETA_PASSCODE": PASSCODE,
        "BETA_AUTO_APPROVE": "true",
        # Every test asks from the same address; the per-IP limit is tested in
        # the unit suite.
        "ACCESS_REQUESTS_PER_IP_HOUR": "50",
    }
    ctx = Ctx(
        config=load_api_config(env),
        store=PgStore(get_engine(pg["app"]), get_engine(pg["admin"])),
        mailer=FakeMailer(),
        sms=FakeSms(),
        push=FakePush(),
        wallet=NullWallet(),
        clock=utc_now,
    )
    admin_email = f"admin-{uuid4().hex[:8]}@example.com"
    await create_admin(pg["migrator"], admin_email, "Founder")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(ctx), client=("203.0.113.8", 1)),
        base_url="http://test",
    ) as client:
        yield client, ctx, admin_email, pg
    await dispose_engines()


async def _rows(pg: dict[str, str], email: str) -> dict[str, object]:
    """What the database holds for this email, read as fortitude_system."""
    async with get_engine(pg["migrator"]).begin() as conn:
        await conn.execute(text("set local role fortitude_system"))
        req = (
            await conn.execute(
                text(
                    "select id, status, decided_by, user_id from access_requests "
                    "where email = :e order by created_at"
                ),
                {"e": email},
            )
        ).all()
        users = (
            await conn.execute(text("select id from users where email = :e"), {"e": email})
        ).all()
        invites = (
            await conn.execute(
                text(
                    "select i.created_by, i.user_id from invites i "
                    "join access_requests r on r.id = i.access_request_id where r.email = :e"
                ),
                {"e": email},
            )
        ).all()
        audit = (
            await conn.execute(
                text(
                    "select action, actor_kind, actor_id, user_id, inputs::text from audit_events "
                    "where subject_id in (select id::text from access_requests where email = :e) "
                    "   or subject_id in (select i.id::text from invites i join access_requests r "
                    "                      on r.id = i.access_request_id where r.email = :e) "
                    "order by id"
                ),
                {"e": email},
            )
        ).all()
    return {"requests": req, "users": users, "invites": invites, "audit": audit}


async def test_a_request_is_admitted_and_audited_on_real_postgres(
    setup: tuple[httpx.AsyncClient, Ctx, str, dict[str, str]],
) -> None:
    client, _, _, pg = setup
    email = f"open-{uuid4().hex[:8]}@example.com"
    r = await client.post(
        "/v1/access-requests", json={"email": email, "mobile": _phone(), "name": "Meera"}
    )
    assert r.status_code == 202, r.text
    assert r.json()["approved"] is True

    held = await _rows(pg, email)
    [(_, status, decided_by, linked)] = held["requests"]  # type: ignore[misc]
    [(uid,)] = held["users"]  # type: ignore[misc]
    assert status == "approved" and decided_by is None and linked == uid
    [(created_by, invite_user)] = held["invites"]  # type: ignore[misc]
    assert created_by is None and invite_user == uid
    audit = held["audit"]
    assert [(a[0], a[1], a[2], a[3]) for a in audit] == [  # type: ignore[attr-defined]
        ("admin.approve", "system", "open_beta", uid),
        ("invite.redeemed", "system", "open_beta", uid),
    ]

    signed = await httpx.AsyncClient(
        transport=httpx.ASGITransport(app=client._transport.app, client=("198.51.100.60", 1)),  # type: ignore[attr-defined]
        base_url="http://test",
    ).post("/v1/auth/otp/verify", json={"identifier": email, "code": PASSCODE})
    assert signed.status_code == 200, signed.text


async def test_the_request_account_and_audit_rows_roll_back_together(
    setup: tuple[httpx.AsyncClient, Ctx, str, dict[str, str]],
) -> None:
    """A failure after the admission takes all of it back: no half-approved trader."""
    _, ctx, _, pg = setup
    email = f"undone-{uuid4().hex[:8]}@example.com"

    class Boom(Exception):
        pass

    with pytest.raises(Boom):
        async with ctx.store.anon() as tx:
            rid = await tx.request_access(
                name="Undone", email=email, phone_e164="+91" + _phone(), note=None
            )
            await auth._admit_open_beta(ctx, tx, rid)
            raise Boom
    held = await _rows(pg, email)
    assert held == {"requests": [], "users": [], "invites": [], "audit": []}


async def test_an_admins_email_stays_pending_on_real_postgres(
    setup: tuple[httpx.AsyncClient, Ctx, str, dict[str, str]],
) -> None:
    client, _, admin_email, pg = setup
    r = await client.post(
        "/v1/access-requests", json={"email": admin_email, "mobile": _phone(), "name": "Me"}
    )
    assert r.status_code == 202 and r.json()["approved"] is True
    held = await _rows(pg, admin_email)
    assert [row[1] for row in held["requests"]] == ["pending"]  # type: ignore[attr-defined]
    assert held["invites"] == [] and held["audit"] == []


async def test_the_app_role_cannot_admit_a_request_that_is_not_pending(
    setup: tuple[httpx.AsyncClient, Ctx, str, dict[str, str]],
) -> None:
    """0038 is narrow: an approved or declined request is not the open beta's to touch."""
    client, _, _, pg = setup
    email = f"twice-{uuid4().hex[:8]}@example.com"
    await client.post(
        "/v1/access-requests", json={"email": email, "mobile": _phone(), "name": "Twice"}
    )
    [(rid, *_)] = (await _rows(pg, email))["requests"]  # type: ignore[misc]
    async with get_engine(pg["app"]).begin() as conn:
        again = (
            await conn.execute(
                text("select app.admit_open_beta(:r, :h)"), {"r": rid, "h": b"\x00" * 32}
            )
        ).scalar_one()
    assert again is None
    assert len((await _rows(pg, email))["invites"]) == 1


async def test_a_second_request_for_an_account_writes_nothing_on_real_postgres(
    setup: tuple[httpx.AsyncClient, Ctx, str, dict[str, str]],
) -> None:
    """An email that already has an account is never admitted again, by anyone."""
    client, _, _, pg = setup
    email = f"owned-{uuid4().hex[:8]}@example.com"
    await client.post(
        "/v1/access-requests", json={"email": email, "mobile": _phone(), "name": "Owner"}
    )
    first = await _rows(pg, email)
    r = await client.post(
        "/v1/access-requests", json={"email": email, "mobile": _phone(), "name": "Stranger"}
    )
    assert r.status_code in (202, 409)
    after = await _rows(pg, email)
    assert after["users"] == first["users"]
    assert after["invites"] == first["invites"]
    assert after["audit"] == first["audit"]
