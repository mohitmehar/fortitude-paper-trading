"""Listing status, the paper stage, switch-on rules and version updates (M1, M2, M3, M6).

**D5 overrides the spec's timing.** A strategy that has passed the backtest and
the robustness gate is shown as "Paper, day N of 14" and traders can switch it
on (every trade is paper anyway), with the card saying the 14-day forward check
is not finished. It becomes Listed after 14 days with signals matching the
backtest; if no signal fires it extends to 30.

**The beta switch** (``DESK_BETA_SKIP_GATE``, ADR 0011, off by default) is the one
exception: with it, the desk may list a named strategy on its backtest alone,
straight from Candidate or Paper, without the gate or the 14-day paper stage. Such
a version carries ``beta_unchecked``; every card says :data:`BETA_NOTE`, and a
switch-on is allowed without a pass. With the switch off nothing here changes.

Statuses: Candidate, Paper, Listed, Watch, Retired. Every move carries a reason,
an actor and a time. Nothing here touches a database: these are the rules, and
the API and desk process call them before they write.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Final

from fortitude_worker.lab.gate import GateResult, GateStatus
from fortitude_worker.lab.plain import case_lines

PAPER_DAYS: Final = 14
PAPER_EXTENDED_DAYS: Final = 30
RETIRE_NOTICE_GRACE: Final = timedelta(days=7)  # (Assumption)


class Status(StrEnum):
    CANDIDATE = "Candidate"
    PAPER = "Paper"
    LISTED = "Listed"
    WATCH = "Watch"
    RETIRED = "Retired"


#: The only legal moves. "Any -> Retired" is added below.
_MOVES: Final[frozenset[tuple[Status, Status]]] = frozenset(
    {
        (Status.CANDIDATE, Status.PAPER),
        (Status.PAPER, Status.LISTED),
        (Status.LISTED, Status.WATCH),
        (Status.WATCH, Status.LISTED),
    }
    | {(s, Status.RETIRED) for s in Status if s is not Status.RETIRED}
)

#: The only moves the beta switch adds, and only for a version it flags (ADR 0011).
_BETA_MOVES: Final[frozenset[tuple[Status, Status]]] = frozenset(
    {(Status.CANDIDATE, Status.LISTED), (Status.PAPER, Status.LISTED)}
)

#: What every card of a version listed by the beta switch says, word for word.
BETA_NOTE: Final = "Backtested only, not yet quality-checked"

#: What traders can see in the marketplace. D5 adds Paper to the spec's Listed + Watch.
VISIBLE: Final = frozenset({Status.PAPER, Status.LISTED, Status.WATCH})


class IllegalMove(ValueError):
    """The status change is not allowed. The message is one plain sentence."""


@dataclass(frozen=True, slots=True)
class ListingChecks:
    """The five checks of the listing gate. The first four come from the robustness gate."""

    positive_after_costs: bool
    survives_2x_costs: bool
    minimum_trades: bool
    walk_forward: bool
    paper_stage_complete: bool = False

    @property
    def backtest_checks_passed(self) -> bool:
        return (
            self.positive_after_costs
            and self.survives_2x_costs
            and self.minimum_trades
            and self.walk_forward
        )

    @property
    def all_passed(self) -> bool:
        return self.backtest_checks_passed and self.paper_stage_complete


def checks_from_gate(gate: GateResult, *, paper_stage_complete: bool = False) -> ListingChecks:
    ok = {t.name: t.passed for t in gate.tests}
    return ListingChecks(
        positive_after_costs=ok["positive_after_costs"],
        survives_2x_costs=ok["survives_2x_costs"],
        minimum_trades=ok["minimum_trades"],
        walk_forward=ok["walk_forward"],
        paper_stage_complete=paper_stage_complete,
    )


@dataclass(frozen=True, slots=True)
class PaperProgress:
    day: int
    of_days: int
    signals_fired: int
    signals_match: bool
    eligible_for_listing: bool
    needs_owner_decision: bool

    @property
    def label(self) -> str:
        if self.eligible_for_listing:
            return f"Paper, day {self.day}: 14-day check complete"
        return f"Paper, day {min(self.day, self.of_days)} of {self.of_days}"

    @property
    def card_note(self) -> str:
        if self.eligible_for_listing:
            return "The paper check is complete and matched the backtest."
        if self.of_days == PAPER_EXTENDED_DAYS:
            return (
                "The 14-day forward check is not finished: no signal has fired yet, "
                "so it runs up to 30 days."
            )
        return "The 14-day forward check is not finished."


def paper_progress(
    started_at: datetime, now: datetime, *, signals_fired: int, signals_match: bool
) -> PaperProgress:
    """Day N of the desk's paper run, and whether it may be listed.

    Day 1 is the day it started. Listed needs 14 days and signal-for-signal
    equality with the backtest; with no signal in those 14 days the stage runs to
    30, and if it is still silent then the owner decides (never an automatic
    listing on zero evidence).
    """
    elapsed = max(0, (now - started_at).days)
    day = elapsed + 1
    extended = elapsed >= PAPER_DAYS and signals_fired == 0
    return PaperProgress(
        day=day,
        of_days=PAPER_EXTENDED_DAYS if extended else PAPER_DAYS,
        signals_fired=signals_fired,
        signals_match=signals_match,
        eligible_for_listing=elapsed >= PAPER_DAYS and signals_fired >= 1 and signals_match,
        needs_owner_decision=elapsed >= PAPER_EXTENDED_DAYS and signals_fired == 0,
    )


@dataclass(frozen=True, slots=True)
class StatusChange:
    """One row of ``strategy_listing_events`` and one ``listing_status_changed`` event."""

    slug: str
    version: int
    from_status: Status
    to_status: Status
    reason: str
    actor: str
    at: datetime
    #: True only for a listing the beta switch made without the gate (ADR 0011).
    beta_unchecked: bool = False


def move_status(
    *,
    slug: str,
    version: int,
    current: Status,
    target: Status,
    reason: str,
    actor: str,
    at: datetime,
    checks: ListingChecks,
    gate_status: GateStatus,
    paper: PaperProgress | None = None,
    clean_recheck_weeks: int = 0,
    beta_unchecked: bool = False,
) -> StatusChange:
    """Validate a move; return the event to write, or raise ``IllegalMove``.

    ``beta_unchecked`` is the beta switch's listing (ADR 0011): Candidate or Paper
    to Listed with no gate and no paper stage, recorded as such on the change.
    """
    if not reason.strip():
        raise IllegalMove("A status change needs a reason.")
    if not actor.strip():
        raise IllegalMove("A status change needs an actor.")
    if beta_unchecked:
        if (current, target) not in _BETA_MOVES:
            raise IllegalMove("The beta switch only lists a strategy that is not yet listed.")
        return StatusChange(slug, version, current, target, reason.strip(), actor.strip(), at, True)
    if (current, target) not in _MOVES:
        raise IllegalMove(f"A strategy cannot move from {current.value} to {target.value}.")

    if target is Status.PAPER:
        if gate_status != "passed" or not checks.backtest_checks_passed:
            raise IllegalMove("It needs a fresh pass on all four backtest checks before paper.")
    elif target is Status.LISTED and current is Status.PAPER:
        if gate_status != "passed" or not checks.backtest_checks_passed:
            raise IllegalMove("It needs a fresh pass on all four backtest checks to be listed.")
        if paper is None or not paper.eligible_for_listing or not checks.paper_stage_complete:
            raise IllegalMove(
                "The paper stage is not complete: 14 days with signals matching the backtest."
            )
        if not checks.all_passed:
            raise IllegalMove("All five listing checks must be recorded.")
    elif target is Status.LISTED and current is Status.WATCH and clean_recheck_weeks < 2:
        raise IllegalMove("It must pass the weekly re-check for 2 weeks before it is listed again.")
    return StatusChange(slug, version, current, target, reason.strip(), actor.strip(), at)


# ---------------------------------------------------------------------------
# Switch-on
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SwitchDecision:
    allowed: bool
    reason: str  # one plain sentence; empty when allowed
    forward_check_finished: bool = True


def can_switch_on(
    status: Status,
    gate_status: GateStatus,
    *,
    instrument_has_other_owner: bool = False,
    paper: PaperProgress | None = None,
    beta_unchecked: bool = False,
) -> SwitchDecision:
    """Whether a trader may switch this version on, and the sentence if not (D5).

    A version the beta switch listed (``beta_unchecked``) may be switched on
    without a pass; everything else, a stale verdict included, still applies.
    """
    if status not in {Status.PAPER, Status.LISTED}:
        why = {
            Status.CANDIDATE: "This strategy is not on offer yet.",
            Status.WATCH: "New switch-ons are paused while the desk watches this strategy.",
            Status.RETIRED: "This strategy has been retired.",
        }[status]
        return SwitchDecision(False, why)
    if gate_status == "stale":
        return SwitchDecision(False, "The safety check is out of date.")
    if gate_status != "passed" and not (beta_unchecked and status is Status.LISTED):
        return SwitchDecision(False, "This strategy did not pass the safety check.")
    if instrument_has_other_owner:
        return SwitchDecision(False, "That instrument already has a trade open.")
    # A beta listing skipped the paper stage, so its forward check is not finished.
    finished = (status is Status.LISTED and not beta_unchecked) or (
        paper is not None and paper.eligible_for_listing
    )
    return SwitchDecision(True, "", forward_check_finished=finished)


def entries_allowed(
    status: Status,
    gate_status: GateStatus,
    *,
    retire_notice_sent_at: datetime | None = None,
    retire_notice_seen_at: datetime | None = None,
    now: datetime,
) -> bool:
    """May a running strategy open a new position? Open positions always keep their stops.

    A stale gate pauses new entries only. A retired version stops taking entries
    once the trader has seen the notice, or after 7 days, whichever is first.
    """
    if gate_status == "stale":
        return False
    if status is Status.RETIRED:
        if retire_notice_seen_at is not None:
            return False
        if retire_notice_sent_at is None:
            return True
        return now - retire_notice_sent_at < RETIRE_NOTICE_GRACE
    return True


# ---------------------------------------------------------------------------
# Versions: diffs, notices, and an update that waits for his confirmation
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RuleChange:
    kind: str  # "added" | "removed" | "changed"
    where: str
    before: str | None
    after: str | None

    @property
    def text(self) -> str:
        if self.kind == "added":
            return f"Added: {self.where}: {self.after}"
        if self.kind == "removed":
            return f"Removed: {self.where}: {self.before}"
        return f"Changed: {self.where}: {self.before} -> {self.after}"


def diff_specs(old: Mapping[str, Any], new: Mapping[str, Any]) -> list[RuleChange]:
    """A rule-level diff: added, removed, changed (before and after), in plain words."""
    old_cases = {c["id"]: c for c in old["cases"]}
    new_cases = {c["id"]: c for c in new["cases"]}
    changes: list[RuleChange] = []
    for cid, case in new_cases.items():
        if cid not in old_cases:
            changes.append(RuleChange("added", f"case '{case['label']}'", None, "new case"))
            continue
        before = case_lines(old_cases[cid], old.get("timeframe", "1d"))
        after = case_lines(case, new.get("timeframe", "1d"))
        for key in before.keys() | after.keys():
            b, a = before.get(key), after.get(key)
            where = f"{case['label']} / {key.replace('_', ' ')}"
            if b is None:
                changes.append(RuleChange("added", where, None, a))
            elif a is None:
                changes.append(RuleChange("removed", where, b, None))
            elif a != b:
                changes.append(RuleChange("changed", where, b, a))
    for cid, case in old_cases.items():
        if cid not in new_cases:
            changes.append(RuleChange("removed", f"case '{case['label']}'", "case", None))
    return sorted(changes, key=lambda c: (c.where, c.kind))


@dataclass(frozen=True, slots=True)
class Limits:
    budget_paise: int
    per_trade_paise: int
    daily_loss_bps: int


def limits_not_looser(old: Limits, new: Limits) -> bool:
    """ "Signs the same or tighter limits": no field may grow."""
    return (
        new.budget_paise <= old.budget_paise
        and new.per_trade_paise <= old.per_trade_paise
        and new.daily_loss_bps <= old.daily_loss_bps
    )


@dataclass(frozen=True, slots=True)
class PendingUpdate:
    to_version: int
    limits: Limits  # signed at confirmation, in force only once the update applies
    confirmed_at: datetime  # no PendingUpdate exists without his confirmation


@dataclass(frozen=True, slots=True)
class RunVersion:
    """What a strategy run is on. ``running_version`` changes only in ``apply_update``."""

    run_id: str
    slug: str
    running_version: int
    limits: Limits
    pending: PendingUpdate | None = None


def update_notice(run: RunVersion, latest_published: int) -> str | None:
    """The notice shown on the strategy and the home screen, or none."""
    if latest_published <= run.running_version:
        return None
    return f"Version {latest_published} is available. What changed: see the rule changes."


def confirm_update(
    run: RunVersion, to_version: int, new_limits: Limits, *, confirmed_at: datetime
) -> RunVersion:
    """He tapped Update and signed. Records the confirmation; does not change the run."""
    if to_version <= run.running_version:
        raise IllegalMove("That version is not newer than the one running.")
    if not limits_not_looser(run.limits, new_limits):
        raise IllegalMove("An update can keep your limits or tighten them, never loosen them.")
    return replace(run, pending=PendingUpdate(to_version, new_limits, confirmed_at))


def apply_update(run: RunVersion, *, is_flat: bool) -> tuple[RunVersion, str]:
    """Swap versions only when he confirmed AND the strategy has no open position.

    Returns the run and the sentence to show. An open position keeps its stop and
    exits by the old rules.
    """
    if run.pending is None:
        return run, ""
    if not is_flat:
        return run, "Waiting for your position to close"
    return RunVersion(run.run_id, run.slug, run.pending.to_version, run.pending.limits), ""


def effective_version(run: RunVersion) -> int:
    return run.running_version


def visible_to_traders(statuses: Sequence[Status]) -> list[Status]:
    return [s for s in statuses if s in VISIBLE]
