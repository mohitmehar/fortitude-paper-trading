"""The strategy desk: judge every strategy, store its card figures, move its status.

For every Candidate, Paper, Listed and Watch strategy: rebuild its backtest from
history at the spec's own ``timeframe`` (daily, or the instrument's own hourly or
15-minute bars) at base costs and at double, run the robustness gate, store the
verdict **and the card figures** (``backtest_summary``), and apply the one move
the evidence allows. Per D5:

* Candidate that passes the backtest and gate -> **Paper** (day 1 of 14). It is
  visible and can be switched on at once; the card says the forward check is not
  finished.
* Paper that has run 14 days, with at least one signal, matching the backtest,
  and still passes -> **Listed**. With no signal in 14 days the stage extends to
  30 and then waits for the owner: never an automatic listing on no evidence.
* Listed that no longer passes -> **Watch**, the safe direction.

Watch -> Listed needs two clean weeks and a person, and Retired needs a person;
this job does neither.

**Fixture mode.** With no daily history in the database the desk can run on the
seeded series in ``lab.fixture`` (``FORTITUDE_DESK_FIXTURE=1``, never in prod).
Figures from it are marked ``data_source: "fixture"``, and **a fixture run can
never list a strategy**: it can reach Paper, not Listed.

**Backup history** (ADR 0009, the owner's Q27 decision). With ``allow_backup``
(``DESK_ALLOW_BACKUP_HISTORY``, off by default, on in prod) an instrument whose
own daily history is below the floor is judged on its own bars extended
backwards by its backup series' returns. The figures say ``data_source:
"backup"`` and carry the sentence "Backtested on N years of history from a
backup source"; the gate, its thresholds and every status move are exactly the
ones above. A backup run may reach Paper and, after its 14 days, Listed: the
paper stage compares signals on the instrument's own recent bars, which the
join leaves untouched.

**The beta switch** (``DESK_BETA_SKIP_GATE``, ADR 0011, off by default). With it on,
a strategy named in ``lab.launch.BETA_SLUGS`` is listed on its backtest alone, from
Candidate or Paper, when the desk's own backtest of it is positive after costs and
still positive at double costs. The gate still runs and its real verdict is stored;
the listing carries ``beta_unchecked`` and every card says "Backtested only, not yet
quality-checked". A beta listing whose backtest stops being positive goes to Watch.
A fixture run never lists, beta or not. With the switch off nothing above changes,
and a beta listing that does not pass the gate goes to Watch at the next re-check
like any other listed strategy.

Pure orchestration over a store, so the tests run it on in-memory data. No order
path: it reads candles and writes a verdict.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Protocol

import structlog

from fortitude_worker.lab.backtest import run_backtest
from fortitude_worker.lab.fixture import (
    DATA_SOURCE_FIXTURE,
    FIXTURE_WARNING,
    NoFixture,
    fixture_inputs,
)
from fortitude_worker.lab.gate import GateResult, run_gate
from fortitude_worker.lab.lifecycle import (
    BETA_NOTE,
    IllegalMove,
    Status,
    StatusChange,
    checks_from_gate,
    move_status,
    paper_progress,
)
from fortitude_worker.lab.models import (
    BacktestResult,
    CostProfile,
    DailyBar,
    FundingPoint,
    InstrumentSpec,
)
from fortitude_worker.lab.rules import spec_hash, uses_session
from fortitude_worker.lab.splice import SpliceReport, backup_note, history_years
from fortitude_worker.lab.summary import (
    DATA_SOURCE_BACKUP,
    DATA_SOURCE_MARKET,
    backtest_summary,
)
from fortitude_worker.pg.desk import CatalogueRow, NoData

ACTOR = "system:desk_recheck"
_log = structlog.get_logger()


class BackupDeskStore(Protocol):
    """A store that can also extend an instrument's history with its backup series."""

    async def backup_inputs(
        self, lab_key: str
    ) -> tuple[list[DailyBar], list[FundingPoint], InstrumentSpec, SpliceReport]: ...


class DeskStore(Protocol):
    async def watched(self) -> list[CatalogueRow]: ...

    async def inputs(
        self, lab_key: str
    ) -> tuple[list[DailyBar], list[FundingPoint], InstrumentSpec]: ...

    async def record_outcome(
        self,
        row: CatalogueRow,
        result: GateResult,
        *,
        now: datetime,
        summary: dict[str, Any],
        change: StatusChange | None,
        actor: str,
    ) -> bool: ...


