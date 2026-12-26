"""Module 6 against real Postgres, as the real runtime roles.

Skips until the schema in ``docs/schema-requests/module-6.md`` is in a
migration (see ``pg6`` in conftest). Seed rows are written as
``fortitude_system`` the way the engine writes them; every read goes through
``PgStore`` as ``fortitude_app`` or ``fortitude_admin``, so forced RLS and the
column grants are what is being tested.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError

from fortitude_api import summary, trades
from fortitude_api.admin_reports import BAKEOFF_SQL, build_bakeoff
from fortitude_api.store_pg import PgStore
from fortitude_api.why import build_trace
from fortitude_core.db import dispose_engines, get_engine

pytestmark = pytest.mark.db

T0 = datetime(2026, 11, 9, 4, 0, tzinfo=UTC)


class Rollback(Exception):
    """Raised inside a transaction to throw its writes away after asserting."""


@pytest.fixture
async def store(pg6: dict[str, str]) -> AsyncIterator[PgStore]:
    yield PgStore(get_engine(pg6["app"]), get_engine(pg6["admin"]))
    await dispose_engines()


@pytest.fixture
def seed(pg6: dict[str, str]) -> Iterator[psycopg.Connection[Any]]:
    sync = pg6["migrator"].replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(sync) as conn:
        conn.execute("set role fortitude_system")
        yield conn
        conn.commit()


def one(conn: psycopg.Connection[Any], sql: str, *args: Any) -> Any:
    row = conn.execute(sql, args).fetchone()
    return None if row is None else row[0]


def make_user(conn: psycopg.Connection[Any], role: str = "user") -> UUID:
    uid = one(
        conn,
        "insert into users (display_name, email, role) values (%s, %s, %s) returning id",
        "Tester",
        f"m6-{uuid4().hex[:10]}@example.com",
        role,
    )
    return uid  # type: ignore[no-any-return]


def make_instrument(conn: psycopg.Connection[Any]) -> UUID:
    n = uuid4().int % 900_000
    return one(  # type: ignore[no-any-return]
        conn,
        """insert into instruments (env, symbol, product_id, display_name, contract_value,
             quoting_asset, settling_asset, tick_size, max_leverage_venue,
             market_hours_profile, listed)
           values ('testnet', %s, %s, 'Gold', 1, 'USD', 'USD', 0.1, 20, 'always', false)
           returning id""",
        f"M6-{n}",
        100_000 + n,
    )


def seed_story(conn: psycopg.Connection[Any]) -> dict[str, Any]:
    """One user, one card, a bracket (entry, stop, target), transitions, fills, a risk
    check, audit rows, a nudge and a closed position."""
    uid, ins = make_user(conn), make_instrument(conn)
    tag = uuid4().hex[:6]
    card = one(
        conn,
        """insert into trade_cards (user_id, source_kind, owner_kind, env, instrument_id, side,
             body, max_loss_paise, status, expires_at, approved_at, approval_kind)
           values (%s, 'rules', 'manual', 'paper', %s, 'long', %s, 50000, 'sent',
                   %s, %s, 'tap') returning id""",
        uid,
        ins,
        json.dumps({"sentence": "Buy Gold with a stop below."}),
        T0 + timedelta(minutes=10),
        T0 + timedelta(seconds=30),
    )
    conn.execute(
        """insert into intent_receipts (user_id, trade_card_id, user_words, card_snapshot,
             card_hash, approval_kind) values (%s, %s, 'buy gold on a dip', '{}', %s, 'tap')""",
        (uid, card, b"x" * 32),
    )
    ids: dict[str, UUID] = {}
    for role, suffix, otype in (
        ("entry", "", "limit"),
        ("stop", "-S", "stop_market"),
        ("target", "-T", "limit"),
    ):
        ids[role] = one(
            conn,
            """insert into orders (user_id, trade_card_id, role, client_order_id, instrument_id,
                 side, order_type, size_contracts, filled_contracts, leverage, env, state)
               values (%s, %s, %s, %s, %s, %s, %s, 3, %s, 2, 'paper', 'protected')
               returning id""",
            uid,
            card,
            role,
            f"FT-{tag}{suffix}",
            ins,
            "long" if role == "entry" else "short",
            otype,
            3 if role == "entry" else 0,
        )
    bracket = one(
        conn,
        "insert into brackets (user_id, entry_order_id, stop_order_id, target_order_id, stop_qty)"
        " values (%s, %s, %s, %s, 3) returning id",
        uid,
        ids["entry"],
        ids["stop"],
        ids["target"],
    )
    conn.execute(
        "update orders set bracket_id = %s where id in (%s, %s, %s)",
        (bracket, ids["entry"], ids["stop"], ids["target"]),
    )
    for role, state, cause in (
        ("entry", "sent", "card"),
        ("entry", "filled", "venue"),
        ("stop", "sent", "card"),
    ):
        conn.execute(
            "insert into order_transitions (order_id, user_id, from_state, to_state, cause, at)"
            " values (%s, %s, null, %s, %s, %s)",
            (ids[role], uid, state, cause, T0 + timedelta(minutes=1)),
        )
    conn.execute(
        """insert into fills (user_id, order_id, venue_fill_id, price, size_contracts, fee_paise,
             liquidity, ts) values (%s, %s, %s, 2650.5, 3, 1234, 'taker', %s)""",
        (uid, ids["entry"], f"f-{tag}", T0 + timedelta(minutes=1)),
    )
    conn.execute(
        """insert into risk_checks (user_id, trade_card_id, phase, passed, results, engine_version)
           values (%s, %s, 'card_build', true, %s, 'v1')""",
        (
            uid,
            card,
            json.dumps(
                [{"check": 4, "passed": True, "message": "Margin spare 24%.", "values": {}}]
            ),
        ),
    )
    for action, kind, sid in (
        ("card.approved", "trade_card", str(card)),
        ("order.transition", "order", f"FT-{tag}"),
    ):
        conn.execute(
            "insert into audit_events (user_id, actor_kind, actor_id, action, subject_kind,"
            " subject_id, inputs) values (%s, 'system', 'engine', %s, %s, %s, '{}')",
            (uid, action, kind, sid),
        )
    conn.execute(
        "insert into audit_events (user_id, actor_kind, actor_id, action, subject_kind,"
        " subject_id, inputs) values (%s, 'user', %s, 'stop.moved', 'order', %s, %s)",
        (
            uid,
            str(uid),
            f"FT-{tag}-S",
            json.dumps(
                {
                    "from": "2640",
                    "to": "2645",
                    "previous_at_risk_paise": 49_100,
                    "at_risk_paise": 40_300,
                    "verdict": "passed",
                }
            ),
        ),
    )
    conn.execute(
        "insert into events (user_id, name, mode, props) values (%s, 'nudge_shown', 'rules', %s)",
        (uid, json.dumps({"card_id": str(card), "nudge": "cooldown"})),
    )
    conn.execute(
        """insert into positions (user_id, instrument_id, env, owner_kind, size_contracts,
             avg_entry, protected, protecting_bracket_id, realised_paise, fees_paise, gst_paise,
             funding_paise, exit_price, exit_reason, peak_contracts, opened_at, closed_at)
           values (%s, %s, 'paper', 'manual', 0, 2650.5, true, %s, 10000, 300, 54, 100, 2661,
                   'target', 3, %s, %s)""",
        (uid, ins, bracket, T0, T0 + timedelta(hours=2)),
    )
    conn.commit()
    return {"uid": uid, "tag": f"FT-{tag}", "entry": ids["entry"], "card": card}


async def test_the_trace_is_one_statement_and_carries_every_section(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    story = seed_story(seed)
    statements: list[str] = []

    def count(conn: Any, cursor: Any, statement: str, *a: Any) -> None:
        statements.append(statement)

    async with store.user(story["uid"]) as tx:
        event.listen(tx.conn.sync_connection, "before_cursor_execute", count)  # type: ignore[attr-defined]
        by_fortitude_id = await tx.order_trace(story["tag"])
        event.remove(tx.conn.sync_connection, "before_cursor_execute", count)  # type: ignore[attr-defined]
        by_uuid = await tx.order_trace(str(story["entry"]))
    assert len(statements) == 1, statements
    assert by_fortitude_id is not None and by_uuid is not None
    trace = build_trace(by_fortitude_id)
    assert trace["cause_recorded"] and trace["mode"] == "rules"
    assert trace["sections"][0]["title"] == "Cause"
    text_ = str(trace)
    for needle in (
        story["tag"],
        story["tag"] + "-S",
        story["tag"] + "-T",
        "buy gold on a dip",
        "Margin spare 24%",
        "A nudge was shown: cooldown",
        # Rs 100 of price move less Rs 3.54 fees and GST and Rs 1 funding: the
        # net, as the close preview and the close reply give it.
        "Final result: ₹95.46",
        "Stop moved from 2640 to 2645: at risk ₹491 to ₹403.",
    ):
        assert needle in text_, needle
    kinds = {a["action"] for a in by_fortitude_id["audit"]}
    assert kinds == {"card.approved", "order.transition", "stop.moved"}
    assert [m["to_price"] for m in trace["stop_moves"]] == ["2645"]
    # Only a stop move's inputs reach the page.
    assert all(a["inputs"] is None for a in by_fortitude_id["audit"] if a["action"] != "stop.moved")


async def test_another_trader_cannot_read_the_trace(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    story = seed_story(seed)
    stranger = make_user(seed)
    seed.commit()
    async with store.user(stranger) as tx:
        assert await tx.order_trace(story["tag"]) is None
        assert await tx.order_trace(str(story["entry"])) is None
        assert await tx.order_trace("FT-0000-0000") is None


async def test_the_completeness_query_finds_no_order_without_a_cause(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    seed_story(seed)
    admin = make_user(seed, "admin")
    seed.commit()
    async with store.admin(admin, "Checked that every order has a cause") as tx:
        inputs = await tx.health_inputs(datetime.now(UTC))
    assert inputs.causes_missing == 0


async def test_closed_trades_net_to_the_paise_and_feed_the_csv(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    story = seed_story(seed)
    # The target's fill, at the position's close: the exit leg the row names.
    seed.execute(
        """insert into fills (user_id, order_id, venue_fill_id, price, size_contracts, fee_paise,
             liquidity, ts)
           select %s, id, %s, 2661, 3, 0, 'maker', %s from orders where client_order_id = %s""",
        (story["uid"], f"x-{story['tag']}", T0 + timedelta(hours=2), f"{story['tag']}-T"),
    )
    seed.commit()
    async with store.user(story["uid"]) as tx:
        rows = await tx.closed_trades(None, None, 10)
        assert len(rows) == 1
        t = rows[0]
        assert (t.gross_paise, t.fees_paise, t.gst_paise, t.funding_paise) == (10000, 300, 54, 100)
        assert t.net_paise == 9546 and t.mode == "rules" and t.order_id == story["tag"]
        assert t.contracts == 3 and t.exit_reason == "target"
        assert t.close_order_id == f"{story['tag']}-T" and t.symbol.startswith("M6-")
        assert t.direction == "long"
        assert await tx.closed_trades(T0 + timedelta(days=1), None, 10) == []
        csv_bytes = trades.build_trades_csv(rows)
    assert b"95.46" in csv_bytes


async def test_alerts_are_held_released_and_private(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    a, b = make_user(seed), make_user(seed)
    seed.commit()
    async with store.user(a) as tx:
        aid = await tx.insert_alert(
            kind="x",
            severity="normal",
            ignores_quiet_hours=False,
            title="t",
            body="b",
            deep_link="/cards/1",
            payload={"dedupe_key": "k"},
            held=True,
            now=T0,
        )
        assert await tx.find_alert_by_dedupe("k") == aid
        assert [r.id for r in await tx.held_alerts()] == [aid]
        await tx.release_alert(aid, pushed_at=T0)
        assert await tx.held_alerts() == []
        assert await tx.mark_alert_read(aid, T0) and not await tx.mark_alert_read(aid, T0)
    async with store.user(b) as tx:
        assert await tx.get_alert(aid) is None
        assert await tx.find_alert_by_dedupe("k") is None


async def test_a_summary_is_one_per_day_and_private(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    a, b = make_user(seed), make_user(seed)
    seed.commit()
    day = date(2026, 11, 9)
    async with store.user(a) as tx:
        assert await tx.insert_summary(day, {"net_paise": 5}, T0)
        assert not await tx.insert_summary(day, {"net_paise": 6}, T0)
        got = await tx.get_summary(day)
        assert got is not None and got.body["net_paise"] == 5
    async with store.user(b) as tx:
        assert await tx.get_summary(day) is None


async def test_the_summary_job_over_real_rows(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    from api_helpers import build_world

    story = seed_story(seed)
    seed.commit()
    ctx, *_ = build_world()
    ctx.store = store
    ctx.clock = lambda: T0 + timedelta(hours=10, minutes=30)
    async with store.user(story["uid"]) as tx:
        await tx.upsert_prefs(
            decide_modes=None, home_variant=None, quiet_start=None, quiet_end=None, now=T0
        )
        assert await summary.build_daily_summary(ctx, tx, T0.date()) is not None
        assert await summary.build_daily_summary(ctx, tx, T0.date()) is None
        body = (await tx.get_summary(T0.date())).body  # type: ignore[union-attr]
    assert body["net_paise"] == 9546 and body["closed_count"] == 1


async def test_the_admin_cannot_read_what_the_model_wrote(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    admin = make_user(seed, "admin")
    seed.commit()
    async with store.admin(admin, "Checked the column grant") as tx:
        await tx.conn.execute(text("select id, user_id, cost_paise, outcome from ai_calls limit 1"))
        with pytest.raises(DBAPIError):
            await tx.conn.execute(text("select output from ai_calls limit 1"))


async def test_kill_switch_alerts_everyone_and_rolls_back_whole(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    admin = make_user(seed, "admin")
    traders = [make_user(seed) for _ in range(2)]
    seed.commit()
    with pytest.raises(Rollback):
        async with store.admin(admin, "Engaged the global kill switch") as tx:
            if (await tx.kill_state()).engaged:
                pytest.skip("a global switch is already engaged in this database")
            assert await tx.engage_kill(reason="test", now=T0)
            assert not await tx.engage_kill(reason="again", now=T0)
            ids = await tx.alert_every_trader(
                kind="trading_paused",
                title="t",
                body="b",
                deep_link="/home",
                payload={},
                now=T0,
            )
            assert set(traders) <= set(ids) and admin not in ids
            await tx.audit(
                actor=__import__("fortitude_core.audit", fromlist=["Actor"]).Actor(
                    "admin", str(admin)
                ),
                action="kill.engaged",
                subject=__import__("fortitude_core.audit", fromlist=["Subject"]).Subject(
                    "kill_switch", "global"
                ),
                inputs={"scope": "global"},
                payload={"scope": "global"},
                user_id=None,
            )
            assert await tx.release_kill(reason="done", now=T0)
            await tx.set_fix_hours("rules", "2.5", T0)
            raise Rollback
    async with store.admin(admin, "Checked nothing was left behind") as tx:
        assert not (await tx.kill_state()).engaged


async def test_a_trader_cannot_engage_or_alert_others(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    a, b = make_user(seed), make_user(seed)
    seed.commit()
    async with store.user(a) as tx:
        with pytest.raises(DBAPIError):
            await tx.conn.execute(
                text("insert into alerts (user_id, kind, title) values (:u, 'x', 'forged')"),
                {"u": b},
            )


async def test_the_bakeoff_query_returns_exactly_the_seeded_counts(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    # A window nobody else has used, so a second run does not see the first one's events.
    start = datetime(2100, 1, 1, tzinfo=UTC) + timedelta(days=15 * (uuid4().int % 2000))
    end = start + timedelta(days=14)
    admin = make_user(seed, "admin")
    u1, u2, u3, u4 = (make_user(seed) for _ in range(4))
    wk1, wk2 = start + timedelta(days=1), start + timedelta(days=9)

    def ev(
        uid: UUID,
        name: str,
        ts: datetime,
        sp: str | None,
        props: dict[str, Any] | None = None,
        mode: str = "rules",
    ) -> None:
        seed.execute(
            "insert into events (user_id, ts, name, mode, starting_point, props)"
            " values (%s, %s, %s, %s, %s, %s)",
            (uid, ts, name, mode, sp, json.dumps(props or {})),
        )

    for uid, ts, sp in (
        (u1, wk1, "charts"),
        (u1, wk2, "charts"),
        (u2, wk1, "charts"),
        (u2, wk2, "charts"),
        (u3, wk1, "charts"),
        (u4, wk1, "news"),
        (u1, wk1, None),
    ):
        ev(uid, "flow_started", ts, sp)
    for uid in (u1, u2, u3):
        ev(uid, "flow_completed", wk1, "charts")
    ev(u1, "clarity_answered", wk1, "charts", {"score": 5})
    ev(u2, "clarity_answered", wk1, "charts", {"score": 3})
    for cid, approval in (
        ("c1", "confirm_each"),
        ("c2", "confirm_each"),
        ("c3", "confirm_each"),
        ("c4", "automatic"),
    ):
        ev(u1, "card_shown", wk1, "charts", {"card_id": cid, "approval": approval})
    ev(u1, "card_expired", wk1, "charts", {"card_id": "c1", "reason": "timeout"})
    ev(
        u1, "card_expired", wk1, "charts", {"card_id": "c4", "reason": "timeout"}
    )  # automatic: ignored
    ev(u3, "safety_incident", wk1, "charts", {"kind": "x"})
    for _ in range(3):
        ev(u1, "prompt_sent", wk1, "charts")
    ev(u2, "strategy_on", wk1, "charts")
    seed.execute(
        "insert into ai_calls (user_id, ts, task, prompt_version, model, tier, cost_paise, outcome)"
        " values (%s, %s, 'readback_a', 'v1', 'm', 'small', 1000, 'ok'),"
        "        (%s, %s, 'agent_b', 'v1', 'm', 'small', 500, 'ok')",
        (u1, wk1, u2, wk1),
    )
    seed.commit()

    async with store.admin(admin, "Viewed the bake-off readout") as tx:
        rows = await tx.bakeoff_rows(start, end)
    cells = {(r.mode, r.starting_point): r for r in rows}
    assert len(rows) == 5 * 6
    allr, charts, news = (
        cells[("rules", "all")],
        cells[("rules", "charts")],
        cells[("rules", "news")],
    )
    assert (allr.traders, allr.started, allr.completed, allr.repeat_traders) == (4, 7, 3, 2)
    assert (allr.clarity_n, float(allr.clarity_avg or 0)) == (2, 4.0)
    assert (allr.cards_shown, allr.cards_expired, allr.safety_incidents) == (3, 1, 1)
    assert allr.untagged_events == 1 and allr.ai_cost_paise == 1000 and allr.active_traders == 2
    assert (charts.traders, charts.started, charts.completed, charts.repeat_traders) == (3, 5, 3, 2)
    assert (news.traders, news.started) == (1, 1)
    assert cells[("agent", "all")].ai_cost_paise == 500
    assert cells[("manual", "all")].started == 0  # a mode with no events is a row of zeros

    table = build_bakeoff(rows, start, end)
    rules = next(r for r in table["rows"] if r["mode"] == "rules")
    assert rules["cells"]["news"]["completion"] == "n<3"
    assert rules["cells"]["all"]["completion"] == "0.43"
    assert table["warning"] == "1 events without a starting point"

    # A different range is a different answer.
    async with store.admin(admin, "Viewed the bake-off readout") as tx:
        other = await tx.bakeoff_rows(start + timedelta(days=30), end + timedelta(days=30))
    assert {r.started for r in other} == {0}


def test_the_bakeoff_file_is_the_one_the_page_runs() -> None:
    assert "bakeoff_fix_hours" in BAKEOFF_SQL
