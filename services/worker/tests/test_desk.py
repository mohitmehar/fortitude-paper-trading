"""The desk end to end on in-memory stores: figures, seeded series, D5 timing."""

from __future__ import annotations

import socket
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest

from fortitude_api.strategies import parse_summary
from fortitude_worker.jobs.desk import run_desk_recheck
from fortitude_worker.lab.backtest import run_backtest
from fortitude_worker.lab.fixture import (
    FIXTURE_START,
    FIXTURE_WARNING,
    fixture_bars,
    fixture_inputs,
)
from fortitude_worker.lab.gate import GateResult, run_gate
from fortitude_worker.lab.launch import BETA_SLUGS, catalogue_seed, load_launch_strategies
from fortitude_worker.lab.models import CostProfile
from fortitude_worker.lab.rules import spec_hash
from fortitude_worker.lab.splice import splice_backwards
from fortitude_worker.pg.desk import CatalogueRow, NoData

NOW = datetime(2026, 11, 7, 3, 30, tzinfo=UTC)
INTRADAY = {s for s, spec in load_launch_strategies().items() if spec["timeframe"] != "1d"}


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_a: object, **_k: object) -> None:
        raise AssertionError("desk tests must not open a socket")

    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


class Memory:
    """A desk store with no candles of its own, or with the seeded ones as 'market' data."""

    def __init__(self, rows: list[CatalogueRow], *, market: bool = False) -> None:
        self.rows, self.market = rows, market
        self.outcomes: list[tuple[CatalogueRow, GateResult, dict[str, Any], Any]] = []

    async def watched(self) -> list[CatalogueRow]:
        return self.rows

    async def inputs(self, lab_key: str) -> Any:
        if not self.market:
            raise NoData("0 daily bars, need 250")
        return fixture_inputs(lab_key)

    async def record_outcome(
        self,
        row: CatalogueRow,
        result: GateResult,
        *,
        now: datetime,
        summary: dict[str, Any],
        change: Any,
        actor: str,
    ) -> bool:
        self.outcomes.append((row, result, summary, change))
        return change is not None


def candidates(status: str = "candidate", started: datetime | None = None) -> list[CatalogueRow]:
    return [
        CatalogueRow(str(uuid4()), r["slug"], r["version"], r["spec"], status, "not_run", started)
        for r in catalogue_seed()
    ]


def test_the_seed_is_the_three_launch_specs_in_plain_words() -> None:
    rows = catalogue_seed()
    assert [r["slug"] for r in rows] == list(load_launch_strategies())
    for r in rows:
        assert r["version"] == 1 and r["source_url"] and r["source_idea"] and r["one_liner"]


def test_fixture_bars_are_deterministic_and_marked() -> None:
    a, b = fixture_bars("GOLD"), fixture_bars("GOLD")
    assert a == b and a[0].ts == FIXTURE_START and len(a) == 3650
    assert fixture_bars("SP500") != fixture_bars("NASDAQ100")
    assert all(x.low <= x.open <= x.high and x.low <= x.close <= x.high for x in a)


async def test_without_candles_and_without_fixture_mode_nothing_runs() -> None:
    store = Memory(candidates())
    report = await run_desk_recheck(store, now=NOW)
    assert (
        report.checked == []
        and len(report.skipped) == len(catalogue_seed())
        and store.outcomes == []
    )


async def test_fixture_run_takes_passing_candidates_to_paper_and_marks_the_figures() -> None:
    store = Memory(candidates())
    report = await run_desk_recheck(store, now=NOW, fixture=True)
    assert sorted(report.to_paper) == sorted(report.passed) and report.passed
    assert report.listed == []
    for _row, result, summary, change in store.outcomes:
        assert summary["data_source"] == "fixture" and FIXTURE_WARNING in summary["warnings"]
        if result.passed:
            assert change.to_status.value == "Paper" and change.actor == "system:desk_recheck"
        else:
            assert change is None


async def test_summary_is_the_shape_the_api_reads_and_rebuilds_from_trades() -> None:
    store = Memory(candidates())
    await run_desk_recheck(store, now=NOW, fixture=True)
    for _row, result, summary, _ in store.outcomes:
        parsed = parse_summary(summary)  # None would leave the row out of the marketplace
        assert parsed is not None and parsed.trades == summary["trades"]
        assert parsed.worst_month_paise <= 0 or parsed.worst_month_paise <= parsed.net_pnl_paise
        keys = list(summary)
        # Rule 5: the worst figures come before the return.
        assert keys.index("worst_month_paise") < keys.index("net_pnl_paise")
        assert keys.index("deepest_fall_paise") < keys.index("net_pnl_paise")
        assert summary["equity"][-1][1] == summary["net_pnl_paise"]
        assert not any(isinstance(v, float) for v in summary.values())
        # the robustness line is the gate's own wording, stored verbatim
        assert result.robustness_lines[-1].endswith("resamples of the trades ended in a loss")


