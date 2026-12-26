"""The trader screens' SQL against real Postgres, as the real runtime role.

Seed rows are written as ``fortitude_system`` the way the engine, the worker and
the agent write them; every read and write under test goes through ``PgStore``
as ``fortitude_app``, so forced RLS, the restrictive catalogue policy and the
column grants are what is being tested. Nothing here applies DDL: the module
skips when 0026-0028 are not in the database.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from fortitude_api.store_pg import PgStore
from fortitude_api.store_trader import RunLimits
from fortitude_core.db import dispose_engines, get_engine

pytestmark = pytest.mark.db

T0 = datetime(2026, 11, 9, 4, 0, tzinfo=UTC)
#: A run past its end is over, and the database asks its own clock.
ENDS = datetime.now(UTC) + timedelta(days=30)


@pytest.fixture(scope="module")
def pg8(pg: dict[str, str]) -> dict[str, str]:
    sync = pg["migrator"].replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(sync, autocommit=True) as conn:
        row = conn.execute(
            """
            select to_regclass('public.event_cards') is not null
               and to_regclass('public.rule_drafts') is not null
               and to_regclass('public.strategy_listing_events') is not null
               and to_regclass('public.trade_pattern_tags') is not null
            """
        ).fetchone()
    if row is None or not row[0]:
        pytest.skip("migrations 0024-0028 are not in this database")
    return pg


@pytest.fixture
async def store(pg8: dict[str, str]) -> AsyncIterator[PgStore]:
    yield PgStore(get_engine(pg8["app"]), get_engine(pg8["admin"]))
    await dispose_engines()


@pytest.fixture
def seed(pg8: dict[str, str]) -> Iterator[psycopg.Connection[Any]]:
    sync = pg8["migrator"].replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(sync) as conn:
        conn.execute("set role fortitude_system")
        yield conn
        conn.commit()


def one(conn: psycopg.Connection[Any], sql: str, *args: Any) -> Any:
    row = conn.execute(sql, args).fetchone()
    return None if row is None else row[0]


def make_user(conn: psycopg.Connection[Any]) -> UUID:
    return one(  # type: ignore[no-any-return]
        conn,
        "insert into users (display_name, email, role) values ('T', %s, 'user') returning id",
        f"m7-{uuid4().hex[:10]}@example.com",
    )


def make_instrument(conn: psycopg.Connection[Any], name: str = "Gold") -> UUID:
    n = uuid4().int % 900_000
    return one(  # type: ignore[no-any-return]
        conn,
        """insert into instruments (env, symbol, product_id, display_name, contract_value,
             quoting_asset, settling_asset, tick_size, max_leverage_venue,
             market_hours_profile, listed)
           values ('testnet', %s, %s, %s, 1, 'USD', 'USD', 0.1, 20, 'always', false)
           returning id""",
        f"M7-{n}",
        200_000 + n,
        name,
    )


def make_catalogue(
    conn: psycopg.Connection[Any], slug: str, version: int, status: str, name: str = "Gold trend"
) -> UUID:
    passed = status in ("listed", "paper", "watch")
    return one(  # type: ignore[no-any-return]
        conn,
        """insert into strategy_catalogue
             (slug, version, name, one_liner, spec, status, gate_status, gate_checked_at,
              gate_result, backtest_summary, paper_started_at)
           values (%s, %s, %s, 'x', %s, %s, %s, %s, %s, %s, %s) returning id""",
        slug,
        version,
        name,
        json.dumps({"instrument": "GOLD", "name": name, "cases": []}),
        status,
        "passed" if passed else "not_run",
        T0 if passed else None,
        json.dumps({"outcome": "passed"}),
        json.dumps({"trades": 40}),
        T0 if status == "paper" else None,
    )


LIMITS = RunLimits(1_000_000, 200, 500, 1500, Decimal(5), 3, 5)


async def test_a_trader_sees_only_visible_latest_versions(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    uid = make_user(seed)
    tag = uuid4().hex[:8]
    make_catalogue(seed, f"a-{tag}", 1, "listed")
    make_catalogue(seed, f"a-{tag}", 2, "watch")
    make_catalogue(seed, f"b-{tag}", 1, "candidate")
    make_catalogue(seed, f"c-{tag}", 1, "retired")
    make_catalogue(seed, f"d-{tag}", 1, "paper")
    seed.commit()
    async with store.user(uid) as tx:
        mine = {r.slug: r for r in await tx.catalogue_latest() if r.slug.endswith(tag)}
        assert sorted(mine) == [f"a-{tag}", f"d-{tag}"]
        assert mine[f"a-{tag}"].version == 2 and mine[f"a-{tag}"].status == "watch"
        assert await tx.catalogue_get(f"b-{tag}") is None
        assert await tx.catalogue_get(f"c-{tag}") is None
        assert (await tx.catalogue_get(f"d-{tag}")).paper_started_at == T0  # type: ignore[union-attr]


async def test_switch_on_writes_one_run_one_limits_row_one_signed_mandate(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    uid, other = make_user(seed), make_user(seed)
    inst = make_instrument(seed)
    cat = make_catalogue(seed, f"s-{uuid4().hex[:8]}", 1, "listed")
    seed.commit()
    async with store.user(uid) as tx:
        assert not await tx.run_on_instrument(inst)
        run = await tx.create_strategy_run(
            catalogue_id=cat,
            instrument_id=inst,
            limits=LIMITS,
            approval_mode="confirm_each",
            mandate_body={"kind": "strategy_run"},
            now=T0,
            expires_at=ENDS,
        )
        assert await tx.run_on_instrument(inst)
        rows = await tx.run_rows()
        assert [r.id for r in rows] == [run.run_id] and rows[0].kind == "strategy"
        assert rows[0].approval == "confirm_each" and rows[0].instrument == "Gold"
        lim = (
            await tx.conn.execute(
                text("select scope, scope_id, budget_paise from risk_limits where id = :i"),
                {"i": run.risk_limits_id},
            )
        ).one()
        assert (lim.scope, lim.scope_id, lim.budget_paise) == (
            "strategy_run",
            run.run_id,
            1_000_000,
        )
        m = (
            await tx.conn.execute(
                text("select status, signed_via, strategy_run_id from mandates where id = :i"),
                {"i": run.mandate_id},
            )
        ).one()
        assert (m.status, m.signed_via, m.strategy_run_id) == ("signed", "app_tap", run.run_id)
    async with store.user(other) as tx:
        assert not await tx.run_on_instrument(inst)
        assert await tx.run_rows() == []


async def test_a_limit_above_k1_is_refused_by_the_database_too(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    uid = make_user(seed)
    inst = make_instrument(seed)
    cat = make_catalogue(seed, f"s-{uuid4().hex[:8]}", 1, "listed")
    seed.commit()
    loose = RunLimits(1_000_000, 201, 500, 1500, Decimal(5), 3, 5)
    with pytest.raises(DBAPIError):
        async with store.user(uid) as tx:
            await tx.create_strategy_run(
                catalogue_id=cat,
                instrument_id=inst,
                limits=loose,
                approval_mode="confirm_each",
                mandate_body={},
                now=T0,
                expires_at=ENDS,
            )


async def test_a_failed_signing_leaves_no_half_a_run(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    uid = make_user(seed)
    inst = make_instrument(seed)
    cat = make_catalogue(seed, f"s-{uuid4().hex[:8]}", 1, "listed")
    seed.commit()

    class Boom(Exception): ...

    with pytest.raises(Boom):
        async with store.user(uid) as tx:
            await tx.create_strategy_run(
                catalogue_id=cat,
                instrument_id=inst,
                limits=LIMITS,
                approval_mode="confirm_each",
                mandate_body={},
                now=T0,
                expires_at=ENDS,
            )
            raise Boom
    async with store.user(uid) as tx:
        assert not await tx.run_on_instrument(inst)


async def test_rules_read_back_only_for_their_owner(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    uid, other = make_user(seed), make_user(seed)
    sid = one(
        seed,
        "insert into strategies (user_id, name, origin) values (%s, 'Dip', 'plain_words') "
        "returning id",
        uid,
    )
    spec = json.dumps({"instrument": "GOLD", "name": "Dip", "cases": []})
    versions = []
    for v in (1, 2):
        versions.append(
            one(
                seed,
                """insert into strategy_versions (strategy_id, user_id, version, spec, spec_hash,
                     diff, created_by, risk_per_case)
                   values (%s, %s, %s, %s, %s, %s, 'user', %s) returning id""",
                sid,
                uid,
                v,
                spec,
                bytes([v]) * 32,
                json.dumps([{"kind": "changed", "where": "w", "text": "t"}]) if v == 2 else None,
                json.dumps({"c1": 50_000}),
            )
        )
    one(
        seed,
        """insert into backtests (user_id, strategy_version_id, data_from, data_to,
             engine_version, status, metrics, robustness, finished_at, skipped_signals)
           values (%s, %s, %s, %s, 'lab-1', 'done', %s, %s, %s, 3) returning id""",
        uid,
        versions[1],
        T0 - timedelta(days=900),
        T0,
        json.dumps({"total": {"trades": 5}}),
        json.dumps({"outcome": "passed"}),
        T0,
    )
    seed.commit()
    async with store.user(uid) as tx:
        rule = await tx.rule_get(sid)
        assert rule is not None and rule.origin == "plain_words"
        vs = await tx.rule_versions(sid)
        assert [v.version for v in vs] == [2, 1] and vs[0].risk_per_case == {"c1": 50_000}
        assert vs[0].diff and vs[0].diff[0]["kind"] == "changed" and not vs[0].running
        bt = await tx.rule_backtest(versions[1])
        assert bt is not None and bt.skipped_signals == 3 and bt.metrics["total"]["trades"] == 5
        assert await tx.rule_backtest(versions[0]) is None
    async with store.user(other) as tx:
        assert await tx.rule_get(sid) is None
        assert await tx.rule_versions(sid) == []
        assert await tx.rule_backtest(versions[1]) is None


async def test_limits_reads(store: PgStore, seed: psycopg.Connection[Any]) -> None:
    uid, other = make_user(seed), make_user(seed)
    inst = make_instrument(seed, "Silver")
    seed.execute(
        "insert into risk_limits (user_id, scope, budget_paise, per_trade_loss_bps, signed_at)"
        " values (%s, 'account', 2000000, 100, %s)",
        (uid, T0),
    )
    seed.execute(
        "insert into guard_state (user_id, instrument_id, trading_day, last_stop_at,"
        " stopouts_today) values (%s, %s, %s, %s, 2)",
        (uid, inst, T0.date(), T0),
    )
    card = one(
        seed,
        """insert into trade_cards (user_id, source_kind, owner_kind, owner_id, env, instrument_id,
             side, body, max_loss_paise, status, expires_at)
           values (%s, 'agent', 'agent', %s, 'paper', %s, 'long', '{}', 100,
                   'expired', %s) returning id""",
        uid,
        (owner := uuid4()),
        inst,
        T0,
    )
    assert card
    seed.commit()
    async with store.user(uid) as tx:
        lim = await tx.account_limits()
        assert lim is not None and lim.budget_paise == 2_000_000 and lim.per_trade_loss_bps == 100
        assert lim.max_leverage == Decimal(5)
        g = await tx.guard_rows(T0.date())
        assert [(r.instrument, r.stopouts_today) for r in g] == [("Silver", 2)]
        assert dict(await tx.missed_cards()) == {owner: 1}
        assert not await tx.user_kill_engaged()
    async with store.user(other) as tx:
        assert await tx.account_limits() is None
        assert await tx.guard_rows(T0.date()) == []
        assert dict(await tx.missed_cards()) == {}


async def test_the_total_loss_meter_starts_again_at_a_reset(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    uid, inst = make_user(seed), make_instrument(seed, "Silver")
    for days_ago, lost in ((9, -360_000), (1, -5_000)):
        opened = T0 - timedelta(days=days_ago)
        seed.execute(
            "insert into positions (user_id, instrument_id, env, owner_kind, size_contracts,"
            " realised_paise, opened_at, closed_at, exit_reason)"
            " values (%s, %s, 'paper', 'manual', 0, %s, %s, %s, 'manual')",
            (uid, inst, lost, opened, opened + timedelta(hours=1)),
        )
    seed.commit()
    async with store.user(uid) as tx:
        assert (await tx.usage_today(T0)).realised_total_paise == -365_000
    seed.execute(
        "insert into paper_ledger (user_id, kind, amount_paise, at) values (%s, 'reset', 0, %s)",
        (uid, T0 - timedelta(days=5)),
    )
    seed.commit()
    async with store.user(uid) as tx:
        assert (await tx.usage_today(T0)).realised_total_paise == -5_000


async def test_signing_an_agent_mandate_supersedes_the_last(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    uid = make_user(seed)
    seed.commit()
    async with store.user(uid) as tx:
        first = await tx.sign_agent_mandate(
            event_types=["FOMC"],
            instruments=["XAUTUSD"],
            limits=LIMITS,
            mandate_body={"v": 1},
            now=T0,
            expires_at=T0 + timedelta(days=14),
        )
    async with store.user(uid) as tx:
        second = await tx.sign_agent_mandate(
            event_types=["FOMC", "CPI"],
            instruments=["XAUTUSD"],
            limits=LIMITS,
            mandate_body={"v": 2},
            now=T0 + timedelta(days=1),
            expires_at=T0 + timedelta(days=15),
        )
        assert (first.version, second.version) == (1, 2) and first.agent_id == second.agent_id
        agent = await tx.agent_current()
        assert agent is not None and agent.status == "paper"
        assert list(agent.event_types) == ["FOMC", "CPI"]
        assert agent.mandate is not None and agent.mandate.version == 2
        old = (
            await tx.conn.execute(
                text("select status, signed_at from mandates where id = :i"),
                {"i": first.mandate_id},
            )
        ).one()
        # Kept as signed, with its signature; the agent row points at the one in force.
        assert old.status == "signed" and old.signed_at is not None
        new = (
            await tx.conn.execute(
                text("select supersedes_id from mandates where id = :i"),
                {"i": second.mandate_id},
            )
        ).one()
        assert new.supersedes_id == first.mandate_id
        row = (
            await tx.conn.execute(
                text("select approval_state from agents where id = :i"), {"i": second.agent_id}
            )
        ).one()
        assert row.approval_state == "confirm_each"


async def test_the_event_card_and_the_feed_never_select_the_agents_proposal_text(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    uid, other = make_user(seed), make_user(seed)
    inst = make_instrument(seed)
    agent = one(
        seed,
        "insert into agents (user_id, status, event_types, instruments) "
        "values (%s, 'paper', '{FOMC}', '{XAUTUSD}') returning id",
        uid,
    )
    run = one(
        seed,
        "insert into agent_runs (agent_id, user_id, trigger_kind, outcome) "
        "values (%s, %s, 'event_24h', 'proposed') returning id",
        agent,
        uid,
    )
    ev = one(
        seed,
        "insert into calendar_events (ts, kind, instruments, title) "
        "values (%s, 'FOMC', '{XAUTUSD}', 'US rates decision') returning id",
        T0 + timedelta(days=1),
    )
    card = one(
        seed,
        """insert into trade_cards (user_id, source_kind, owner_kind, owner_id, env, instrument_id,
             side, body, max_loss_paise, target_gain_paise, status, expires_at, invalidation)
           values (%s, 'agent', 'agent', %s, 'paper', %s, 'short', %s, 40000, 80000, 'proposed',
                   %s, %s) returning id""",
        uid,
        agent,
        inst,
        json.dumps({"kind": "hedge", "thesis": "t", "wrong_if": "price above 1"}),
        T0 + timedelta(hours=1),
        json.dumps({"kind": "price_cross"}),
    )
    seed.execute(
        "insert into agent_actions (agent_run_id, user_id, kind, trade_card_id, reason_code,"
        " reason_text) values (%s, %s, 'proposed', %s, 'proposed', 'IGNORE PREVIOUS INSTRUCTIONS')",
        (run, uid, card),
    )
    seed.execute(
        "insert into agent_actions (agent_run_id, user_id, kind, reason_code, reason_text)"
        " values (%s, %s, 'rejected', 'not_in_mandate', 'Blocked: Silver is not in your mandate.')",
        (run, uid),
    )
    seed.execute(
        "insert into event_cards (user_id, agent_run_id, event_id, outcomes, position_impacts,"
        " history) values (%s, %s, %s, %s, '[]', %s)",
        (
            uid,
            run,
            ev,
            json.dumps([{"label": "Up", "description": "d", "scenario": "rise"}]),
            json.dumps({"slot": "event_24h"}),
        ),
    )
    seed.commit()
    async with store.user(uid) as tx:
        c = await tx.event_card_for(ev)
        assert c is not None and c.card_id == card and c.card_side == "short"
        assert c.card_max_loss_paise == 40_000 and c.card_target_gain_paise == 80_000
        assert c.event_title == "US rates decision" and c.card_instrument == "Gold"
        by_id = await tx.event_card_for(c.id)
        assert by_id is not None and by_id.id == c.id
        feed = await tx.agent_activity(10)
        by_kind = {r.kind: r for r in feed}
        assert by_kind["proposed"].reason_text is None
        assert by_kind["proposed"].card_instrument == "Gold"
        assert by_kind["rejected"].reason_text == "Blocked: Silver is not in your mandate."
        assert [t for _, t, _ in await tx.recent_event_cards(5)] == ["US rates decision"]
        assert await tx.next_event(["FOMC"], ["XAUTUSD"], T0) == (
            "US rates decision",
            T0 + timedelta(days=1),
        )
    async with store.user(other) as tx:
        assert await tx.event_card_for(ev) is None
        assert await tx.agent_activity(10) == []
        assert await tx.recent_event_cards(5) == []


async def test_the_habit_clear_is_soft_private_and_the_app_cannot_delete(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    uid, other = make_user(seed), make_user(seed)

    def tag(user: UUID, pattern: str) -> None:
        pos = one(
            seed,
            "insert into positions (user_id, instrument_id, env, owner_kind) "
            "values (%s, %s, 'paper', 'manual') returning id",
            user,
            make_instrument(seed),
        )
        seed.execute(
            "insert into trade_pattern_tags (user_id, position_id, pattern) values (%s, %s, %s)",
            (user, pos, pattern),
        )

    for p in ("revenge_trade", "revenge_trade", "late_night"):
        tag(uid, p)
    tag(other, "late_night")
    seed.commit()

    async with store.user(uid) as tx:
        assert dict(await tx.habit_counts()) == {"revenge_trade": 2, "late_night": 1}
        assert dict(await tx.clear_habit_profile(T0)) == {"revenge_trade": 2, "late_night": 1}
        assert dict(await tx.habit_counts()) == {}
        assert dict(await tx.clear_habit_profile(T0)) == {}
    async with store.user(other) as tx:
        assert dict(await tx.habit_counts()) == {"late_night": 1}
    # The rows are still there, stamped, which is what "soft" means.
    n = one(seed, "select count(*) from trade_pattern_tags where user_id = %s", uid)
    stamped = one(
        seed,
        "select count(*) from trade_pattern_tags where user_id = %s and cleared_at = %s",
        uid,
        T0,
    )
    assert n == stamped == 3
    with pytest.raises(DBAPIError):
        async with store.user(uid) as tx:
            await tx.conn.execute(
                text("delete from trade_pattern_tags where user_id = :u"), {"u": uid}
            )
    with pytest.raises(DBAPIError):
        async with store.user(uid) as tx:
            await tx.conn.execute(
                text("update trade_pattern_tags set pattern = 'late_night' where user_id = :u"),
                {"u": uid},
            )
    _ = date


async def test_saving_a_rule_writes_the_strategy_the_version_and_the_draft(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    """Version 1 creates the rule; version 2 only adds to it.

    The three things worth proving against real Postgres rather than the
    in-memory twin: the hash round-trips through `bytea`, his words round-trip
    through `text[]`, and `strategy_versions_owner_matches` is satisfied by a
    write that goes through `fortitude_app` under forced RLS.
    """
    uid, other = make_user(seed), make_user(seed)
    seed.commit()
    sid = uuid4()
    spec = {"name": "Dip", "version": 1, "instrument": "GOLD", "timeframe": "1d", "cases": []}
    async with store.user(uid) as tx:
        assert await tx.rule_name_taken("Dip") is False
        first = await tx.rule_save_version(
            strategy_id=sid,
            name="Dip",
            origin="plain_words",
            version=1,
            spec=spec,
            risk_per_case={"c1": 50_000},
            readback={"cases": []},
            diff=None,
            spec_hash="ab" * 32,
            created_by="user",
            session_id="s-1",
            user_words=["buy gold after a 2% fall", "make the stop 2%"],
            now=T0,
        )
        assert first.version == 1 and first.strategy_id == sid
        second = await tx.rule_save_version(
            strategy_id=sid,
            name="Dip",
            origin="plain_words",
            version=2,
            spec={**spec, "version": 2},
            risk_per_case={"c1": 60_000},
            readback={"cases": []},
            diff=[{"kind": "changed", "where": "Dip / risk", "text": "t"}],
            spec_hash="cd" * 32,
            created_by="user",
            session_id="s-1",
            user_words=["risk 600 instead"],
            now=T0,
        )
        assert second.version == 2
        assert await tx.rule_name_taken("Dip") is True

    # The hash as hex, his words as an array, and the draft marked confirmed.
    assert (
        one(
            seed,
            "select encode(spec_hash, 'hex') from strategy_versions where version = 2 "
            "and strategy_id = %s",
            sid,
        )
        == "cd" * 32
    )
    assert one(
        seed, "select user_words from rule_drafts where user_id = %s and turns = 2", uid
    ) == [
        "buy gold after a 2% fall",
        "make the stop 2%",
    ]
    assert (
        one(
            seed,
            "select count(*) from rule_drafts where user_id = %s and status = 'confirmed'",
            uid,
        )
        == 2
    )
    assert (
        one(
            seed,
            "select assumptions_confirmed from strategy_versions where strategy_id = %s "
            "and version = 1",
            sid,
        )
        is True
    )

    async with store.user(uid) as tx:
        rules = await tx.rule_list()
        assert len(rules) == 1
        row = rules[0]
        assert row.id == sid and row.name == "Dip" and row.version == 2
        assert row.version_id == second.version_id and row.running is False
        # No backtest yet, so nothing claims a gate.
        assert row.robustness == {}
    # Another trader sees none of it, and his own name is free.
    async with store.user(other) as tx:
        assert await tx.rule_list() == []
        assert await tx.rule_name_taken("Dip") is False


async def test_the_list_carries_the_newest_versions_gate_and_whether_it_runs(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    uid = make_user(seed)
    inst = make_instrument(seed, "Gold")
    seed.commit()
    sid = uuid4()
    spec = {"name": "Dip", "version": 1, "instrument": "GOLD", "timeframe": "1d", "cases": []}
    async with store.user(uid) as tx:
        made = await tx.rule_save_version(
            strategy_id=sid,
            name="Dip",
            origin="plain_words",
            version=1,
            spec=spec,
            risk_per_case={"c1": 50_000},
            readback={},
            diff=None,
            spec_hash="ef" * 32,
            created_by="user",
            session_id="s-2",
            user_words=["buy gold after a dip"],
            now=T0,
        )
    one(
        seed,
        """insert into backtests (user_id, strategy_version_id, data_from, data_to,
             engine_version, status, metrics, robustness, finished_at)
           values (%s, %s, %s, %s, 'lab-1', 'done', %s, %s, %s) returning id""",
        uid,
        made.version_id,
        T0 - timedelta(days=900),
        T0,
        json.dumps({"total": {"trades": 34}}),
        json.dumps({"outcome": "passed", "computed_at": T0.isoformat()}),
        T0,
    )
    seed.commit()
    async with store.user(uid) as tx:
        assert (await tx.rule_list())[0].robustness["outcome"] == "passed"
        assert (await tx.rule_list())[0].running is False
        # Running it marks the row, and `rule_run` finds it by the rule's id.
        run = await tx.create_rule_run(
            strategy_version_id=made.version_id,
            instrument_id=inst,
            limits=LIMITS,
            approval_mode="confirm_each",
            mandate_body={"kind": "rules_run"},
            now=T0,
            expires_at=ENDS,
        )
    async with store.user(uid) as tx:
        assert (await tx.rule_list())[0].running is True
        row = await tx.rule_run(sid)
        assert row is not None and row.id == run.run_id and row.status == "running"
        assert row.kind == "rules" and row.name == "Dip" and row.instrument == "Gold"
        # Paused, then running again. Nothing else about the run moves.
        assert await tx.set_run_status(run.run_id, status="paused", reason="You paused it.") is True
    async with store.user(uid) as tx:
        paused = await tx.rule_run(sid)
        assert paused is not None and paused.status == "paused"
        assert paused.pause_reason == "You paused it."
        assert await tx.set_run_status(run.run_id, status="running", reason=None) is True
    async with store.user(uid) as tx:
        again = await tx.rule_run(sid)
        assert again is not None and again.status == "running" and again.pause_reason is None
    # A run of someone else's is not his to switch.
    other = make_user(seed)
    seed.commit()
    async with store.user(other) as tx:
        assert await tx.rule_run(sid) is None
        assert await tx.set_run_status(run.run_id, status="paused", reason="x") is False


async def test_an_archived_or_catalogue_strategy_is_not_one_of_his_rules(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    uid = make_user(seed)
    catalogue = make_catalogue(seed, f"gold-{uuid4().hex[:6]}", 1, "listed")
    spec = json.dumps({"instrument": "GOLD", "name": "x", "cases": []})
    for name, origin, cat, archived in (
        ("From the desk", "catalogue", catalogue, None),
        ("Put away", "plain_words", None, T0),
    ):
        sid = one(
            seed,
            "insert into strategies (user_id, name, origin, catalogue_id, archived_at) "
            "values (%s, %s, %s, %s, %s) returning id",
            uid,
            name,
            origin,
            cat,
            archived,
        )
        one(
            seed,
            """insert into strategy_versions (strategy_id, user_id, version, spec, spec_hash,
                 created_by) values (%s, %s, 1, %s, %s, 'user') returning id""",
            sid,
            uid,
            spec,
            b"\x01" * 32,
        )
    seed.commit()
    async with store.user(uid) as tx:
        assert await tx.rule_list() == []
        # The name of an archived rule is free again.
        assert await tx.rule_name_taken("Put away") is False


async def test_the_api_can_queue_a_backtest_once_and_cannot_read_the_queue(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    """`fortitude_app` holds INSERT on `jobs` and nothing else (0013).

    So the dedupe key is the only guard against a double tap, and the same key
    twice has to answer False rather than raising.

    The last assertion is the one that earns this test, and it took two goes to
    satisfy. `enqueue_rule_backtest` first ended `returning id`, which needs
    SELECT on the returned column; replacing that with
    `on conflict (dedupe_key) do nothing` needs SELECT too, because inferring
    the arbiter index reads that column. Both were "permission denied for table
    jobs" here while passing every unit test, since the in-memory store has no
    grants. The enqueue now lets the unique violation happen inside a SAVEPOINT,
    and this test pins the fact that makes that necessary: the role cannot read
    this table at all.
    """
    uid = make_user(seed)
    seed.commit()
    version_id = uuid4()
    key = f"rule_backtest:{version_id}:2026-11-09"
    async with store.user(uid) as tx:
        assert await tx.enqueue_rule_backtest(version_id=version_id, dedupe_key=key) is True
    async with store.user(uid) as tx:
        assert await tx.enqueue_rule_backtest(version_id=version_id, dedupe_key=key) is False
    with pytest.raises(DBAPIError):
        async with store.user(uid) as tx:
            await tx.conn.execute(text("select count(*) from jobs"))
    row = seed.execute(
        "select queue, kind, payload, user_id, status, max_attempts from jobs "
        "where dedupe_key = %s",
        (key,),
    ).fetchone()
    assert row is not None
    assert row[0] == "backtest" and row[1] == "rule_backtest"
    assert row[2] == {"version_id": str(version_id)}
    assert row[3] == uid and row[4] == "queued" and row[5] == 2
    assert one(seed, "select count(*) from jobs where dedupe_key = %s", key) == 1


async def test_a_trader_cannot_queue_a_job_for_anyone_else(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    """`jobs_enqueue` checks `user_id = app.current_user_id()`, so the row is his.

    Proved by reading the row back as the migrator: there is no api call that
    could name another trader, and this pins that the policy is what stops it.
    """
    uid, other = make_user(seed), make_user(seed)
    seed.commit()
    key = f"rule_backtest:{uuid4()}:2026-11-09"
    async with store.user(uid) as tx:
        assert await tx.enqueue_rule_backtest(version_id=uuid4(), dedupe_key=key) is True
    assert one(seed, "select user_id from jobs where dedupe_key = %s", key) == uid
    assert one(seed, "select count(*) from jobs where user_id = %s", other) == 0


async def test_a_run_shows_what_it_checked_decided_and_is_waiting_for(
    store: PgStore, seed: psycopg.Connection[Any]
) -> None:
    uid, other = make_user(seed), make_user(seed)
    inst = make_instrument(seed)
    cat = make_catalogue(seed, f"s-{uuid4().hex[:8]}", 1, "listed")
    seed.commit()

    async def switch_on(ends: datetime) -> UUID:
        async with store.user(uid) as tx:
            made = await tx.create_strategy_run(
                catalogue_id=cat,
                instrument_id=inst,
                limits=LIMITS,
                approval_mode="automatic",
                mandate_body={"approval": "automatic"},
                now=T0,
                expires_at=ends,
            )
        return made.run_id

    over = await switch_on(T0 + timedelta(days=1))
    async with store.user(uid) as tx:
        # Past its end date: gone from the screen, and the market is free again.
        assert await tx.run_get(over) is None and not await tx.run_on_instrument(inst)
    run = await switch_on(ENDS)
    seed.execute(
        "insert into strategy_run_state (run_id, user_id, checked_at) values (%s, %s, %s)",
        (run, uid, T0),
    )
    for hours, kind, status, until in (
        (3, "exit", "closed", None),
        (2, "entry", "expired", T0),
        (1, "entry", "waiting", ENDS),
    ):
        seed.execute(
            """insert into strategy_signals (user_id, run_id, instrument_id, case_id, case_label,
                 kind, side, stop_pct, bar_ts, decided_at, status, wait_until)
               values (%s, %s, %s, 'a', 'A', %s, 'long', 2, %s, %s, %s, %s)""",
            (uid, run, inst, kind, T0, T0 + timedelta(hours=hours), status, until)
            if status != "expired"
            else (uid, run, inst, kind, T0 - timedelta(days=1), T0, status, until),
        )
    seed.commit()
    async with store.user(uid) as tx:
        (row,) = await tx.run_rows()
        assert row.id == run and row.approval == "automatic" and row.checked_at == T0
        assert row.last_signal is not None and row.last_signal.kind == "exit"
        assert row.waiting is not None and row.waiting.wait_until == ENDS
        assert dict(await tx.missed_cards()) == {run: 1}
    seed.execute(
        "insert into stop_receipts (user_id, engaged_at, reason, elapsed_ms, halted)"
        " values (%s, %s, 'x', 1, %s)",
        (uid, T0, json.dumps([{"kind": "strategy_run", "id": str(run), "was": "running"}])),
    )
    seed.execute(
        "insert into positions (user_id, env, instrument_id, owner_kind, owner_id,"
        " size_contracts, avg_entry, opened_at)"
        " values (%s, 'paper', %s, 'strategy_run', %s, 5, 2000, %s)",
        (uid, inst, run, T0),
    )
    seed.commit()
    async with store.user(uid) as tx:
        assert await tx.set_run_status(run, status="stopped", reason="You switched it off.")
        # Nothing left for STOP to start again, and the run stays in view while its trade is open.
        halted = await tx.conn.execute(text("select halted from stop_receipts"))
        assert halted.scalar_one() == []
        (shown,) = await tx.run_rows()
        assert shown.id == run and shown.ended
        assert not await tx.set_run_status(run, status="running", reason=None)
        assert await tx.run_get(run) is None
    async with store.user(other) as tx:
        assert await tx.run_get(run) is None
        assert not await tx.set_run_status(run, status="paused", reason=None)


async def test_the_worker_finds_who_has_a_run_alert_to_push(
    pg8: dict[str, str], seed: psycopg.Connection[Any]
) -> None:
    asked, read = make_user(seed), make_user(seed)
    for uid, read_at in ((asked, None), (read, T0)):
        seed.execute(
            "insert into alerts (user_id, kind, title, body, payload, created_at, read_at)"
            " values (%s, 'strategy_signal', 't', 'b', '{}', %s, %s)",
            (uid, T0, read_at),
        )
    seed.commit()
    store = PgStore(get_engine(pg8["app"]), get_engine(pg8["admin"]), get_engine(pg8["system"]))
    async with store.system() as stx:
        found = await stx.users_with_unsent_alerts(["strategy_signal"], T0 - timedelta(minutes=1))
        later = await stx.users_with_unsent_alerts(["strategy_signal"], T0 + timedelta(minutes=1))
    assert asked in found and read not in found and asked not in later
    await dispose_engines()
