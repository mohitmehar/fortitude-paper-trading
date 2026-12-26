"""The curated calendar (T6): the trader's read, the curator's writes, the seed."""

from __future__ import annotations

import json
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from api_helpers import World, finish_onboarding, invite_and_sign_in, sign_in

from fortitude_api import curated_calendar
from fortitude_api.calendar_cli import load_seed
from fortitude_api.context import ServiceError

REPO = Path(__file__).resolve().parents[3]
SEED = REPO / "db" / "seeds" / "calendar" / "2026-11-17.json"


def body(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "kind": "CPI",
        "title": "US inflation figures",
        "instruments": ["XAUTUSD", "SPYBUSD"],
        "starts_at": "2026-11-10T13:30:00Z",
        "importance": "high",
        "source_url": "https://www.bls.gov/schedule/2026/home.htm",
        "source_note": "BLS 2026 release schedule",
    }
    return {**base, **kw}


async def curator(w: World) -> tuple[Any, dict[str, str]]:
    w.store.add_user(email="founder@example.com", role="admin")
    return w.client, await sign_in(w, w.client, "founder@example.com")


async def trader_of(w: World, ah: dict[str, str]) -> tuple[Any, dict[str, str]]:
    trader, th = await invite_and_sign_in(w, ah, w.client)
    await finish_onboarding(trader, th)
    return trader, th


# --- writes ------------------------------------------------------------------


async def test_the_curator_adds_changes_and_removes_with_an_audit_row_each(world: World) -> None:
    w = world
    admin, ah = await curator(w)

    added = await admin.post("/v1/admin/calendar", headers=ah, json=body())
    assert added.status_code == 201, added.text
    event = added.json()
    assert event["starts_at"] == "2026-11-10T13:30:00+00:00"
    assert event["source_note"] == "BLS 2026 release schedule"
    assert event["created_by"] is not None and event["removed_at"] is None

    changed = await admin.put(
        f"/v1/admin/calendar/{event['id']}",
        headers=ah,
        json=body(starts_at="2026-11-10T08:30:00-05:00", importance="medium"),
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["starts_at"] == "2026-11-10T13:30:00+00:00"
    assert changed.json()["importance"] == "medium"

    removed = await admin.delete(f"/v1/admin/calendar/{event['id']}", headers=ah)
    assert removed.status_code == 200, removed.text
    assert removed.json()["removed_at"] is not None
    # Removed is removed: a second removal and an edit both find nothing.
    again = await admin.delete(f"/v1/admin/calendar/{event['id']}", headers=ah)
    assert again.status_code == 404
    edit = await admin.put(f"/v1/admin/calendar/{event['id']}", headers=ah, json=body())
    assert edit.status_code == 404

    actions = [a["action"] for a in w.store.state.audit if a["action"].startswith("calendar")]
    assert actions == [
        "calendar_event.added",
        "calendar_event.changed",
        "calendar_event.removed",
    ]
    assert all(a["subject"].id == event["id"] for a in w.store.state.audit[-3:])


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"kind": "GDP"}, None),  # refused by the body model
        ({"instruments": ["BTCUSD"]}, "instruments"),
        ({"instruments": []}, None),
        ({"starts_at": "2026-11-10T13:30:00"}, "starts_at"),  # naive: which clock?
        ({"source_url": "http://www.bls.gov/"}, "source_url"),
        ({"source_note": ""}, None),
        ({"title": "line\u0007bell"}, "title"),
    ],
)
async def test_a_bad_event_is_refused_and_nothing_is_written(
    world: World, change: dict[str, Any], field: str | None
) -> None:
    w = world
    admin, ah = await curator(w)
    reply = await admin.post("/v1/admin/calendar", headers=ah, json=body(**change))
    assert reply.status_code == 422, reply.text
    if field is not None:
        assert reply.json()["error"]["field"] == field
    assert w.store.state.cal.rows == {}
    assert not [a for a in w.store.state.audit if a["action"].startswith("calendar")]