@dataclass
class RecheckReport:
    checked: list[str] = field(default_factory=list)
    passed: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    demoted: list[str] = field(default_factory=list)
    to_paper: list[str] = field(default_factory=list)
    listed: list[str] = field(default_factory=list)
    beta_listed: list[str] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)


def _status(row: CatalogueRow) -> Status:
    return Status(row.status.capitalize())


def _decide(
    row: CatalogueRow,
    base: BacktestResult,
    result: GateResult,
    *,
    now: datetime,
    fixture: bool,
) -> StatusChange | None:
    current = _status(row)
    checks = checks_from_gate(result)
    if current is Status.CANDIDATE and result.passed:
        return move_status(
            slug=row.slug,
            version=row.version,
            current=current,
            target=Status.PAPER,
            reason="Passed the backtest and the robustness gate; the paper run starts (D5).",
            actor=ACTOR,
            at=now,
            checks=checks,
            gate_status=result.outcome,
        )
    if current is Status.PAPER and result.passed and row.paper_started_at and not fixture:
        # Signals the evaluator fires on candles since the paper run began. It is the
        # same evaluator the backtest walks (PRD test 8), so they match by construction;
        # an independent paper runner's signals are not compared yet
        # (docs/schema-requests/module-7.md).
        fired = sum(1 for t in base.trades if t.entry_ts >= row.paper_started_at)
        progress = paper_progress(
            row.paper_started_at, now, signals_fired=fired, signals_match=True
        )
        if progress.eligible_for_listing:
            try:
                return move_status(
                    slug=row.slug,
                    version=row.version,
                    current=current,
                    target=Status.LISTED,
                    reason=(
                        f"Paper run complete: {progress.day} days, {fired} signal(s) matching "
                        "the backtest, and the gate still passes."
                    ),
                    actor=ACTOR,
                    at=now,
                    checks=checks_from_gate(result, paper_stage_complete=True),
                    gate_status=result.outcome,
                    paper=progress,
                )
            except IllegalMove:
                return None
    if current is Status.LISTED and not result.passed:
        return move_status(
            slug=row.slug,
            version=row.version,
            current=current,
            target=Status.WATCH,
            reason="Weekly re-check did not pass. " + " ".join(result.reasons),
            actor=ACTOR,
            at=now,
            checks=checks,
            gate_status=result.outcome,
        )
    return None


def _beta_decide(
    row: CatalogueRow,
    base: BacktestResult,
    stress: BacktestResult,
    result: GateResult,
    *,
    now: datetime,
) -> tuple[bool, StatusChange | None]:
    """The beta switch's move for a named strategy: ``(handled, change)`` (ADR 0011).

    ``handled`` False means the ordinary rules decide (a Watch row, say).
    """
    current = _status(row)
    positive = int(base.metrics.net_pnl_paise) > 0 and int(stress.metrics.net_pnl_paise) > 0
    if current in (Status.CANDIDATE, Status.PAPER):
        if not positive:
            return True, None
        return True, move_status(
            slug=row.slug,
            version=row.version,
            current=current,
            target=Status.LISTED,
            reason=(
                "Listed on its backtest alone by the beta switch (ADR 0011): positive after "
                "costs and at double costs. The robustness gate and the paper stage were "
                f"skipped. {BETA_NOTE}."
            ),
            actor=ACTOR,
            at=now,
            checks=checks_from_gate(result),
            gate_status=result.outcome,
            beta_unchecked=True,
        )
    if current is Status.LISTED and row.beta_unchecked:
        if positive:
            return True, None
        return True, move_status(
            slug=row.slug,
            version=row.version,
            current=current,
            target=Status.WATCH,
            reason="Its backtest is no longer positive after costs and at double costs.",
            actor=ACTOR,
            at=now,
            checks=checks_from_gate(result),
            gate_status=result.outcome,
        )
    return False, None


