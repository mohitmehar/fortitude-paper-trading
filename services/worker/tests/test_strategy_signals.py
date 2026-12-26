"""The live half of a switched-on run (ADR 0015): what is judged, and what is only noted."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest

from fortitude_core.market_hours import MarketHolidays
from fortitude_worker.jobs.signals import judge, run_strategy_signals
from fortitude_worker.lab import backtest
from fortitude_worker.lab.backtest import run_backtest
from fortitude_worker.lab.launch import load_launch_strategies
from fortitude_worker.lab.models import DailyBar
from fortitude_worker.lab.rules import Evaluator
from fortitude_worker.lab.signals import Decider, Decision, Held
from fortitude_worker.lab.testing_data import HAND_INSTRUMENT, random_walk
from fortitude_worker.pg.desk import NoData
from fortitude_worker.pg.signals import LiveRun, NewSignal

LAUNCH = load_launch_strategies()
START = datetime(2026, 1, 1, tzinfo=UTC)
DAY = timedelta(days=1)
STEP = {"1d": DAY, "1h": timedelta(hours=1), "15m": timedelta(minutes=15)}
#: Long above the 2-day average, out below it. Small enough to follow by eye.
SPEC: dict[str, Any] = {
    **LAUNCH["gold-trend-quick-exit"],
}


def _rule(timeframe: str, *cases: dict[str, Any]) -> dict[str, Any]:
    named = [{"id": f"c{i}", "label": f"Case {i}", **c} for i, c in enumerate(cases)]
    return {
        "name": "A rule",
        "version": 1,
        "instrument": "GOLD",
        "timeframe": timeframe,
        "cases": [{"direction": "long", "stop": {"pct_from_entry": "1"}, **c} for c in named],
    }


#: What a trader's own typed rules turn into: clocks, weekdays, the US session, hours to
#: hold, a target, a short, and several cases sharing one market.
RULES: dict[str, dict[str, Any]] = {
    "rule: the US close on weekdays, six hours": _rule(
        "1h",
        {
            "entry": {
                "all_of": [
                    {"type": "us_session", "state": "closes"},
                    {"type": "weekday", "days": ["mon", "tue", "wed"], "tz": "UTC"},
                ]
            },
            "time_exit": {"after_hours": 6},
        },
    ),
    "rule: a dip or a jump, two cases": _rule(
        "1d",
        {
            "entry": {
                "all_of": [{"type": "price_change", "window_hours": 24, "op": "<=", "pct": "-2"}]
            },
            "target": {"pct_from_entry": "4"},
            "time_exit": {"after_days": 5},
        },
        {
            "direction": "short",
            "entry": {
                "all_of": [{"type": "price_change", "window_hours": 24, "op": ">=", "pct": "2"}]
            },
            "signal_exit": {"all_of": [{"type": "ma", "kind": "sma", "period": 5, "op": "below"}]},
        },
    ),
}
SPECS = {**LAUNCH, **RULES}


def bars(closes: Sequence[int], step: timedelta = DAY) -> list[DailyBar]:
    out = []
    for i, c in enumerate(closes):
        px = Decimal(c)
        out.append(DailyBar(START + step * i, px, px, px, px, Decimal(1)))
    return out


def live(spec: dict[str, Any], **changes: Any) -> LiveRun:
    run = LiveRun(
        id=uuid4(),
        user_id=uuid4(),
        instrument_id=uuid4(),
        status="running",
        started_at=START,
        expires_at=None,
        spec=spec,
        is_rule=False,
        risk_per_case={},
        last_bar_ts=None,
        armed={},
    )
    return replace(run, **changes)


@pytest.mark.parametrize("slug", sorted(SPECS))
def test_judging_live_gives_the_backtest_its_entries_and_exits(
    slug: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Feed candles one at a time, tell the job what the backtest held, compare."""
    spec = SPECS[slug]
    frame = str(spec["timeframe"])
    walk = random_walk(420, seed=11, drift_bps=3, vol_bps=350 if frame == "1d" else 60)
    series = [
        DailyBar(START + STEP[frame] * i, b.open, b.high, b.low, b.close, b.volume)
        for i, b in enumerate(walk)
    ]
    asked: list[tuple[int, Held | None, Decision, dict[str, bool]]] = []

    class Spy(Decider):
        def decide(self, i: int, held: Held | None) -> Decision:
            answer = super().decide(i, held)
            asked.append((i, held, answer, dict(self.armed)))
            return answer

    monkeypatch.setattr(backtest, "Decider", Spy)
    instrument = replace(HAND_INSTRUMENT, contract_value=Decimal("0.001"))
    run_backtest(spec, series, instrument, holidays=MarketHolidays())

    tail = asked[260:]
    armed = asked[259][3]
    fired = 0
    for i, held, answer, after in tail:
        run = live(
            spec,
            last_bar_ts=series[i - 1].ts,
            armed=armed,
            open_since=held.entry_ts + timedelta(seconds=40) if held else None,
            open_case=held.case.id if held else None,
        )
        now = series[i].ts + STEP[frame] + timedelta(seconds=30)
        verdict = judge(run, series[: i + 2], now=now, holidays=MarketHolidays())
        assert verdict is not None
        got = [(s.kind, s.case_id if s.kind == "entry" else s.exit_reason) for s in verdict.signals]
        want = [("entry", answer.entry.id)] if answer.entry else []
        want += [("exit", answer.exit)] if answer.exit else []
        assert got == want, f"bar {i}"
        assert all(s.status == "pending" for s in verdict.signals)
        assert verdict.armed == after
        armed = verdict.armed
        fired += len(got)
    if slug not in ("gold-hourly-breakout", "apple-pullback-hourly"):
        assert fired, "a comparison with no signal proves nothing"


