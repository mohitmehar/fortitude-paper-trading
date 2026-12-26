"""The Postgres sinks, as ``fortitude_system``, against the migrated schema."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from fortitude_core.db import as_system
from fortitude_worker.lab.gate import run_gate
from fortitude_worker.lab.launch import load_launch_strategies
from fortitude_worker.lab.lifecycle import Status, StatusChange
from fortitude_worker.lab.testing_data import synthetic_result
from fortitude_worker.news.models import NewsItem, ScreenLogRow
from fortitude_worker.pg import capability
from fortitude_worker.pg.desk import PgDeskStore
from fortitude_worker.pg.market import PgCalendarSource
from fortitude_worker.pg.news import PgNewsStore
from fortitude_worker.pg.scan import PgScanSink
from fortitude_worker.runner import JobSkipped
from fortitude_worker.scanner.models import IdeaRecord, Observation

pytestmark = pytest.mark.db

NOW = datetime(2026, 11, 7, 3, 0, tzinfo=UTC)
SUMMARY = {"trades": 0}


async def need(engine: AsyncEngine, name: str) -> None:
    gaps = await capability.missing(engine, name)
    if gaps:
        pytest.skip(f"schema not migrated: {gaps}")


# ---- capability ------------------------------------------------------------


async def test_capability_reports_gaps_without_creating_anything(engine: AsyncEngine) -> None:
    from fortitude_worker.pg.capability import Need

    capability.CAPABILITIES  # noqa: B018 - the public table exists
    original = capability.CAPABILITIES
    try:
        capability.CAPABILITIES = {"x": (Need("no_such_table_xyz"), Need("jobs", ("nope",)))}  # type: ignore[misc]
        gaps = await capability.missing(engine, "x")
        assert gaps == ["table no_such_table_xyz", "jobs.nope"]
        with pytest.raises(JobSkipped, match="waiting on the schema"):
            await capability.require(engine, "x")
    finally:
        capability.CAPABILITIES = original  # type: ignore[misc]
    async with as_system(engine) as conn:
        assert (
            await conn.execute(text("select to_regclass('public.no_such_table_xyz')"))
        ).scalar() is None


# ---- news ------------------------------------------------------------------


def item(
    url: str, *, title: str = "Gold edges lower", status: str = "clean", inst: str = "XAUTUSD"
) -> NewsItem:
    return NewsItem(
        url=url,
        title=title if status == "clean" else "",
        domain="example.com",
        published=NOW - timedelta(hours=2),
        instruments=(inst,),
        fetched_at=NOW,
        screen_status=status,  # type: ignore[arg-type]
    )


async def test_news_upsert_unions_instruments_and_quarantine_wins(engine: AsyncEngine) -> None:
    await need(engine, "news")
    store = PgNewsStore(engine)
    url = f"https://example.com/{uuid4().hex}"
    since = NOW - timedelta(days=1)

    await store.upsert([item(url)])
    await store.upsert([item(url, inst="SLVONUSD")])
    seen = await store.visible("SLVONUSD", since)
    assert [i.url for i in seen] == [url] and set(seen[0].instruments) == {"XAUTUSD", "SLVONUSD"}

    await store.upsert([item(url, status="quarantined")])
    assert [i for i in await store.visible("XAUTUSD", since) if i.url == url] == []
    async with as_system(engine) as conn:
        r = (
            await conn.execute(
                text("select title, screen_status from news_items where url = :u"), {"u": url}
            )
        ).one()
    assert (r.title, r.screen_status) == ("", "quarantined"), "the flagged text is not kept"

    await store.upsert([item(url)])  # a clean re-sighting cannot launder it
    assert [i for i in await store.visible("XAUTUSD", since) if i.url == url] == []


async def test_known_clean_and_a_resighting_keeps_the_stored_title(engine: AsyncEngine) -> None:
    await need(engine, "news")
    store = PgNewsStore(engine)
    clean, flagged, unseen = (f"https://example.com/{uuid4().hex}" for _ in range(3))
    await store.upsert([item(clean, title="Gold slips"), item(flagged, status="quarantined")])
    assert await store.known_clean([clean, flagged, unseen]) == {clean}
    assert await store.known_clean([]) == set()

    # What the news job writes for a headline it did not screen again: no title.
    await store.upsert([item(clean, title="", inst="TSTKNOWN")])
    seen = await store.visible("XAUTUSD", NOW - timedelta(days=1))
    assert [(i.url, i.title) for i in seen if i.url == clean] == [(clean, "Gold slips")]


async def test_news_success_stamp_and_append_only_screen_log(engine: AsyncEngine) -> None:
    await need(engine, "news")
    store = PgNewsStore(engine)
    inst = f"T{uuid4().hex[:8]}"
    assert await store.last_success(inst) is None
    await store.mark_success(inst, NOW)
    await store.mark_success(inst, NOW + timedelta(minutes=15))
    assert await store.last_success(inst) == NOW + timedelta(minutes=15)

    ref = f"https://example.com/{uuid4().hex}"
    await store.log_screen(
        ScreenLogRow("gdelt_title", ref, "suspicious", "ignore_previous", "rules", NOW)
    )
    async with as_system(engine) as conn:
        verdict = (
            await conn.execute(
                text("select verdict from screen_log where item_ref = :r"), {"r": ref}
            )
        ).scalar_one()
        assert verdict == "quarantined"
        with pytest.raises(DBAPIError):  # append-only by trigger: a correction is a new row
            await conn.execute(
                text("update screen_log set verdict = 'clean' where item_ref = :r"), {"r": ref}
            )


# ---- scanner ---------------------------------------------------------------


async def test_scan_sink_stores_observations_and_never_overwrites_an_idea(
    engine: AsyncEngine,
) -> None:
    await need(engine, "scan")
    sink = PgScanSink(engine)
    sym = f"T{uuid4().hex[:8]}"
    url = f"https://example.com/{sym}"
    await sink.write_observations(
        [Observation("binance", sym, "funding_rate", Decimal("0.0001"), "fraction", url, NOW)]
    )
    idea = IdeaRecord("src", url, "A title", "A line", NOW)
    await sink.write_ideas([idea])
    async with as_system(engine) as conn:
        await conn.execute(
            text("update strategy_ideas set state = 'rejected' where source_url = :u"), {"u": url}
        )
    await sink.write_ideas([idea])  # next week's scan sees it again
    async with as_system(engine) as conn:
        value = (
            await conn.execute(
                text("select value from market_observations where symbol = :s"), {"s": sym}
            )
        ).scalar_one()
        rows = (
            await conn.execute(
                text("select state from strategy_ideas where source_url = :u"), {"u": url}
            )
        ).all()
    assert value == Decimal("0.0001") and [r.state for r in rows] == ["rejected"]


# ---- calendar --------------------------------------------------------------


async def test_calendar_source_reads_events_in_a_window(engine: AsyncEngine) -> None:
    inst = f"T{uuid4().hex[:8]}"
    async with as_system(engine) as conn:
        await conn.execute(
            text(
                "insert into calendar_events (ts, kind, instruments, title) "
                "values (:ts, 'CPI', cast(:i as text[]), 'wire-worker test event')"
            ),
            {"ts": NOW + timedelta(days=2), "i": [inst]},
        )
    got = await PgCalendarSource(engine).events(NOW, NOW + timedelta(days=30), inst)
    assert [e.kind for e in got] == ["CPI"] and got[0].instruments == (inst,)
    assert await PgCalendarSource(engine).events(NOW, NOW + timedelta(days=1), inst) == []


# ---- desk ------------------------------------------------------------------


async def test_desk_verdict_and_demotion_are_one_transaction_with_a_listing_event(
    engine: AsyncEngine,
) -> None:
    await need(engine, "desk")
    slug = f"wire-worker-{uuid4().hex[:8]}"
    spec = dict(load_launch_strategies()["gold-trend-follower"])
    async with as_system(engine) as conn:
        ids = {}
        for version, status in ((1, "listed"), (2, "paper")):
            ids[version] = (
                await conn.execute(
                    text(
                        "insert into strategy_catalogue (slug, version, name, one_liner, spec, "
                        "status, gate_status, gate_checked_at) values (:s, :v, 'wire-worker test', "
                        "'test', cast(:spec as jsonb), :st, 'passed', :t) returning id"
                    ),
                    {
                        "s": slug,
                        "v": version,
                        "spec": json.dumps(spec),
                        "st": status,
                        "t": NOW - timedelta(days=40),
                    },
                )
            ).scalar_one()
    store = PgDeskStore(engine)
    failing = run_gate(
        synthetic_result([-100] * 40),
        synthetic_result([-100] * 40, fee_multiplier="2"),
        spec_hash="h" * 8,
        now=NOW,
    )
    assert not failing.passed
    try:
        rows = {r.version: r for r in await store.watched() if r.slug == slug}
        assert set(rows) == {1, 2}

        demotion = StatusChange(
            slug,
            1,
            Status.LISTED,
            Status.WATCH,
            "Weekly re-check did not pass.",
            "system:test",
            NOW,
        )
        assert await store.record_outcome(
            rows[1], failing, now=NOW, summary=SUMMARY, change=demotion, actor="system:test"
        )
        # A paper strategy gets the verdict but is not moved when no change is passed.
        assert not await store.record_outcome(
            rows[2], failing, now=NOW, summary=SUMMARY, change=None, actor="system:test"
        )
        async with as_system(engine) as conn:
            got = {
                r.version: r
                for r in (
                    await conn.execute(
                        text(
                            "select version, status, gate_status, gate_checked_at, gate_result "
                            "from strategy_catalogue where slug = :s"
                        ),
                        {"s": slug},
                    )
                ).all()
            }
            events = (
                await conn.execute(
                    text(
                        "select from_status, to_status, actor, reason from strategy_listing_events "
                        "where slug = :s"
                    ),
                    {"s": slug},
                )
            ).all()
        assert (got[1].status, got[1].gate_status) == ("watch", "did_not_pass")
        assert (got[2].status, got[2].gate_status) == ("paper", "did_not_pass")
        assert got[1].gate_checked_at == NOW and got[1].gate_result["outcome"] == "did_not_pass"
        assert [(e.from_status, e.to_status, e.actor) for e in events] == [
            ("listed", "watch", "system:test")
        ]
        # The database refuses what the lifecycle already forbids: listed needs a passed gate.
        with pytest.raises(DBAPIError):
            async with as_system(engine) as conn:
                await conn.execute(
                    text("update strategy_catalogue set status = 'listed' where id = :i"),
                    {"i": ids[1]},
                )
    finally:
        async with as_system(engine) as conn:  # leave the shared catalogue tidy
            await conn.execute(
                text(
                    "update strategy_catalogue set status = 'retired', published = false "
                    "where slug = :s"
                ),
                {"s": slug},
            )


async def test_a_beta_listing_is_stored_with_its_flag_and_only_with_it(
    engine: AsyncEngine,
) -> None:
    """Migration 0039 (ADR 0011): listed without a pass needs ``beta_unchecked``."""
    await need(engine, "desk")
    slug = f"wire-beta-{uuid4().hex[:8]}"
    spec = dict(load_launch_strategies()["gold-trend-quick-exit"])
    async with as_system(engine) as conn:
        row_id = (
            await conn.execute(
                text(
                    "insert into strategy_catalogue (slug, version, name, one_liner, spec, "
                    "status, gate_status) values (:s, 1, 'wire-beta test', 'test', "
                    "cast(:spec as jsonb), 'candidate', 'not_run') returning id"
                ),
                {"s": slug, "spec": json.dumps(spec)},
            )
        ).scalar_one()
    store = PgDeskStore(engine)
    failing = run_gate(
        synthetic_result([-100] * 40),
        synthetic_result([-100] * 40, fee_multiplier="2"),
        spec_hash="h" * 8,
        now=NOW,
    )
    try:
        (row,) = [r for r in await store.watched() if r.slug == slug]
        assert row.beta_unchecked is False
        listing = StatusChange(
            slug, 1, Status.CANDIDATE, Status.LISTED, "Beta listing.", "system:test", NOW, True
        )
        assert await store.record_outcome(
            row, failing, now=NOW, summary=SUMMARY, change=listing, actor="system:test"
        )
        (row,) = [r for r in await store.watched() if r.slug == slug]
        assert (row.status, row.gate_status, row.beta_unchecked) == (
            "listed",
            "did_not_pass",
            True,
        )
        async with as_system(engine) as conn:
            audit = (
                await conn.execute(
                    text(
                        "select inputs->>'beta_unchecked' as beta from audit_events "
                        "where action = 'strategy.status_changed' and subject_id = :s"
                    ),
                    {"s": f"{slug}@1"},
                )
            ).scalar_one()
        assert audit == "true"
        # Without the flag the database still refuses a listing that did not pass.
        with pytest.raises(DBAPIError):
            async with as_system(engine) as conn:
                await conn.execute(
                    text("update strategy_catalogue set beta_unchecked = false where id = :i"),
                    {"i": row_id},
                )
    finally:
        async with as_system(engine) as conn:
            await conn.execute(
                text(
                    "update strategy_catalogue set status = 'retired', published = false "
                    "where slug = :s"
                ),
                {"s": slug},
            )


async def test_desk_seeds_judges_and_starts_paper_runs_on_seeded_bars(
    engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fortitude_api.strategies import parse_summary
    from fortitude_worker.jobs.desk import run_desk_recheck
    from fortitude_worker.lab.launch import catalogue_seed
    from fortitude_worker.pg import desk as pg_desk

    await need(engine, "desk")
    tag = uuid4().hex[:8]
    rows = [{**r, "slug": f"{r['slug']}-{tag}"} for r in catalogue_seed()]
    monkeypatch.setattr(pg_desk, "catalogue_seed", lambda: rows)

    class Mine(PgDeskStore):
        async def watched(self) -> list[Any]:
            return [r for r in await super().watched() if r.slug.endswith(tag)]

        async def inputs(self, lab_key: str) -> Any:
            raise pg_desk.NoData("no candles in this test")  # forces the seeded fixture

        async def inputs_at(self, lab_key: str, timeframe: str) -> Any:
            raise pg_desk.NoData("no candles in this test")  # the fixture is daily only

    daily = {r["slug"] for r in rows if r["spec"]["timeframe"] == "1d"}
    store = Mine(engine)
    try:
        assert len(await store.seed()) == len(rows)
        assert await store.seed() == []  # idempotent: nothing overwritten
        report = await run_desk_recheck(store, now=NOW, fixture=True)
        assert len(report.checked) == len(daily) and report.to_paper and report.listed == []
        assert {n.split("@")[0] for n, _ in report.skipped} == {r["slug"] for r in rows} - daily
        async with as_system(engine) as conn:
            got = (
                await conn.execute(
                    text(
                        "select slug, status, gate_status, paper_started_at, published, "
                        "backtest_summary from strategy_catalogue where slug like :p"
                    ),
                    {"p": f"%-{tag}"},
                )
            ).all()
            events = (
                await conn.execute(
                    text(
                        "select slug, from_status, to_status, actor from strategy_listing_events "
                        "where slug like :p"
                    ),
                    {"p": f"%-{tag}"},
                )
            ).all()
            audits = (
                await conn.execute(
                    text(
                        "select subject_id, inputs->>'to' as to_status from audit_events "
                        "where action = 'strategy.status_changed' and subject_id like :p"
                    ),
                    {"p": f"%-{tag}@1"},
                )
            ).all()
        paper = {r.slug for r in got if r.status == "paper"}
        assert paper and all(
            r.gate_status == "passed" and r.paper_started_at == NOW
            for r in got
            if r.status == "paper"
        )
        assert all(not r.published for r in got)
        for r in got:
            if r.slug not in daily:  # skipped: untouched, no figures
                assert r.status == "candidate" and not r.backtest_summary
                continue
            # every judged row has figures the api accepts, passed or not
            parsed = parse_summary(r.backtest_summary)
            assert parsed is not None and r.backtest_summary["data_source"] == "fixture"
        # rule 6: each move has its listing event and its audit row
        assert {e.slug for e in events} == paper == {a.subject_id.split("@")[0] for a in audits}
        assert {(e.from_status, e.to_status, e.actor) for e in events} == {
            ("candidate", "paper", "system:desk_recheck")
        }
    finally:
        async with as_system(engine) as conn:
            await conn.execute(
                text(
                    "update strategy_catalogue set status = 'retired', published = false "
                    "where slug like :p"
                ),
                {"p": f"%-{tag}"},
            )


async def test_rule_backtest_is_stored_for_its_owner_only(engine: AsyncEngine) -> None:
    from fortitude_worker.jobs.rule_backtest import run_rule_backtest
    from fortitude_worker.pg import desk as pg_desk
    from fortitude_worker.pg.backtests import PgRuleBacktestStore

    await need(engine, "rule_backtest")
    spec = dict(load_launch_strategies()["gold-trend-follower"])
    tag = uuid4().hex[:8]
    async with as_system(engine) as conn:
        ids = []
        for n in (1, 2):
            ids.append(
                (
                    await conn.execute(
                        text(
                            "insert into users (display_name, email) "
                            "values ('desk test', :e) returning id"
                        ),
                        {"e": f"desk-{n}-{tag}@example.com"},
                    )
                ).scalar_one()
            )
        uid, other = ids
        sid = (
            await conn.execute(
                text(
                    "insert into strategies (user_id, name, origin) "
                    "values (:u, :n, 'plain_words') returning id"
                ),
                {"u": uid, "n": f"desk test {tag}"},
            )
        ).scalar_one()
        vid = (
            await conn.execute(
                text(
                    "insert into strategy_versions (strategy_id, user_id, version, spec, "
                    "spec_hash, risk_per_case, assumptions_confirmed, created_by) "
                    "values (:s, :u, 1, cast(:spec as jsonb), decode(:h, 'hex'), "
                    "cast(:r as jsonb), true, 'user') returning id"
                ),
                {
                    "s": sid,
                    "u": uid,
                    "spec": json.dumps(spec),
                    "h": "ab" * 32,
                    "r": json.dumps({"trend": 50_000}),
                },
            )
        ).scalar_one()

    class NoCandles:
        async def inputs(self, lab_key: str) -> Any:
            raise pg_desk.NoData("none in this test")

    store = PgRuleBacktestStore(engine)
    assert await store.version(other, vid) is None  # rule 7: scoped by user, not by policy
    bt_id, report = await run_rule_backtest(
        store, NoCandles(), user_id=uid, version_id=vid, now=NOW, fixture=True
    )
    async with as_system(engine) as conn:
        bt = (
            await conn.execute(
                text(
                    "select user_id, status, metrics, robustness, skipped_signals "
                    "from backtests where id = :i and user_id = :u"
                ),
                {"i": bt_id, "u": uid},
            )
        ).one()
        n = (
            await conn.execute(
                text(
                    "select count(*) from backtest_trades where backtest_id = :i and user_id = :u"
                ),
                {"i": bt_id, "u": uid},
            )
        ).scalar_one()
    assert bt.status == "done" and bt.robustness["outcome"] == report.gate.outcome
    assert bt.metrics["total"]["trades"] == n > 0
    assert bt.metrics["source_tag"] == "seeded test data, not market prices"
