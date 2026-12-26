"""Versions with a diff (P3). Pure functions; the API writes the rows.

Every confirm makes a version, numbered from 1, with a hash over the rules and
the rupee risk per case. The same hash is no new version ("No change."). The
diff is rule by rule and is worded by the lab's own renderer, so it reads exactly
like the card.

A running strategy is a :class:`fortitude_worker.lab.lifecycle.RunVersion`. This
module never changes one. A newer version reaches a run only through
:func:`confirm_switch`, which needs his confirmation and a passed gate, and then
:func:`fortitude_worker.lab.lifecycle.apply_update` swaps it when flat.
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from fortitude_core.money import Paise, format_paise
from fortitude_rules.draft import Draft, to_spec
from fortitude_rules.readback import can_confirm, compile_readback
from fortitude_worker.lab.gate import GateStatus
from fortitude_worker.lab.lifecycle import (
    IllegalMove,
    Limits,
    RunVersion,
    confirm_update,
    diff_specs,
)
from fortitude_worker.lab.rules import validate_spec

__all__ = [
    "ConfirmError",
    "NoChange",
    "StrategyVersion",
    "changed_fields",
    "confirm_draft",
    "confirm_switch",
    "strategy_hash",
]


class ConfirmError(ValueError):
    """The draft cannot be confirmed yet. One plain sentence."""


@dataclass(frozen=True, slots=True)
class NoChange:
    message: str = "No change."


@dataclass(frozen=True, slots=True)
class StrategyVersion:
    strategy_id: str
    version: int
    spec: Mapping[str, Any]
    #: Rupees risked per case, integer paise. Size is not in rules_spec.v1.
    risk_paise: Mapping[str, int]
    spec_hash: str
    readback: Mapping[str, Any]
    diff: tuple[Mapping[str, str | None], ...]
    assumptions_confirmed: tuple[str, ...]
    created_by: str = "user"


def strategy_hash(spec: Mapping[str, Any], risk_paise: Mapping[str, int]) -> str:
    """sha256 of the canonical rules plus the risk per case. The version number is not in it."""
    body = {k: v for k, v in spec.items() if k != "version"}
    canonical = json.dumps(
        {"spec": body, "risk_paise": dict(sorted(risk_paise.items()))},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def _diff(
    old: StrategyVersion | None, spec: Mapping[str, Any], risk: Mapping[str, int]
) -> tuple[Mapping[str, str | None], ...]:
    if old is None:
        return ()
    rows: list[dict[str, str | None]] = [
        {"kind": c.kind, "where": c.where, "before": c.before, "after": c.after, "text": c.text}
        for c in diff_specs(old.spec, spec)
    ]
    labels = {c["id"]: c["label"] for c in spec["cases"]}
    for cid, paise in risk.items():
        before = old.risk_paise.get(cid)
        if before is not None and before != paise:
            b, a = (format_paise(Paise(x), whole=True) for x in (before, paise))
            where = f"{labels[cid]} / risk"
            rows.append(
                {
                    "kind": "changed",
                    "where": where,
                    "before": b,
                    "after": a,
                    "text": f"Changed: {where}: {b} -> {a}",
                }
            )
    return tuple(rows)


def confirm_draft(
    draft: Draft,
    *,
    strategy_id: str,
    previous: StrategyVersion | None = None,
    acknowledged: bool = False,
    created_by: str = "user",
) -> StrategyVersion | NoChange:
    """Confirm a draft into the next version, or say why not.

    Refuses a draft that still has an amber value, has no case, or dropped a part
    he has not acknowledged. A case always has a stop (the assembler adds an
    amber one), and ``validate_spec`` checks the schema again here as the last gate.
    """
    if not draft.cases:
        raise ConfirmError("There is no rule to confirm yet.")
    if draft.amber_total:
        raise ConfirmError("Confirm or change the amber values first.")
    if not can_confirm(draft, acknowledged=acknowledged):
        raise ConfirmError("Some of what you asked for is not covered. Acknowledge it to continue.")
    number = 1 if previous is None else previous.version + 1
    spec = to_spec(draft, version=number)
    validate_spec(spec)
    risk = {c.id: c.risk_paise for c in draft.cases}
    digest = strategy_hash(spec, risk)
    if previous is not None and previous.spec_hash == digest:
        return NoChange()
    return StrategyVersion(
        strategy_id=strategy_id,
        version=number,
        spec=copy.deepcopy(spec),
        risk_paise=risk,
        spec_hash=digest,
        readback=compile_readback(draft, acknowledged=acknowledged),
        diff=_diff(previous, spec, risk),
        assumptions_confirmed=tuple(sorted(f"{c}.{f}" for c, f in draft.confirmed)),
        created_by=created_by,
    )


def confirm_switch(
    run: RunVersion,
    version: StrategyVersion,
    gate_status: GateStatus,
    new_limits: Limits,
    *,
    confirmed_at: datetime,
) -> RunVersion:
    """He tapped the switch to a newer version. The run records it; it applies when flat.

    The new version needs its own passed gate. If it did not pass, the old one
    keeps running and the sentence says so.
    """
    if gate_status != "passed":
        raise IllegalMove(f"New version did not pass; v{run.running_version} is still running.")
    return confirm_update(run, version.version, new_limits, confirmed_at=confirmed_at)


def changed_fields(diff: Sequence[Mapping[str, str | None]]) -> list[str]:
    return [str(row["where"]) for row in diff]
