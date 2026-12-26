"""The whole flow over the real Postgres store, as the real runtime roles."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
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


def _phone() -> str:
    return "9" + str(uuid4().int)[:9]


@dataclass
class Live:
    client: httpx.AsyncClient
    mailer: FakeMailer
    push: FakePush
    urls: dict[str, str]
    admin_email: str

    def other(self, ip: str) -> httpx.AsyncClient:
        app = self.client._transport.app  # type: ignore[attr-defined]
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=(ip, 1)), base_url="http://test"
        )


@pytest.fixture
async def live(pg: dict[str, str]) -> AsyncIterator[Live]:
    env = {
        "FORTITUDE_ENV": "ci",
        "SERVICE_NAME": "api",
        "DATABASE_URL_APP": pg["app"],
        "DATABASE_URL_ADMIN": pg["admin"],
        "OTP_PEPPER": "pg-test-pepper",
    }
    config = load_api_config(env)
    mailer, push = FakeMailer(), FakePush()
    ctx = Ctx(
        config=config,
        store=PgStore(get_engine(pg["app"]), get_engine(pg["admin"])),
        mailer=mailer,
        sms=FakeSms(),
        push=push,
        wallet=NullWallet(),
        clock=utc_now,
    )
    admin_email = f"admin-{uuid4().hex[:8]}@example.com"
    await create_admin(pg["migrator"], admin_email, "Founder")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(ctx), client=("203.0.113.5", 1)),
        base_url="http://test",
    ) as client:
        yield Live(client, mailer, push, pg, admin_email)
    await dispose_engines()


async def _sign_in(live: Live, client: httpx.AsyncClient, who: str) -> dict[str, str]:
    sent = await client.post("/v1/auth/otp/send", json={"identifier": who, "channel": "email"})
    assert sent.status_code == 200, sent.text
    ok = await client.post(
        "/v1/auth/otp/verify", json={"identifier": who, "code": live.mailer.last_code()}
    )
    assert ok.status_code == 200, ok.text
    return {"X-Fortitude-CSRF": ok.json()["csrf"]}


async def test_the_whole_beta_flow_on_real_postgres(live: Live) -> None:
    admin_h = await _sign_in(live, live.client, live.admin_email)
    email = f"trader-{uuid4().hex[:8]}@example.com"

    assert (
        await live.client.post(
            "/v1/access-requests", json={"email": email, "mobile": _phone(), "name": "Ravi"}
        )
    ).status_code == 202
    pending = (await live.client.get("/v1/admin/access-requests?status=pending")).json()
    assert any(r["email"] == email for r in pending["requests"]), pending
    rid = next(r["id"] for r in pending["requests"] if r["email"] == email)
    approved = await live.client.post(f"/v1/admin/access-requests/{rid}/approve", headers=admin_h)
    assert approved.status_code == 200, approved.text

    invite = live.mailer.last_invite()
    trader = live.other("198.51.100.4")
    assert (await trader.post("/v1/auth/invite/open", json={"invite": invite})).status_code == 200
    redeem = await trader.post(
        "/v1/auth/invite/redeem", json={"invite": invite, "channel": "email"}
    )
    assert redeem.status_code == 200, redeem.text
    verified = await trader.post(
        "/v1/auth/otp/verify", json={"identifier": email, "code": live.mailer.last_code()}
    )
    assert verified.status_code == 200, verified.text
    th = {"X-Fortitude-CSRF": verified.json()["csrf"]}

    # The invite is spent.
    assert (await trader.post("/v1/auth/invite/open", json={"invite": invite})).status_code == 410
    me = (await trader.get("/v1/me")).json()
    assert me["next_step"] == "notice" and me["role"] == "user"

    # Notice, terms, decide, and the account.
    await trader.post("/v1/me/notice-viewed", headers=th)
    version = (await trader.get("/v1/terms")).json()["version"]
    consent = await trader.post(
        "/v1/consents", json={"kind": "terms", "version": version, "accepted": True}, headers=th
    )
    assert consent.status_code == 200, consent.text
    decided = await trader.put("/v1/me/preferences", json={"decide": "news"}, headers=th)
    assert decided.status_code == 200, decided.text
    account = (await trader.get("/v1/paper-account")).json()
    assert account["starting_paise"] == 2_500_000 and account["default_risk_paise"] == 50_000

    # Reset to a new amount; settings; quiet hours; sessions.
    done = await trader.post(
        "/v1/paper-account/reset", json={"amount_rupees": 40_000, "confirm": True}, headers=th
    )
    assert done.status_code == 200 and done.json()["starting_paise"] == 4_000_000
    quiet = await trader.put(
        "/v1/me/quiet-hours", json={"start": "22:00", "end": "06:30"}, headers=th
    )
    assert quiet.status_code == 200
    settings = (await trader.get("/v1/me/settings")).json()
    assert settings["quiet_hours"] == {"start": "22:00", "end": "06:30"}
    assert len(settings["sessions"]) == 1

    exported = await trader.get("/v1/export/fills.csv")
    assert exported.status_code == 200 and exported.content.decode("utf-8-sig").startswith(
        "order_id"
    )

    # The first answer is remembered even after a change of mind.
    await trader.put("/v1/me/preferences", json={"decide": "charts"}, headers=th)
    me = (await trader.get("/v1/me")).json()
    assert me["starting_point"] == "news" and me["decide"] == "charts"

    # Push: a subscription and the test alert.
    sub = {
        "endpoint": f"https://fcm.googleapis.com/fcm/send/{uuid4().hex}",
        "keys": {"p256dh": "BPk", "auth": "au"},
    }
    pushed = await trader.post("/v1/push/subscriptions", json=sub, headers=th)
    assert pushed.status_code == 201 and pushed.json()["sent"] == 1
    assert len((await trader.get("/v1/me/settings")).json()["devices"]) == 1

    # An admin read of his data shows up in the access log he can read.
    await live.client.get("/v1/admin/users")
    log = (await trader.get("/v1/me/access-log")).json()["entries"]
    assert log and log[0]["who"] == "admin"

    # Revoke ends the session in the same request.
    uid = me["id"]
    revoked = await live.client.post(f"/v1/admin/users/{uid}/revoke", headers=admin_h)
    assert revoked.status_code == 200, revoked.text
    assert (await trader.get("/v1/me")).status_code == 401

    # Audit rows exist for each of the admin and consent steps (read as the owner).
    engine = get_engine(live.urls["migrator"])
    async with engine.begin() as conn:
        await conn.execute(text("set local role fortitude_system"))
        actions = set(
            (
                await conn.execute(
                    text("select action from audit_events where user_id = :u"),
                    {"u": UUID(uid)},
                )
            ).scalars()
        )
    assert {"session.created", "consent.accepted", "admin.revoke", "paper_account.reset"} <= actions


async def test_one_trader_cannot_read_another_traders_rows(live: Live) -> None:
    """Forced RLS under the real app role: a session cookie for A never opens B."""
    admin_h = await _sign_in(live, live.client, live.admin_email)
    clients = []
    for n in range(2):
        email = f"iso{n}-{uuid4().hex[:8]}@example.com"
        await live.client.post("/v1/access-requests", json={"email": email, "mobile": _phone()})
        rows = (await live.client.get("/v1/admin/access-requests?status=pending")).json()[
            "requests"
        ]
        rid = next(r["id"] for r in rows if r["email"] == email)
        await live.client.post(f"/v1/admin/access-requests/{rid}/approve", headers=admin_h)
        c = live.other(f"198.51.100.{20 + n}")
        invite = live.mailer.last_invite()
        await c.post("/v1/auth/invite/redeem", json={"invite": invite, "channel": "email"})
        v = await c.post(
            "/v1/auth/otp/verify", json={"identifier": email, "code": live.mailer.last_code()}
        )
        assert v.status_code == 200
        clients.append((c, email))
    ids = [(await c.get("/v1/me")).json()["id"] for c, _ in clients]
    assert ids[0] != ids[1]

    # Forge A's id onto B's token: the hash will not match any of A's sessions.
    token_b = clients[1][0].cookies.get("ftd_session").split(".", 1)[1]  # type: ignore[union-attr]
    forged = live.other("198.51.100.99")
    forged.cookies.set("ftd_session", f"{ids[0]}.{token_b}")
    assert (await forged.get("/v1/me")).status_code == 401


async def test_the_app_role_cannot_see_users_unscoped(live: Live) -> None:
    engine = get_engine(live.urls["app"])
    async with engine.begin() as conn:
        assert (await conn.execute(text("select count(*) from users"))).scalar_one() == 0
        assert (await conn.execute(text("select count(*) from sessions"))).scalar_one() == 0