async def test_a_trader_cannot_write_the_calendar(world: World) -> None:
    w = world
    _, ah = await curator(w)
    trader, th = await trader_of(w, ah)
    reply = await trader.post("/v1/admin/calendar", headers=th, json=body())
    assert reply.status_code == 403
    assert w.store.state.cal.rows == {}


# --- the trader's read --------------------------------------------------------


async def test_a_trader_reads_live_events_in_the_window_soonest_first(world: World) -> None:
    w = world
    admin, ah = await curator(w)
    now = w.clock.now  # Mon 9 Nov 2026, 04:00 UTC
    later = now + timedelta(days=2)
    sooner = now + timedelta(hours=5)
    for when, title in ((later, "US inflation figures"), (sooner, "US oil stockpiles")):
        reply = await admin.post(
            "/v1/admin/calendar",
            headers=ah,
            json=body(
                title=title,
                kind="EIA" if "oil" in title else "CPI",
                instruments=["OILUSD"] if "oil" in title else ["XAUTUSD"],
                starts_at=when.isoformat(),
            ),
        )
        assert reply.status_code == 201
    past = await admin.post(
        "/v1/admin/calendar",
        headers=ah,
        json=body(starts_at=(now - timedelta(hours=1)).isoformat(), title="Done already"),
    )
    gone = await admin.post(
        "/v1/admin/calendar",
        headers=ah,
        json=body(starts_at=(now + timedelta(hours=1)).isoformat(), title="Removed"),
    )
    assert past.status_code == gone.status_code == 201
    await admin.delete(f"/v1/admin/calendar/{gone.json()['id']}", headers=ah)

    trader, _ = await trader_of(w, ah)
    answer = (await trader.get("/v1/calendar")).json()
    assert [e["title"] for e in answer["events"]] == ["US oil stockpiles", "US inflation figures"]
    assert "created_by" not in answer["events"][0]
    assert answer["from"] == now.isoformat()
    assert answer["to"] == (now + curated_calendar.DEFAULT_WINDOW).isoformat()

    gold = (await trader.get("/v1/calendar", params={"instrument": "XAUTUSD"})).json()
    assert [e["title"] for e in gold["events"]] == ["US inflation figures"]

    # The curator can see the removed one; the trader never can.
    full = (await admin.get("/v1/admin/calendar", params={"include_removed": "true"})).json()
    assert "Removed" in [e["title"] for e in full["events"]]
    sneaky = (
        await trader.get("/v1/admin/calendar", params={"include_removed": "true"})
    ).status_code
    assert sneaky == 403


async def test_the_read_carries_the_us_session_from_market_hours(world: World) -> None:
    w = world
    _, ah = await curator(w)
    trader, _ = await trader_of(w, ah)

    # 04:00 UTC Monday is 23:00 Sunday in New York: shut, opening 09:30 ET.
    shut = (await trader.get("/v1/calendar")).json()["us_market"]
    assert shut == {
        "open": False,
        "reason": "weekend",
        "next_open_at": "2026-11-09T14:30:00+00:00",
        "next_close_at": None,
    }

    w.clock.now = datetime(2026, 11, 9, 15, 0, tzinfo=UTC)
    assert (await trader.get("/v1/calendar")).json()["us_market"]["open"] is True

    # A holiday from market_holidays shuts it.
    w.store.state.cal.holidays.append((date(2026, 11, 9), "closed", None))
    holiday = (await trader.get("/v1/calendar")).json()["us_market"]
    assert holiday["open"] is False and holiday["reason"] == "holiday"


@pytest.mark.parametrize(
    "params",
    [
        {"instrument": "BTCUSD"},
        {"from": "2026-11-09T00:00:00"},
        {"from": "2026-11-09T00:00:00Z", "to": "2026-11-08T00:00:00Z"},
        {"from": "2026-11-09T00:00:00Z", "to": "2027-03-01T00:00:00Z"},
    ],
)
async def test_a_bad_window_is_refused(world: World, params: dict[str, str]) -> None:
    w = world
    _, ah = await curator(w)
    trader, _ = await trader_of(w, ah)
    reply = await trader.get("/v1/calendar", params=params)
    assert reply.status_code in (404, 422), reply.text


