"""Tapping an amber value, and confirming. Code only; the model is not involved.

A typed change ("make it 3%") goes back through the composer. A tap lands here:
the value is range-checked against the same limits the parser uses, written into
the draft, and recorded as confirmed so a later re-read does not turn it amber
again.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal, InvalidOperation

from fortitude_rules.assemble import clean_condition
from fortitude_rules.draft import Draft, DraftCase
from fortitude_rules.vocabulary import RulesLimits

__all__ = ["EditError", "confirm_all", "set_value"]


class EditError(ValueError):
    """The change is outside what a rule can use. The message is one plain sentence."""


def _case(draft: Draft, case_id: str) -> DraftCase:
    for c in draft.cases:
        if c.id == case_id:
            return c
    raise EditError("That rule is not in this draft.")


def set_value(
    draft: Draft,
    case_id: str,
    field: str,
    value: str | None = None,
    *,
    limits: RulesLimits | None = None,
) -> Draft:
    """Confirm an amber field as shown (``value=None``) or change it (``value``).

    ``field`` is ``stop``, ``target``, ``time_exit``, ``risk`` (value in rupees),
    or ``entry.<i>.<param>`` / ``signal_exit.<i>.<param>``.
    """
    limits = limits or RulesLimits()
    case = _case(draft, case_id)
    if field not in case.amber and value is None:
        return draft
    new = case
    try:
        if field == "stop":
            v = Decimal(value) if value is not None else case.stop_pct
            if not limits.stop_min_pct <= v <= limits.stop_max_pct:
                raise EditError("Stops go up to 20% away.")
            new, stored = replace(new, stop_pct=v), str(v)
        elif field == "target":
            v = Decimal(value) if value is not None else (case.target_pct or Decimal(0))
            if not limits.target_min_pct <= v <= limits.target_max_pct:
                raise EditError("Targets go up to 100% away.")
            new, stored = replace(new, target_pct=v), str(v)
        elif field == "time_exit" and case.time_exit_hours is not None:
            h = int(value) if value is not None else case.time_exit_hours
            if not 1 <= h <= 720:
                raise EditError("Holds run from 1 to 720 hours.")
            new, stored = replace(new, time_exit_hours=h), str(h)
        elif field == "time_exit":
            d = int(value) if value is not None else (case.time_exit_days or 0)
            if not 1 <= d <= 30:
                raise EditError("Holds run from 1 to 30 days.")
            new, stored = replace(new, time_exit_days=d), str(d)
        elif field == "risk":
            cap = draft.budget_paise * limits.max_risk_share_bps // 10_000
            p = int(Decimal(value) * 100) if value is not None else case.risk_paise
            if p < limits.min_risk_paise:
                raise EditError("Risk starts at ₹50 a trade.")
            if p > cap:
                raise EditError("Risk can't go above 2% of your budget.")
            new, stored = replace(new, risk_paise=p, risk_clamped=False), str(p)
        else:
            new, stored = _set_condition(case, field, value)
    except EditError:
        raise
    except (InvalidOperation, ValueError) as error:
        raise EditError("That isn't a number I can use.") from error
    new = replace(new, amber=new.amber - {field})
    cases = tuple(new if c.id == case_id else c for c in draft.cases)
    return replace(draft, cases=cases, confirmed={**draft.confirmed, (case_id, field): stored})


def _set_condition(case: DraftCase, field: str, value: str | None) -> tuple[DraftCase, str]:
    parts = field.split(".")
    if len(parts) != 3 or not parts[1].isdigit() or parts[0] not in {"entry", "signal_exit"}:
        raise EditError("That field can't be changed.")
    key = parts[0]
    group = list(case.entry if key == "entry" else case.signal_exit)
    i = int(parts[1])
    if i >= len(group) or parts[2] not in group[i]:
        raise EditError("That field can't be changed.")
    cond = dict(group[i])
    if value is not None:
        old = cond[parts[2]]
        if isinstance(old, list):  # weekdays: "mon,fri"
            cond[parts[2]] = [x.strip() for x in value.split(",") if x.strip()]
        else:
            cond[parts[2]] = int(value) if isinstance(old, int) else value
    checked, problem, _ = clean_condition(cond, case.direction, RulesLimits(), False)
    if problem is not None or checked is None:
        raise EditError(problem.detail if problem and problem.detail else "That value won't work.")
    group[i] = checked
    changed = (
        replace(case, entry=tuple(group))
        if key == "entry"
        else replace(case, signal_exit=tuple(group))
    )
    return changed, str(checked[parts[2]])


def confirm_all(draft: Draft) -> Draft:
    """Confirm every amber as shown (a "looks right" button; also used by tests)."""
    out = draft
    for c in draft.cases:
        for f in sorted(c.amber):
            out = set_value(out, c.id, f)
    return out