async def test_a_fixture_run_never_lists_even_after_14_days_with_signals() -> None:
    started = FIXTURE_START + timedelta(days=3000)
    rows = candidates("paper", started)
    store = Memory(rows)
    report = await run_desk_recheck(store, now=started + timedelta(days=20), fixture=True)
    assert report.listed == []


async def test_paper_becomes_listed_after_14_days_with_a_matching_signal() -> None:
    bars = fixture_bars("GOLD")
    from fortitude_worker.lab.backtest import run_backtest

    row = candidates("paper")[0]
    trades = run_backtest(row.spec, bars, fixture_inputs("GOLD")[2]).trades
    entry = trades[-1].entry_ts
    started = entry - timedelta(days=1)  # at least one signal since the paper run began
    row = replace(row, paper_started_at=started)
    store = Memory([row], market=True)
    early = await run_desk_recheck(store, now=started + timedelta(days=5))
    assert early.listed == []  # day 6 of 14: the card still says the forward check is unfinished
    late = await run_desk_recheck(store, now=started + timedelta(days=15))
    assert late.listed == [f"{row.slug}@1"]
    assert "matching the backtest" in store.outcomes[-1][3].reason


async def test_a_silent_paper_stage_is_never_listed_on_no_evidence() -> None:
    row = replace(candidates("paper")[0], paper_started_at=NOW - timedelta(days=40))
    store = Memory([row], market=True)  # data ends in 2025: no signal since the run began
    report = await run_desk_recheck(store, now=NOW)
    assert report.listed == [] and store.outcomes[0][3] is None


# ---- backup history (ADR 0009, the owner's Q27 decision) ------------------------------


def _at_sixty_percent(bar: Any) -> Any:
    k = Decimal("0.6")
    return replace(bar, open=bar.open * k, high=bar.high * k, low=bar.low * k, close=bar.close * k)


class WithBackup(Memory):
    """The venue has the last 200 seeded days; a backup holds all 3,650 at 60% of the level.

    The shape gold has in production: too short on its own, deep with the backup. The
    backup trades at a different number (oil's case), so a join by level would be wrong.
    """

    def __init__(self, rows: list[CatalogueRow], *, refuse: bool = False) -> None:
        super().__init__(rows)
        self.refuse = refuse
        self.asked: list[str] = []

    async def backup_inputs(self, lab_key: str) -> Any:
        self.asked.append(lab_key)
        if self.refuse:
            raise NoData(f"{lab_key}: no backup series")
        full, funding, instrument = fixture_inputs(lab_key)
        bars, report = splice_backwards(full[-200:], [_at_sixty_percent(b) for b in full])
        return bars, funding, instrument, report


async def test_backup_history_is_not_used_unless_the_owner_switched_it_on() -> None:
    store = WithBackup(candidates())
    report = await run_desk_recheck(store, now=NOW)
    assert report.checked == [] and len(report.skipped) == len(catalogue_seed())
    assert store.asked == [] and store.outcomes == []


async def test_with_the_flag_on_a_short_history_is_judged_on_the_backup_and_says_so() -> None:
    store = WithBackup(candidates())
    report = await run_desk_recheck(store, now=NOW, allow_backup=True)
    daily = [r for r in catalogue_seed() if r["spec"]["timeframe"] == "1d"]
    assert sorted(report.checked) == sorted(f"{r['slug']}@1" for r in daily)
    # The backup series is daily: an hourly rule is never judged on it.
    intraday = {f"{r['slug']}@1" for r in catalogue_seed() if r["spec"]["timeframe"] != "1d"}
    assert {n for n, _ in report.skipped} == intraday
    for row, result, summary, change in store.outcomes:
        assert summary["data_source"] == "backup"
        note = next(w for w in summary["warnings"] if w.startswith("Backtested on "))
        assert note.startswith("Backtested on 9 years of history from a backup source")
        assert FIXTURE_WARNING not in summary["warnings"]
        history = summary["history"]
        assert (history["own_bars"], history["backup_bars"]) == (200, 3450)
        assert history["years"] == 9 and history["return_correlation"] == "1.0000"
        # The gate is the same gate: judged directly on the same bars, the verdict matches.
        bars, funding, instrument, _ = await store.backup_inputs(str(row.spec["instrument"]))
        base = run_backtest(row.spec, bars, instrument, funding=funding)
        stress = run_backtest(
            row.spec, bars, instrument, funding=funding, costs=CostProfile().stressed()
        )
        direct = run_gate(base, stress, spec_hash=spec_hash(row.spec), now=NOW)
        assert result.outcome == direct.outcome and result.thresholds == direct.thresholds
        assert [t.passed for t in result.tests] == [t.passed for t in direct.tests]
        # A pass moves to Paper exactly as a market run would; a fail moves nowhere.
        if result.passed:
            assert change is not None and change.to_status.value == "Paper"
        else:
            assert change is None
        # The marketplace card reads the sentence back.
        parsed = parse_summary(summary)
        assert parsed is not None and parsed.data_source == "backup"
        assert parsed.history_note == note
    assert report.to_paper  # the seeded paths are built to pass, so the move is exercised


