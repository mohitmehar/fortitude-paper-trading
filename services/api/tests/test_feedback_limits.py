"""Feedback (Z4, ``POST /v1/feedback``, ``GET /v1/admin/feedback``) and tightening a
limit (K1, ``PUT /v1/limits``).

The limits half is the money path, so it was written first: every refusal is
one sentence and is logged, nothing ever loosens, and the next ``GET`` (which
reads the same row the engine reads) shows the tighter figure. That the engine
itself sizes against the new version on the very next card build and pre-send
check is proved against Postgres in
``services/engine/tests/pg/test_tightened_limits_pg.py``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from api_helpers import World, sign_in
from trader_helpers import trader

from fortitude_api.store_trader import RiskLimitRow


def _actions(world: World, action: str) -> list[dict[str, Any]]:
    return [a for a in world.store.state.audit if a["action"] == action]


def _by(body: dict[str, Any], key: str) -> dict[str, Any]:
    return next(lim for lim in body["account_limits"] if lim["id"] == key)


# --- tighten a limit --------------------------------------------------------------


async def test_the_standard_limits_say_so_plainly_and_offer_the_four_that_tighten(
    world: World,
) -> None:
    client, _, _ = await trader(world)
    b = (await client.get("/v1/limits")).json()
    assert b["tightened_at"] is None
    per_trade = _by(b, "per_trade")
    assert per_trade["paise"] == 50_000 and per_trade["note"].endswith("The standard limit.")
    assert per_trade["tightenable"] is True and per_trade["tighten_min"] == 10_000
    assert _by(b, "day")["tighten_min"] == 50_000  # never below one trade's limit
    assert _by(b, "open")["tighten_min"] == 1 and _by(b, "trades")["tightenable"] is True
    for key in ("account_day", "total", "leverage"):
        assert _by(b, key)["tightenable"] is False
    words = " ".join(lim["note"] + lim["label"] for lim in b["account_limits"])
    words += b["tighten_only_note"]
    for internal in ("Not signed", "per owner", "owners", "fresh signature"):
        assert internal not in words


async def test_tightening_writes_a_version_and_an_audit_row_and_shows_at_once(
    world: World,
) -> None:
    client, th, uid = await trader(world)
    r = await client.put("/v1/limits", json={"limit": "per_trade", "value": 30_000}, headers=th)
    assert r.status_code == 200, r.text
    out = r.json()
    assert (out["old"], out["new"], out["money"], out["version"]) == (50_000, 30_000, True, 1)
    assert "₹300" in out["message"] and "₹500" in out["message"]

    row = world.store.state.t.account[uid]
    assert row.per_trade_loss_bps == 120 and row.daily_loss_bps == 500  # nothing else moved
    assert row.budget_paise == 2_500_000 and row.signed_at is not None
    assert world.store.state.limit_locks >= 1

    (audit,) = _actions(world, "limits.signed")
    assert audit["user_id"] == uid and audit["inputs"] == {"limit": "per_trade", "asked": 30_000}

    b = (await client.get("/v1/limits")).json()
    assert _by(b, "per_trade")["paise"] == 30_000
    assert "the standard is ₹500" in _by(b, "per_trade")["note"]
    assert b["tightened_at"] is not None


async def test_a_looser_value_is_refused_in_one_sentence_and_logged(world: World) -> None:
    client, th, uid = await trader(world)
    await client.put("/v1/limits", json={"limit": "per_trade", "value": 30_000}, headers=th)
    r = await client.put("/v1/limits", json={"limit": "per_trade", "value": 50_000}, headers=th)
    assert r.status_code == 422
    message = r.json()["error"]["message"]
    assert message == "Loosening a limit is not available in the beta, so this one stays at ₹300."
    assert world.store.state.t.account[uid].per_trade_loss_bps == 120
    assert len(world.store.state.limit_versions[uid]) == 1
    (refused,) = _actions(world, "limits.refused")
    assert refused["inputs"]["why"] == "looser" and refused["inputs"]["asked"] == 50_000


async def test_a_count_above_the_standard_is_refused_too(world: World) -> None:
    client, th, uid = await trader(world)
    r = await client.put("/v1/limits", json={"limit": "open", "value": 4}, headers=th)
    assert r.status_code == 422 and "not available in the beta" in r.json()["error"]["message"]
    assert uid not in world.store.state.t.account


async def test_the_same_value_or_one_under_the_floor_is_refused(world: World) -> None:
    client, th, uid = await trader(world)
    same = await client.put("/v1/limits", json={"limit": "trades", "value": 5}, headers=th)
    assert same.status_code == 422 and same.json()["error"]["code"] == "unchanged"
    low = await client.put("/v1/limits", json={"limit": "per_trade", "value": 9_999}, headers=th)
    assert (
        low.status_code == 422
        and low.json()["error"]["message"] == "The lowest this can go is ₹100."
    )
    zero = await client.put("/v1/limits", json={"limit": "open", "value": 0}, headers=th)
    assert (
        zero.status_code == 422
        and zero.json()["error"]["message"] == "The lowest this can go is 1."
    )
    assert uid not in world.store.state.t.account
    assert len(_actions(world, "limits.refused")) == 3


async def test_the_daily_limit_cannot_go_under_one_trade(world: World) -> None:
    client, th, _ = await trader(world)
    r = await client.put("/v1/limits", json={"limit": "day", "value": 40_000}, headers=th)
    assert r.status_code == 422
    assert r.json()["error"]["message"] == (
        "Your daily limit cannot be lower than the most you can lose on one trade, which is ₹500."
    )
    ok = await client.put("/v1/limits", json={"limit": "day", "value": 100_000}, headers=th)
    assert ok.status_code == 200 and ok.json()["new"] == 100_000


async def test_counts_tighten_one_at_a_time_and_keep_the_rest(world: World) -> None:
    client, th, uid = await trader(world)
    assert (
        await client.put("/v1/limits", json={"limit": "open", "value": 2}, headers=th)
    ).status_code == 200
    assert (
        await client.put("/v1/limits", json={"limit": "trades", "value": 3}, headers=th)
    ).status_code == 200
    row = world.store.state.t.account[uid]
    assert (row.max_open_positions, row.max_trades_per_day, row.per_trade_loss_bps) == (2, 3, 200)
    assert len(world.store.state.limit_versions[uid]) == 2
    b = (await client.get("/v1/limits")).json()
    assert _by(b, "open")["value"] == "2" and "the standard is 3" in _by(b, "open")["note"]


async def test_a_rupee_figure_rounds_to_the_tighter_side(world: World) -> None:
    client, th, uid = await trader(world)
    # 1 basis point of Rs 25,000 is Rs 2.50: Rs 499 is 199.6 bp, stored as 199.
    r = await client.put("/v1/limits", json={"limit": "per_trade", "value": 49_900}, headers=th)
    assert r.status_code == 200
    assert world.store.state.t.account[uid].per_trade_loss_bps == 199
    assert r.json()["new"] <= 49_900


async def test_tightening_needs_the_csrf_header(world: World) -> None:
    client, _, uid = await trader(world)
    r = await client.put("/v1/limits", json={"limit": "open", "value": 2})
    assert r.status_code == 403
    assert uid not in world.store.state.t.account


async def test_starting_again_keeps_his_percentages_on_the_new_amount(world: World) -> None:
    client, th, uid = await trader(world)
    await client.put("/v1/limits", json={"limit": "per_trade", "value": 30_000}, headers=th)
    preview = await client.post(
        "/v1/paper-account/reset", json={"amount_rupees": 100_000}, headers=th
    )
    assert preview.json()["per_trade_after_paise"] == 120_000  # 1.2% of Rs 1,00,000
    done = await client.post(
        "/v1/paper-account/reset", json={"amount_rupees": 100_000, "confirm": True}, headers=th
    )
    assert done.status_code == 200, done.text
    row = world.store.state.t.account[uid]
    assert row.budget_paise == 10_000_000 and row.per_trade_loss_bps == 120
    b = (await client.get("/v1/limits")).json()
    assert _by(b, "per_trade")["paise"] == 120_000
    assert len(_actions(world, "limits.signed")) == 2  # the tighten, then the re-base


async def test_starting_again_on_the_standard_limits_writes_no_version(world: World) -> None:
    client, th, uid = await trader(world)
    preview = await client.post(
        "/v1/paper-account/reset", json={"amount_rupees": 100_000}, headers=th
    )
    assert preview.json()["per_trade_after_paise"] == 200_000
    await client.post(
        "/v1/paper-account/reset", json={"amount_rupees": 100_000, "confirm": True}, headers=th
    )
    assert uid not in world.store.state.t.account
    assert _by((await client.get("/v1/limits")).json(), "per_trade")["paise"] == 200_000


async def test_an_existing_signed_row_is_the_base_it_tightens_from(world: World) -> None:
    client, th, uid = await trader(world)
    world.store.state.t.account[uid] = RiskLimitRow(
        "account", 1_000_000, 100, 300, 1000, 500, Decimal(3), 2, 4, 30, 2, None
    )
    r = await client.put("/v1/limits", json={"limit": "per_trade", "value": 10_000}, headers=th)
    assert (
        r.status_code == 422 and r.json()["error"]["code"] == "unchanged"
    )  # 1% of 10,000 is Rs 100
    r = await client.put("/v1/limits", json={"limit": "trades", "value": 3}, headers=th)
    assert r.status_code == 200
    row = world.store.state.t.account[uid]
    assert (row.max_trades_per_day, row.max_open_positions, row.daily_loss_bps) == (3, 2, 300)


# --- feedback ---------------------------------------------------------------------


async def test_a_note_is_stored_and_audited_and_nothing_else(world: World) -> None:
    client, th, uid = await trader(world)
    r = await client.post(
        "/v1/feedback",
        json={
            "message": "  I wasn't sure why my oil stop moved  ",
            "screen": "positions",
            "path": "/positions",
            "contact_ok": True,
        },
        headers=th,
    )
    assert r.status_code == 201, r.text
    assert r.json()["message"] == "Sent. Thank you, we read every note."
    (row,) = world.store.state.feedback
    assert row.user_id == uid and row.message == "I wasn't sure why my oil stop moved"
    assert (row.screen, row.path, row.contact_ok) == ("positions", "/positions", True)
    (audit,) = _actions(world, "feedback.sent")
    assert "message" not in audit["inputs"]  # the words live in `feedback` only


async def test_a_blank_or_too_long_note_or_a_full_url_is_refused(world: World) -> None:
    client, th, _ = await trader(world)
    blank = await client.post("/v1/feedback", json={"message": "   "}, headers=th)
    assert blank.status_code == 422
    long = await client.post("/v1/feedback", json={"message": "x" * 2001}, headers=th)
    assert long.status_code == 422
    url = await client.post(
        "/v1/feedback", json={"message": "hi", "path": "https://evil.example/x"}, headers=th
    )
    assert url.status_code == 422
    assert world.store.state.feedback == []


async def test_notes_are_rate_limited_per_trader(world: World) -> None:
    client, th, _ = await trader(world)
    for i in range(5):
        r = await client.post("/v1/feedback", json={"message": f"note {i}"}, headers=th)
        assert r.status_code == 201
    r = await client.post("/v1/feedback", json={"message": "one more"}, headers=th)
    assert r.status_code == 429 and r.headers.get("Retry-After")
    world.clock.advance(hours=1, seconds=1)
    r = await client.post("/v1/feedback", json={"message": "an hour later"}, headers=th)
    assert r.status_code == 201


async def test_a_note_needs_a_session_and_the_csrf_header(world: World) -> None:
    client, _, _ = await trader(world)
    assert (await client.post("/v1/feedback", json={"message": "hi"})).status_code == 403
    anon = world.client_for(ip="198.51.100.9")
    assert (await anon.post("/v1/feedback", json={"message": "hi"})).status_code == 401


async def test_the_team_reads_notes_newest_first_and_contact_only_when_allowed(
    world: World,
) -> None:
    client, th, uid = await trader(world)
    await client.post("/v1/feedback", json={"message": "first"}, headers=th)
    world.clock.advance(minutes=1)
    await client.post("/v1/feedback", json={"message": "second", "contact_ok": True}, headers=th)

    trader_read = await client.get("/v1/admin/feedback")
    assert trader_read.status_code == 403

    admin = world.client_for(ip="198.51.100.10")
    await sign_in(world, admin, "founder@example.com")
    page = (await admin.get("/v1/admin/feedback", params={"limit": 1})).json()
    assert page["total"] == 2 and page["next_offset"] == 1
    (newest,) = page["items"]
    assert newest["message"] == "second" and newest["email"] == "ravi@example.com"
    older = (await admin.get("/v1/admin/feedback", params={"offset": 1})).json()
    assert older["items"][0]["message"] == "first" and older["items"][0]["email"] is None
    assert older["next_offset"] is None
    logged = [e for e in world.store.state.access_log if e["user_id"] == uid]
    assert logged and logged[-1]["purpose"] == "Read the feedback you sent"