async def run_desk_recheck(
    store: DeskStore,
    *,
    now: datetime,
    fixture: bool = False,
    statuses: frozenset[Status] | None = None,
    allow_backup: bool = False,
    beta_skip_gate: bool = False,
    beta_slugs: frozenset[str] = frozenset(),
) -> RecheckReport:
    """``statuses`` limits the pass (the daily paper-stage run takes Candidate and Paper).

    ``allow_backup`` is ``DESK_ALLOW_BACKUP_HISTORY``: whether a short history may be
    extended by the instrument's backup series (ADR 0009). It never changes the gate.

    ``beta_skip_gate`` is ``DESK_BETA_SKIP_GATE`` and ``beta_slugs`` the strategies it
    may list (ADR 0011); off, they are ignored.
    """
    report = RecheckReport()
    extend = getattr(store, "backup_inputs", None) if allow_backup else None
    for row in await store.watched():
        if statuses is not None and _status(row) not in statuses:
            continue
        name = f"{row.slug}@{row.version}"
        key = str(row.spec["instrument"])
        timeframe = str(row.spec.get("timeframe", "1d"))
        used_fixture = False
        splice: SpliceReport | None = None
        try:
            if timeframe == "1d":
                bars, funding, instrument = await store.inputs(key)
            else:
                at = getattr(store, "inputs_at", None)
                if at is None:
                    raise NoData(f"this store has no {timeframe} candles")
                bars, funding, instrument = await at(key, timeframe)
        except (NoData, KeyError) as error:
            reason = str(error)
            if timeframe != "1d":
                # The backup series and the fixture are daily only: an hourly rule is
                # judged on the instrument's own hourly bars or not at all.
                report.skipped.append((name, f"no {timeframe} history to judge on: {reason}"))
                continue
            if extend is not None:
                try:
                    bars, funding, instrument, splice = await extend(key)
                except (NoData, KeyError) as backup_error:
                    reason = f"{reason}; {backup_error}"
            if splice is None:
                if not fixture:
                    report.skipped.append((name, reason))
                    continue
                try:
                    bars, funding, instrument = fixture_inputs(key)
                except NoFixture:
                    report.skipped.append((name, f"{reason}; and no fixture for {key}"))
                    continue
                used_fixture = True
        holidays = None
        load_holidays = getattr(store, "holidays", None)
        if load_holidays is not None and uses_session(row.spec):
            holidays = await load_holidays()
        costs = CostProfile()
        base = run_backtest(
            row.spec, bars, instrument, funding=funding, costs=costs, holidays=holidays
        )
        stress = run_backtest(
            row.spec, bars, instrument, funding=funding, costs=costs.stressed(), holidays=holidays
        )
        history: dict[str, Any] | None = None
        if used_fixture:
            base = replace(base, warnings=(*base.warnings, FIXTURE_WARNING))
            source = DATA_SOURCE_FIXTURE
        elif splice is not None:
            years = history_years(bars)
            own_from = bars[splice.backup_bars].ts
            base = replace(base, warnings=(*base.warnings, backup_note(years, own_from)))
            source = DATA_SOURCE_BACKUP
            history = {
                "years": years,
                "own_bars": splice.own_bars,
                "own_from": own_from.isoformat(),
                "backup_bars": splice.backup_bars,
                "overlap_days": splice.overlap_days,
                "return_correlation": str(splice.correlation),
            }
        else:
            source = DATA_SOURCE_MARKET
        result = run_gate(base, stress, spec_hash=spec_hash(row.spec), now=now)
        summary = backtest_summary(base, data_source=source, history=history)
        report.checked.append(name)
        (report.passed if result.passed else report.failed).append(name)

        handled = False
        change: StatusChange | None = None
        if beta_skip_gate and row.slug in beta_slugs and not used_fixture:
            handled, change = _beta_decide(row, base, stress, result, now=now)
        if not handled:
            change = _decide(row, base, result, now=now, fixture=used_fixture)
        moved = await store.record_outcome(
            row, result, now=now, summary=summary, change=change, actor=ACTOR
        )
        if moved and change is not None:
            {
                Status.PAPER: report.to_paper,
                Status.LISTED: report.beta_listed if change.beta_unchecked else report.listed,
                Status.WATCH: report.demoted,
            }[change.to_status].append(name)
        _log.info(
            "desk_recheck.checked",
            strategy=name,
            outcome=result.outcome,
            moved=change.to_status.value if moved and change else None,
            data_source=summary["data_source"],
        )
    return report