async def test_a_refused_backup_is_a_skip_with_both_reasons() -> None:
    store = WithBackup(candidates(), refuse=True)
    report = await run_desk_recheck(store, now=NOW, allow_backup=True)
    assert report.checked == [] and len(report.skipped) == len(catalogue_seed())
    for name, why in report.skipped:
        if name.split("@")[0] in INTRADAY:
            assert why.startswith("no 1h history to judge on")
        else:
            assert "need 250" in why and "no backup series" in why


async def test_a_backup_run_can_list_after_its_paper_stage_like_any_other() -> None:
    """Not a fixture run: the 14-day paper stage applies unchanged, and it can list."""
    store = WithBackup([])
    gold = next(r for r in candidates("paper") if r.spec["instrument"] == "GOLD")
    bars, funding, instrument, _ = await store.backup_inputs("GOLD")
    trades = run_backtest(gold.spec, bars, instrument, funding=funding).trades
    started = trades[-1].entry_ts - timedelta(days=1)
    store.rows = [replace(gold, paper_started_at=started)]
    early = await run_desk_recheck(store, now=started + timedelta(days=5), allow_backup=True)
    assert early.listed == []
    late = await run_desk_recheck(store, now=started + timedelta(days=15), allow_backup=True)
    assert late.listed == [f"{gold.slug}@1"]


class Hourly(Memory):
    """A store that also has the instrument's own hourly bars (``inputs_at``)."""

    def __init__(self, rows: list[CatalogueRow], bars: list[Any] | None) -> None:
        super().__init__(rows)
        self.bars = bars
        self.asked: list[tuple[str, str]] = []

    async def inputs_at(self, lab_key: str, timeframe: str) -> Any:
        self.asked.append((lab_key, timeframe))
        if self.bars is None:
            raise NoData(f"{lab_key}: 0 {timeframe} bars, need 200")
        _, funding, instrument = fixture_inputs(lab_key)
        return self.bars, funding, instrument


def _hourly_bars(days: int) -> list[Any]:
    """The seeded daily path replayed as hourly bars: one hour per seeded day."""
    daily = fixture_bars("GOLD")[-days:]
    start = datetime(2026, 4, 1, tzinfo=UTC)
    return [replace(b, ts=start + timedelta(hours=i)) for i, b in enumerate(daily)]


def _hourly_rows() -> list[CatalogueRow]:
    return [r for r in candidates() if r.slug == "gold-hourly-breakout"]


async def test_an_hourly_rule_is_judged_on_the_instruments_own_hourly_bars() -> None:
    bars = _hourly_bars(2000)
    store = Hourly(_hourly_rows(), bars)
    report = await run_desk_recheck(store, now=NOW)
    assert store.asked == [("GOLD", "1h")]
    assert report.checked == ["gold-hourly-breakout@1"]
    ((row, result, summary, _),) = store.outcomes
    assert summary["data_source"] == "market"
    # The same verdict as judging those hourly bars directly: nothing daily was read.
    _, funding, instrument = fixture_inputs("GOLD")
    base = run_backtest(row.spec, bars, instrument, funding=funding)
    stress = run_backtest(
        row.spec, bars, instrument, funding=funding, costs=CostProfile().stressed()
    )
    direct = run_gate(base, stress, spec_hash=spec_hash(row.spec), now=NOW)
    assert [t.passed for t in result.tests] == [t.passed for t in direct.tests]
    assert summary["trades"] == base.metrics.trades


async def test_an_hourly_rule_never_falls_back_to_the_fixture_or_the_backup_series() -> None:
    store = Hourly(_hourly_rows(), None)
    report = await run_desk_recheck(store, now=NOW, fixture=True, allow_backup=True)
    assert report.checked == [] and store.outcomes == []
    ((name, why),) = report.skipped
    assert name == "gold-hourly-breakout@1" and "0 1h bars, need 200" in why


# --- The owner's beta switch (DESK_BETA_SKIP_GATE, ADR 0011) ------------------------


