"""A draft: what the composer holds between turns, built only by code.

``Draft`` is the validated result of one parse. It holds the numbers as
``Decimal`` percentages and integer paise, plus the set of values that are amber
(the model or a default supplied them; he did not). The rule spec the lab runs
is *derived* from it by :func:`to_spec`, and is checked against the shared
schema every time, so a draft that cannot be expressed in the schema cannot be
turned into a spec.

Nothing in here is model text except ``DraftCase.label``, the one-line name of a
case, which is shown and never fed back into a prompt.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any

from fortitude_core.money import decimal_str
from fortitude_rules.vocabulary import Reason
from fortitude_worker.lab.rules import coarsest_timeframe

__all__ = [
    "Draft",
    "DraftCase",
    "Unsupported",
    "amber_paths",
    "case_timeframe",
    "draft_timeframe",
    "pct_text",
    "to_spec",
]

#: Coarsest to finest. A strategy reads one kind of bar, the finest any case needs.
TIMEFRAME_ORDER = ("1d", "1h", "15m")

#: The amber "fields" a case can carry. Entry and exit conditions add
#: ``entry.<i>.<param>`` and ``signal_exit.<i>.<param>``.
CASE_FIELDS = ("stop", "target", "time_exit", "risk", "direction")


def pct_text(value: Decimal) -> str:
    """A percentage the way the schema stores it: plain digits, no exponent."""
    return decimal_str(value.normalize() if value != 0 else Decimal(0))


@dataclass(frozen=True, slots=True)
class DraftCase:
    id: str
    label: str
    direction: str
    entry: tuple[Mapping[str, Any], ...]
    stop_pct: Decimal
    risk_paise: int
    target_pct: Decimal | None = None
    time_exit_days: int | None = None
    #: A hold in whole hours that is not a whole number of days. Needs intraday bars.
    time_exit_hours: int | None = None
    signal_exit: tuple[Mapping[str, Any], ...] = ()
    #: Field paths he did not state, e.g. ``stop``, ``target``, ``entry.0.level``.
    amber: frozenset[str] = frozenset()
    #: Set when the amber risk was clamped down to the 2% ceiling.
    risk_clamped: bool = False

    def with_amber(self, amber: frozenset[str]) -> DraftCase:
        return replace(self, amber=amber)


@dataclass(frozen=True, slots=True)
class Unsupported:
    """A part that cannot be a rule, with the nearest rule that can."""

    reason: Reason
    #: A fragment of his own words (verified to be a substring), or ``""``.
    quote: str = ""
    #: Fixed wording naming the specific limit hit (for example "RSI goes from 1 to 99.").
    detail: str = ""
    nearest: DraftCase | None = None
    #: Whether this part, left out, changes what the saved rules do. A dropped
    #: "never trade Fridays" must be acknowledged before he confirms.
    needs_ack: bool = True


@dataclass(frozen=True, slots=True)
class Draft:
    name: str = "My rule"
    instrument: str | None = None
    cases: tuple[DraftCase, ...] = ()
    unsupported: tuple[Unsupported, ...] = ()
    #: ``instrument``, ``direction`` or ``size`` when one thing is missing and
    #: cannot be defaulted. Rendered as fixed wording by the readback.
    question: str | None = None
    budget_paise: int = 2_500_000
    #: (case id, field) -> value text he confirmed or typed; survives a re-parse.
    confirmed: Mapping[tuple[str, str], str] = field(default_factory=dict)

    @property
    def amber_total(self) -> int:
        return sum(len(c.amber) for c in self.cases)

    @property
    def ready(self) -> bool:
        """Every amber confirmed and at least one case."""
        return bool(self.cases) and self.amber_total == 0 and self.instrument is not None


def amber_paths(draft: Draft) -> list[str]:
    return [f"{c.id}.{p}" for c in draft.cases for p in sorted(c.amber)]


def _cond_list(conds: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return {"all_of": [copy.deepcopy(dict(c)) for c in conds]}


def case_to_spec(case: DraftCase) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": case.id,
        "label": case.label,
        "direction": case.direction,
        "entry": _cond_list(case.entry),
        "stop": {"pct_from_entry": pct_text(case.stop_pct)},
    }
    if case.target_pct is not None:
        out["target"] = {"pct_from_entry": pct_text(case.target_pct)}
    if case.time_exit_days is not None:
        out["time_exit"] = {"after_days": case.time_exit_days}
    elif case.time_exit_hours is not None:
        out["time_exit"] = {"after_hours": case.time_exit_hours}
    if case.signal_exit:
        out["signal_exit"] = _cond_list(case.signal_exit)
    return out


def case_timeframe(case: DraftCase) -> str:
    """The coarsest bar this one case can be read on. Chosen by code, never by the model."""
    spec = {
        "name": "x",
        "version": 1,
        "instrument": "x",
        "timeframe": "1d",
        "cases": [case_to_spec(case)],
    }
    return coarsest_timeframe(spec)


def draft_timeframe(draft: Draft) -> str:
    """The bar the whole draft runs on: the finest any of its cases needs."""
    if not draft.cases:
        return "1d"
    frames = [case_timeframe(c) for c in draft.cases]
    return max(frames, key=TIMEFRAME_ORDER.index)


def to_spec(draft: Draft, *, version: int = 1) -> dict[str, Any]:
    """The ``rules_spec.v1`` document for the draft, schema-checked by the caller.

    Raises ``ValueError`` for a draft with no instrument or no case: such a draft
    has nothing to run.
    """
    if draft.instrument is None or not draft.cases:
        raise ValueError("a draft with no instrument or no case has no spec")
    return {
        "name": draft.name,
        "version": version,
        "instrument": draft.instrument,
        "timeframe": draft_timeframe(draft),
        "cases": [case_to_spec(c) for c in draft.cases],
    }