async def test_signed_out_is_refused(world: World) -> None:
    assert (await world.client_for(ip="192.0.2.8").get("/v1/calendar")).status_code == 401


# --- the seed ----------------------------------------------------------------


def test_the_shipped_seed_file_is_valid_and_every_row_names_its_source() -> None:
    items = load_seed(SEED)
    assert len(items) >= 5
    raw = json.loads(SEED.read_text(encoding="utf-8"))["events"]
    assert all(r["source_note"] and r["source_url"].startswith("https://") for r in raw)
    assert all(i.starts_at.tzinfo is UTC for i in items)
    assert {i.kind for i in items} >= {"CPI", "FOMC", "EIA", "JOBS", "CLAIMS", "earnings"}


def test_the_30_november_seed_is_valid_and_inside_its_window() -> None:
    path = REPO / "db" / "seeds" / "calendar" / "2026-11-30.json"
    items = load_seed(path)
    raw = json.loads(path.read_text(encoding="utf-8"))["events"]
    assert all(r["source_note"] and r["source_url"].startswith("https://") for r in raw)
    start, end = datetime(2026, 11, 30, tzinfo=UTC), datetime(2026, 12, 14, tzinfo=UTC)
    assert all(start <= i.starts_at < end for i in items)
    assert {i.kind for i in items} == {"EIA", "JOBS", "FOMC", "CPI"}


def test_the_2027_seed_has_every_date_its_sources_publish() -> None:
    items = load_seed(REPO / "db" / "seeds" / "calendar" / "2027.json")
    assert Counter(i.kind for i in items) == {"CPI": 12, "JOBS": 12, "FOMC": 8, "EIA": 53}
    assert len({(i.kind, i.starts_at) for i in items}) == len(items)
    new_york = ZoneInfo("America/New_York")
    clock = {k: {f"{i.starts_at.astimezone(new_york):%H:%M}" for i in items if i.kind == k}
             for k in ("CPI", "JOBS", "FOMC", "EIA")}  # fmt: skip
    # The same New York time all year is a UTC time that moves with daylight saving.
    assert clock == {
        "CPI": {"08:30"}, "JOBS": {"08:30"}, "FOMC": {"14:00"}, "EIA": {"10:30", "12:00"},
    }  # fmt: skip
    days = {"CPI": range(5), "JOBS": (4,), "FOMC": (2,), "EIA": (2, 3)}
    for i in items:
        local = i.starts_at.astimezone(new_york)
        assert local.weekday() in days[i.kind]
        assert (local.weekday() == 3) == (f"{local:%H:%M}" == "12:00") or i.kind != "EIA"


async def test_seeding_twice_adds_each_event_once(world: World) -> None:
    w = world
    aid = w.store.add_user(email="founder@example.com", role="admin")
    items = load_seed(SEED)
    async with w.store.admin(aid, "seed") as tx:
        added, present = await curated_calendar.seed_events(tx, aid, items, w.clock.now)
    assert (len(added), present) == (len(items), 0)
    async with w.store.admin(aid, "seed") as tx:
        added, present = await curated_calendar.seed_events(tx, aid, items, w.clock.now)
    assert (len(added), present) == (0, len(items))
    assert len(w.store.state.cal.rows) == len(items)
    seeded = [a for a in w.store.state.audit if a["action"] == "calendar_event.added"]
    assert len(seeded) == len(items)


def test_a_bad_seed_row_names_its_position(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"events": [body(), body(source_note="")]}), encoding="utf-8")
    with pytest.raises(ValueError, match="event 2 has a bad source_note"):
        load_seed(bad)


def test_fields_from_refuses_a_naive_time() -> None:
    with pytest.raises(ServiceError):
        curated_calendar.fields_from(
            body(starts_at=datetime(2026, 11, 10, 13, 30, tzinfo=UTC).replace(tzinfo=None))
        )