def _never(slug: str, status: str, *, beta: bool) -> CatalogueRow:
    """A named row whose rule never fires: no trades, so nothing is positive."""
    spec = {
        "name": "Never fires",
        "version": 1,
        "instrument": "GOLD",
        "timeframe": "1d",
        "cases": [
            {
                "id": "never",
                "label": "Never",
                "direction": "long",
                "entry": {
                    "all_of": [{"type": "price_level", "op": "crosses_above", "price": "99999999"}]
                },
                "stop": {"pct_from_entry": "3"},
            }
        ],
    }
    return CatalogueRow(str(uuid4()), slug, 1, spec, status, "passed", None, beta)


def _few() -> list[CatalogueRow]:
    """Three daily gold rows, two named and one not: enough to see every path, quickly."""
    keep = {"gold-trend-quick-exit", "gold-ema-trend", "gold-trend-follower"}
    return [r for r in candidates() if r.slug in keep]


def _moves(store: Memory) -> list[tuple[str, str | None, bool | None, str]]:
    return [
        (
            row.slug,
            change.to_status.value if change else None,
            change.beta_unchecked if change else None,
            result.outcome,
        )
        for row, result, _summary, change in store.outcomes
    ]


async def test_beta_switch_off_changes_nothing() -> None:
    plain, named = Memory(_few(), market=True), Memory(_few(), market=True)
    a = await run_desk_recheck(plain, now=NOW)
    b = await run_desk_recheck(named, now=NOW, beta_skip_gate=False, beta_slugs=BETA_SLUGS)
    assert _moves(plain) == _moves(named) and _moves(plain)
    assert (a.to_paper, a.listed, a.demoted) == (b.to_paper, b.listed, b.demoted)
    assert b.beta_listed == [] and all(not m[2] for m in _moves(named))


async def test_beta_switch_on_lists_only_the_named_strategies_whose_backtest_is_positive() -> None:
    store = Memory(_few(), market=True)
    report = await run_desk_recheck(store, now=NOW, beta_skip_gate=True, beta_slugs=BETA_SLUGS)
    listed = 0
    for row, result, _summary, change in store.outcomes:
        tests = {t.name: t.passed for t in result.tests}
        positive = tests["positive_after_costs"] and tests["survives_2x_costs"]
        if row.slug not in BETA_SLUGS:
            # Not named: the ordinary rules, so never straight to Listed.
            assert change is None or change.to_status.value == "Paper"
            assert change is None or not change.beta_unchecked
        elif positive:
            assert change is not None and change.to_status.value == "Listed"
            assert change.beta_unchecked and "Backtested only" in change.reason
            listed += 1
        else:
            assert change is None
        # The gate still ran and its real verdict is what is stored.
        assert result.outcome in ("passed", "did_not_pass")
    assert listed and sorted(report.beta_listed) == sorted(
        f"{r.slug}@{r.version}" for r, _, _, c in store.outcomes if c and c.beta_unchecked
    )
    assert report.listed == []


async def test_beta_switch_never_lists_from_the_fixture() -> None:
    store = Memory(candidates())
    report = await run_desk_recheck(
        store, now=NOW, fixture=True, beta_skip_gate=True, beta_slugs=BETA_SLUGS
    )
    assert report.beta_listed == [] and report.listed == []
    assert all(c is None or c.to_status.value == "Paper" for _, _, _, c in store.outcomes)


async def test_a_beta_listing_that_stops_being_positive_goes_to_watch() -> None:
    row = _never("gold-never", "listed", beta=True)
    store = Memory([row], market=True)
    report = await run_desk_recheck(
        store, now=NOW, beta_skip_gate=True, beta_slugs=frozenset({"gold-never"})
    )
    assert report.demoted == ["gold-never@1"]
    ((_, _, _, change),) = store.outcomes
    assert change.to_status.value == "Watch" and not change.beta_unchecked


async def test_with_the_switch_off_a_beta_listing_that_does_not_pass_goes_to_watch() -> None:
    store = Memory([_never("gold-never", "listed", beta=True)], market=True)
    report = await run_desk_recheck(store, now=NOW)
    assert report.demoted == ["gold-never@1"]


async def test_a_positive_beta_listing_stays_listed_while_the_switch_is_on() -> None:
    store = Memory(_few(), market=True)
    await run_desk_recheck(store, now=NOW, beta_skip_gate=True, beta_slugs=BETA_SLUGS)
    beta = [(r, c) for r, _, _, c in store.outcomes if c and c.beta_unchecked]
    assert beta
    rows = [replace(r, status="listed", beta_unchecked=True) for r, _ in beta]
    again = Memory(rows, market=True)
    report = await run_desk_recheck(again, now=NOW, beta_skip_gate=True, beta_slugs=BETA_SLUGS)
    assert report.demoted == [] and all(c is None for _, _, _, c in again.outcomes)
