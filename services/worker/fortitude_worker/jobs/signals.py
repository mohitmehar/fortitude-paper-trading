"""``strategy_signals``: what each switched-on run decides when its candle closes (ADR 0015).

Every minute. For each run it judges the candles that have closed since the last
pass, with the backtest's own :class:`~fortitude_worker.lab.signals.Decider` on
the backtest's own candle source, and writes ``strategy_signals`` rows. That is
all it does: the engine turns a row into a card, checks it and places it. No
model is involved and nothing here can reach an order (rule 3).

Three rules that a backtest never needed:

* **A fresh signal.** A condition already true when the run was switched on is
  not a signal; it has to turn false and true again.
* **Late is skipped, for entries only.** After downtime the missed candles still
  move the latch, but an entry that is no longer fresh is recorded as skipped.
  An exit is never too late (rule 11).
* **Closed candles only.** A candle counts as closed once the next one exists.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Final, Protocol

import structlog

from fortitude_core.market_hours import MarketHolidays
from fortitude_worker.lab.models import DailyBar
from fortitude_worker.lab.rules import Case, Evaluator, uses_session
from fortitude_worker.lab.signals import Decider, Held
from fortitude_worker.pg.desk import NoData
from fortitude_worker.pg.signals import LiveRun, NewSignal

__all__ = [
    "LATE_AFTER",
    "SignalReport",
    "judge",
    "run_strategy_signals",
]

_log = structlog.get_logger()

#: How long after the close an entry may still be taken. (Assumption) The same
#: figures as a card's life: 10 minutes intraday, 60 for a daily strategy (K4).
LATE_AFTER: Final = {
    "1d": timedelta(minutes=60),
    "1h": timedelta(minutes=10),
    "15m": timedelta(minutes=10),
}

NOTE_LATE: Final = "Skipped: we were late to this signal, and the price has moved on."
NOTE_PAUSED: Final = "Skipped: it was paused when the signal came."
NOTE_EXPIRED: Final = "Skipped: its time was up when the signal came."
NOTE_WITHDRAWN: Final = "Withdrawn: the reason to buy or sell had gone."
PROBLEM_NO_DATA: Final = "There is not enough price history to judge this right now."
PROBLEM_FAILED: Final = "We could not check this one. We will try again in a minute."


class SignalStore(Protocol):
    async def runs(self) -> list[LiveRun]: ...
    async def newest_closed(self, lab_key: str, timeframe: str) -> datetime | None: ...
    async def problem(self, run: LiveRun, *, now: datetime, problem: str) -> None: ...
    async def seen(self, runs: Sequence[LiveRun], *, now: datetime) -> None: ...
    async def save(
        self,
        run: LiveRun,
        *,
        now: datetime,
        last_bar_ts: datetime,
        armed: dict[str, bool],
        signals: Sequence[NewSignal],
        withdraw: str | None,
    ) -> bool: ...


class BarSource(Protocol):
    async def inputs_at(self, lab_key: str, timeframe: str) -> tuple[Any, Any, Any]: ...
    async def backup_inputs(self, lab_key: str) -> tuple[Any, Any, Any, Any]: ...
    async def holidays(self) -> MarketHolidays: ...


@dataclass
class SignalReport:
    runs: int = 0
    judged: int = 0
    entries: int = 0
    exits: int = 0
    skipped: int = 0
    failed: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class Judged:
    last_bar_ts: datetime
    armed: dict[str, bool]
    signals: tuple[NewSignal, ...]
    withdraw: str | None


def _bar_holding(ev: Evaluator, moment: datetime) -> int:
    """The index of the bar ``moment`` falls in, or the first one after it."""
    for i, end in enumerate(ev.ends):
        if moment < end:
            return i
    return len(ev.ends)


def judge(
    run: LiveRun, bars: Sequence[DailyBar], *, now: datetime, holidays: MarketHolidays | None
) -> Judged | None:
    """Every candle closed since the last pass, in order. None when there is none."""
    ev = Evaluator(run.spec, bars, holidays)
    # The last stored bar may still be forming; the one before it cannot be.
    closed = len(bars) - 2
    if closed < 0:
        return None
    decider = Decider(ev, run.armed)
    if run.last_bar_ts is None:
        # First pass: start from the last bar that closed before he switched it on.
        before = [i for i in range(closed + 1) if ev.ends[i] <= run.started_at]
        if not before:
            return None
        first = before[-1] + 1
        decider.arm_from(first - 1)
    else:
        first = next((i for i in range(closed + 1) if bars[i].ts > run.last_bar_ts), closed + 1)
        if first > closed:
            return None
        # A candle can close before he switched on and be stored after the first pass.
        # It is history too: it sets the latch and is never a signal.
        if ev.ends[first] <= run.started_at:
            while first <= closed and ev.ends[first] <= run.started_at:
                first += 1
            decider.arm_from(first - 1)

    cases = {c.id: c for c in ev.cases}
    late_after = LATE_AFTER[ev.timeframe]
    signals: list[NewSignal] = []
    withdraw: str | None = None
    open_case = _open_case(run, ev, cases)
    opened_in = _bar_holding(ev, run.open_since) if run.open_since is not None else 0
    waiting = cases.get(run.waiting_case) if run.waiting_case else None

    for i in range(first, closed + 1):
        held = None
        if open_case is not None and i >= opened_in:
            held = Held(open_case, bars[opened_in].ts, i - opened_in + 1)
        decision = decider.decide(i, held)
        end = ev.ends[i]
        if held is not None:
            if decision.exit is not None:
                signals.append(
                    NewSignal(
                        case_id=held.case.id,
                        case_label=held.case.label,
                        kind="exit",
                        side=held.case.direction,
                        bar_ts=bars[i].ts,
                        decided_at=end,
                        exit_reason=decision.exit,
                    )
                )
                open_case = None  # it closes at this price: later bars look for a new entry
            continue
        if waiting is not None and run.waiting_bar_ts is not None:
            # He has not answered yet. If the strategy would already be out, the
            # reason to enter has gone.
            since = [k for k in range(i) if bars[k].ts >= run.waiting_bar_ts]
            if since and decider.exit_due(i, Held(waiting, ev.ends[since[0]], len(since))):
                withdraw, waiting = NOTE_WITHDRAWN, None
        if decision.entry is not None:
            withdraw = withdraw or (NOTE_WITHDRAWN if waiting is not None else None)
            waiting = None
            signals.append(_entry(run, decision.entry, bars[i].ts, end, now, late_after))
    return Judged(bars[closed].ts, dict(decider.armed), tuple(signals), withdraw)


def _open_case(run: LiveRun, ev: Evaluator, cases: dict[str, Case]) -> Case | None:
    if run.open_since is None:
        return None
    # A trade whose case is unknown still has to be looked after: the first case.
    return cases.get(run.open_case or "") or ev.cases[0]


def _entry(
    run: LiveRun,
    case: Case,
    bar_ts: datetime,
    end: datetime,
    now: datetime,
    late_after: timedelta,
) -> NewSignal:
    code: str | None = None
    note: str | None = None
    if run.status != "running":
        code, note = "RUN_PAUSED", NOTE_PAUSED
    elif run.expires_at is not None and end >= run.expires_at:
        code, note = "RUN_EXPIRED", NOTE_EXPIRED
    elif now - end > late_after:
        code, note = "LATE", NOTE_LATE
    return NewSignal(
        case_id=case.id,
        case_label=case.label,
        kind="entry",
        side=case.direction,
        bar_ts=bar_ts,
        decided_at=end,
        stop_pct=case.stop_pct,
        target_pct=case.target_pct,
        risk_paise=run.risk_per_case.get(case.id),
        status="pending" if code is None else "skipped",
        reason_code=code,
        note=note,
    )


async def _bars(
    data: BarSource, key: str, timeframe: str, *, is_rule: bool, allow_backup: bool
) -> list[DailyBar]:
    """The candles this run's backtest reads: its own, or the desk's extended series.

    A trader's rule is backtested on the instrument's own candles only, so its
    live run is too (``jobs.rule_backtest``).
    """
    try:
        bars, _, _ = await data.inputs_at(key, timeframe)
    except NoData:
        if is_rule or timeframe != "1d" or not allow_backup:
            raise
        bars, _, _, _ = await data.backup_inputs(key)
    return list(bars)


async def run_strategy_signals(
    store: SignalStore,
    data: BarSource,
    *,
    clock: Callable[[], datetime],
    allow_backup: bool,
) -> SignalReport:
    """One pass over every switched-on run. One run failing does not stop the rest."""
    report = SignalReport()
    runs = await store.runs()
    report.runs = len(runs)
    cached: dict[tuple[str, str, bool], list[DailyBar]] = {}
    newest: dict[tuple[str, str], datetime | None] = {}
    holidays: MarketHolidays | None = None
    quiet: list[LiveRun] = []
    for run in runs:
        now = clock()
        try:
            key, timeframe = str(run.spec["instrument"]), str(run.spec.get("timeframe", "1d"))
            if (key, timeframe) not in newest:
                newest[key, timeframe] = await store.newest_closed(key, timeframe)
            latest = newest[key, timeframe]
            if run.last_bar_ts is not None and latest is not None and latest <= run.last_bar_ts:
                quiet.append(run)
                continue
            if (key, timeframe, run.is_rule) not in cached:
                cached[key, timeframe, run.is_rule] = await _bars(
                    data, key, timeframe, is_rule=run.is_rule, allow_backup=allow_backup
                )
            if holidays is None and uses_session(run.spec):
                holidays = await data.holidays()
            verdict = judge(run, cached[key, timeframe, run.is_rule], now=now, holidays=holidays)
            if verdict is None:
                quiet.append(run)
                continue
            saved = await store.save(
                run,
                now=now,
                last_bar_ts=verdict.last_bar_ts,
                armed=verdict.armed,
                signals=verdict.signals,
                withdraw=verdict.withdraw,
            )
            if not saved:
                continue
            report.judged += 1
            for signal in verdict.signals:
                if signal.status == "skipped":
                    report.skipped += 1
                elif signal.kind == "entry":
                    report.entries += 1
                else:
                    report.exits += 1
        except NoData as missing:
            _log.warning("strategy_signals.no_data", run=str(run.id), reason=str(missing))
            report.failed.append(str(run.id))
            await store.problem(run, now=now, problem=PROBLEM_NO_DATA)
        except Exception as error:  # one bad run must not silence the others' exits
            _log.error("strategy_signals.failed", run=str(run.id), error=repr(error))
            report.failed.append(str(run.id))
            await store.problem(run, now=now, problem=PROBLEM_FAILED)
    await store.seen(quiet, now=clock())
    return report