def _spec_and_cross() -> tuple[dict[str, Any], list[DailyBar], int]:
    """A trend strategy, a flat-then-rising series, and the bar where it first fires."""
    series = bars([1000] * 230 + [1000 + 20 * k for k in range(1, 40)])
    ev = Evaluator(SPEC, series, None)
    first = next(i for i in range(230, len(series)) if ev.all_of(ev.cases[0].entry, i))
    return SPEC, series, first


def test_an_entry_carries_the_strategys_stop_and_no_invented_target() -> None:
    spec, series, i = _spec_and_cross()
    run = live(spec, last_bar_ts=series[i - 1].ts, armed={})
    got = judge(run, series[: i + 2], now=series[i + 1].ts, holidays=None)
    assert got is not None
    (signal,) = got.signals
    case = Evaluator(spec, series, None).cases[0]
    assert (signal.kind, signal.stop_pct, signal.target_pct) == (
        "entry",
        case.stop_pct,
        case.target_pct,
    )
    assert signal.stop_pct is not None and signal.stop_pct > 0
    assert signal.decided_at == series[i + 1].ts


def test_the_forming_candle_is_never_judged() -> None:
    spec, series, i = _spec_and_cross()
    run = live(spec, last_bar_ts=series[i - 1].ts)
    assert judge(run, series[: i + 1], now=series[i].ts, holidays=None) is None


def test_switching_on_mid_trend_waits_for_a_fresh_signal() -> None:
    spec, series, i = _spec_and_cross()
    on = series[i + 3].ts + timedelta(hours=2)
    got = judge(live(spec, started_at=on), series[: i + 6], now=series[i + 5].ts, holidays=None)
    assert got is not None and got.signals == ()
    assert not any(got.armed.values())


def test_a_candle_that_closed_before_he_switched_on_is_never_a_signal() -> None:
    """The first pass ran before the closing candle was stored, so the second pass sees it."""
    spec, series, i = _spec_and_cross()
    on = series[i].ts + DAY + timedelta(seconds=10)
    first = judge(live(spec, started_at=on), series[: i + 1], now=on, holidays=None)
    assert first is not None and first.last_bar_ts == series[i - 1].ts
    run = live(spec, started_at=on, last_bar_ts=first.last_bar_ts, armed=first.armed)
    got = judge(run, series[: i + 2], now=on + timedelta(minutes=1), holidays=None)
    assert got is not None and got.signals == () and not any(got.armed.values())
    assert got.last_bar_ts == series[i].ts


@pytest.mark.parametrize(
    ("changes", "late", "code"),
    [
        ({}, timedelta(minutes=61), "LATE"),
        ({"status": "paused"}, timedelta(0), "RUN_PAUSED"),
        ({"expires_at": START}, timedelta(0), "RUN_EXPIRED"),
    ],
)
def test_an_entry_that_cannot_be_taken_is_recorded_as_skipped(
    changes: dict[str, Any], late: timedelta, code: str
) -> None:
    spec, series, i = _spec_and_cross()
    run = live(spec, last_bar_ts=series[i - 1].ts, **changes)
    got = judge(run, series[: i + 2], now=series[i + 1].ts + late, holidays=None)
    assert got is not None
    (signal,) = got.signals
    assert (signal.status, signal.reason_code) == ("skipped", code)
    assert signal.note
    assert not got.armed[signal.case_id], "a skipped signal is still used up"


def _falling_after_entry() -> tuple[dict[str, Any], list[DailyBar], int, int]:
    spec, series, i = _spec_and_cross()
    down = bars([int(b.close) for b in series[: i + 4]] + [700] * 6)
    ev = Evaluator(spec, down, None)
    out = next(k for k in range(i + 1, len(down)) if ev.all_of(ev.cases[0].signal_exit, k))
    return spec, down, i, out


@pytest.mark.parametrize("status", ["running", "paused", "stopped", "expired"])
def test_an_exit_is_never_late_or_paused(status: str) -> None:
    spec, series, i, out = _falling_after_entry()
    run = live(
        spec,
        status=status,
        expires_at=START,
        last_bar_ts=series[i].ts,
        open_since=series[i + 1].ts + timedelta(minutes=1),
        open_case=Evaluator(spec, series, None).cases[0].id,
    )
    got = judge(run, series[: out + 2], now=series[out].ts + 30 * DAY, holidays=None)
    assert got is not None
    (signal,) = got.signals
    assert (signal.kind, signal.status, signal.exit_reason) == ("exit", "pending", "signal")


def test_a_waiting_entry_is_withdrawn_when_the_exit_comes_first() -> None:
    spec, series, i, out = _falling_after_entry()
    case = Evaluator(spec, series, None).cases[0].id
    run = live(
        spec,
        last_bar_ts=series[i].ts,
        armed={case: False},
        waiting_case=case,
        waiting_bar_ts=series[i].ts,
    )
    got = judge(run, series[: out + 2], now=series[out + 1].ts, holidays=None)
    assert got is not None and got.withdraw is not None
    assert got.signals == ()


@dataclass
class MemSignals:
    live: list[LiveRun]
    newest: datetime | None
    saved: list[tuple[LiveRun, tuple[NewSignal, ...]]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    looked: int = 0

    async def runs(self) -> list[LiveRun]:
        return self.live

    async def newest_closed(self, lab_key: str, timeframe: str) -> datetime | None:
        return self.newest

    async def problem(self, run: LiveRun, *, now: datetime, problem: str) -> None:
        self.problems.append(problem)

    async def seen(self, runs: Sequence[LiveRun], *, now: datetime) -> None:
        self.looked += len(runs)

    async def save(self, run: LiveRun, *, signals: Sequence[NewSignal], **_: Any) -> bool:
        self.saved.append((run, tuple(signals)))
        return True


@dataclass
class Bars:
    series: list[DailyBar]
    reads: int = 0
    short: bool = False
    backups: int = 0

    async def inputs_at(self, lab_key: str, timeframe: str) -> tuple[Any, Any, Any]:
        self.reads += 1
        if self.short:
            raise NoData("too short")
        return self.series, [], None

    async def backup_inputs(self, lab_key: str) -> tuple[Any, Any, Any, Any]:
        self.backups += 1
        return self.series, [], None, None

    async def holidays(self) -> MarketHolidays:
        return MarketHolidays()


async def test_nothing_is_loaded_until_a_candle_closes() -> None:
    spec, series, i = _spec_and_cross()
    store = MemSignals([live(spec, last_bar_ts=series[i].ts)], newest=series[i].ts)
    data = Bars(series[: i + 2])
    await run_strategy_signals(store, data, clock=lambda: series[i + 1].ts, allow_backup=False)
    assert (data.reads, store.looked, store.saved) == (0, 1, [])


async def test_one_broken_run_does_not_silence_the_others() -> None:
    spec, series, i = _spec_and_cross()
    broken = live({"instrument": "GOLD", "timeframe": "1d"}, last_bar_ts=series[i - 1].ts)
    good = live(spec, last_bar_ts=series[i - 1].ts)
    store = MemSignals([broken, good], newest=series[i].ts)
    report = await run_strategy_signals(
        store, Bars(series[: i + 2]), clock=lambda: series[i + 1].ts, allow_backup=False
    )
    assert report.failed == [str(broken.id)] and report.entries == 1
    assert len(store.problems) == 1


@pytest.mark.parametrize(("is_rule", "backups"), [(False, 1), (True, 0)])
async def test_only_a_marketplace_strategy_reads_the_extended_history(
    is_rule: bool, backups: int
) -> None:
    spec, series, i = _spec_and_cross()
    run = live(spec, last_bar_ts=series[i - 1].ts, is_rule=is_rule)
    data = Bars(series[: i + 2], short=True)
    store = MemSignals([run], newest=series[i].ts)
    await run_strategy_signals(store, data, clock=lambda: series[i + 1].ts, allow_backup=True)
    assert data.backups == backups
    assert len(store.problems) == (1 if is_rule else 0)


def test_which_specs_could_never_enter() -> None:
    from fortitude_worker.lab.rules import enters_only_when_shut

    def spec(instrument: str, timeframe: str, *states: str) -> dict[str, object]:
        cases = [{"entry": {"all_of": [{"type": "us_session", "state": s}]}} for s in states]
        return {"instrument": instrument, "timeframe": timeframe, "cases": cases}

    assert enters_only_when_shut(spec("APPLE", "1h", "closes"))
    assert enters_only_when_shut(spec("SP500", "1d", "opens"))  # a daily bar closes at 00:00 UTC
    assert not enters_only_when_shut(spec("APPLE", "1h", "is_open"))
    assert not enters_only_when_shut(spec("APPLE", "1h", "closes", "is_open"))  # one case can
    assert not enters_only_when_shut(spec("GOLD", "1d", "closes"))
