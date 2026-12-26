"""Plain-words rules: the composer's read-back (S20) and a saved rule (S21).

The read-back is ``rule_readback.v1`` rendered by ``fortitude_rules`` from a
validated draft, then checked against its schema (rule 4). **A rule without a
stop can never be made runnable**: if any case has no stop line, or the draft
carries ``NO_STOP_POSSIBLE``, the answer is a refusal with no cases in it, so the
screen has nothing it could confirm by mistake.

The results screen reads what the backtest stored (``backtests.metrics`` and
``backtests.robustness``); it recomputes nothing and runs nothing.

**Saving a rule re-reads his words.** Spec 08 sketches a stateful draft with an
``/amber`` route over a ``rule_drafts`` row, and that is not what this builds,
for the reason migration 0027 gives in its own comment: a draft is rebuilt by
re-reading ``user_words``, because the table deliberately stores no case label
and no other model reply (rule 3). Rebuilding a ``Draft`` from the stored
``rules_spec.v1`` would need a spec-to-draft inverse that does not exist, and
writing one is how a second parser gets in.

So :func:`save_rule` carries his words plus the amber values he confirmed on the
card. The server re-reads the words through ``RulesPort`` - the same call the
composer makes each turn - applies his confirmations **by code** with
``fortitude_rules.editing.set_value``, and lets ``versions.confirm_draft`` make
the version. His confirmations are his decisions travelling in the request, not
model text travelling back into a prompt.

It fails closed. If the re-read parses differently from what he saw, the fields
he is confirming do not match the new draft's amber set, ``amber_total`` stays
above zero, and ``confirm_draft`` refuses. He never saves a rule he did not see.

Every figure here is computed by code: the sizing comes from the draft the
assembler built, the gate from what the backtest stored, and the limits from
``k1``. The model's only string anywhere in this file's output is a case label.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from functools import cache
from pathlib import Path
from typing import Any, Final
from uuid import UUID, uuid4

import jsonschema

import fortitude_rules
from fortitude_api import copy, k1, runs, strategies
from fortitude_api.context import Ctx, ServiceError
from fortitude_api.onboarding import require_gate_complete
from fortitude_api.store import UserTx
from fortitude_api.store_trader import RuleRow, RuleVersionRow
from fortitude_core.audit import Actor, Subject
from fortitude_rules.backtest import can_run
from fortitude_rules.draft import Draft
from fortitude_rules.editing import EditError, set_value
from fortitude_rules.readback import FRAME_WORDS as _FRAME_WORDS
from fortitude_rules.readback import compile_readback, saved_readback
from fortitude_rules.versions import (
    ConfirmError,
    NoChange,
    StrategyVersion,
    confirm_draft,
    strategy_hash,
)
from fortitude_rules.vocabulary import INSTRUMENT_NAMES, SUPPORTED_SUMMARY
from fortitude_worker.pg.desk import LAB_TO_SYMBOL

__all__ = [
    "AmberChoice",
    "add_rule_version",
    "get_rule",
    "list_rules",
    "pause_rule",
    "readback",
    "request_backtest",
    "resume_rule",
    "save_rule",
    "switch_on",
    "switch_on_defaults",
]

_SCHEMA: Final = Path(fortitude_rules.__file__).parent / "schemas" / "rule_readback.v1.json"
_NO_STOP: Final = "NO_STOP_POSSIBLE"
#: Spec 08: a rule he wrote himself, as opposed to a marketplace strategy.
ORIGIN: Final = "plain_words"


@dataclass(frozen=True, slots=True)
class AmberChoice:
    """One amber value he settled on the card: confirmed as shown, or changed.

    ``value`` is ``None`` for "that figure is right". Both are his decisions, so
    both are applied by code and recorded in ``rule_drafts.confirmed_values``.
    """

    case_id: str
    field: str
    value: str | None = None


@cache
def _schema() -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(_SCHEMA.read_text(encoding="utf-8"))
    return loaded


def _has_stop(case: Mapping[str, Any]) -> bool:
    return any(line.get("kind") == "stop" for line in case.get("lines", []))


def _no_stop(doc: Mapping[str, Any]) -> bool:
    """A draft with no stop anywhere it needs one. Nothing may be built from it."""
    return any(u["reason"] == _NO_STOP for u in doc["unsupported"]) or any(
        not _has_stop(c) for c in doc["cases"]
    )


async def readback(
    ctx: Ctx, tx: UserTx, *, text: str, instrument: str | None, acknowledged: bool
) -> dict[str, Any]:
    await require_gate_complete(ctx, tx)
    draft = await _read(ctx, tx, text=text, instrument=instrument)
    doc = compile_readback(draft, acknowledged=acknowledged)
    jsonschema.validate(doc, _schema())  # a read-back that fails its schema is not shown
    if _no_stop(doc):
        doc = {
            **doc,
            "cases": [],
            "amber_count": 0,
            "can_confirm": False,
            "notes": [],
            "footer": [],
            "refusal": {"reason": _NO_STOP, "message": copy.RULES_NO_STOP},
        }
    return {**doc, "supported_summary": SUPPORTED_SUMMARY}


# --- the composer's words in, a validated draft out ---------------------------


async def _read(ctx: Ctx, tx: UserTx, *, text: str, instrument: str | None) -> Draft:
    words = text.strip()
    if not words:
        raise ServiceError(422, copy.RULES_EMPTY, code="empty")
    if instrument is not None and instrument.upper() not in INSTRUMENT_NAMES:
        raise ServiceError(422, copy.CHECK_DETAILS, code="bad_instrument")
    return await ctx.rules.read(tx.user_id, words, instrument.upper() if instrument else None)


def _fields(draft: Draft, choice: AmberChoice) -> list[str]:
    """Which amber fields one tap settles.

    A card line's ``value_ref`` is ``<case_id>.<field>``, so the screen sends
    the two halves and nothing else. For a stop, a target, a hold or the risk
    that field is exactly what ``editing.set_value`` takes. A condition's line
    covers the whole condition - its ``value_ref`` is ``<case_id>.entry.0`` -
    and the amber may sit on any parameter inside it, so confirming one as shown
    settles every amber parameter under that prefix. Changing a parameter still
    names it in full (``entry.0.period``), because a figure he typed belongs to
    one field and guessing which would be inventing a value.
    """
    if choice.value is not None:
        return [choice.field]
    case = next((c for c in draft.cases if c.id == choice.case_id), None)
    if case is None or choice.field in case.amber:
        return [choice.field]
    prefix = f"{choice.field}."
    under = sorted(a for a in case.amber if a.startswith(prefix))
    return under or [choice.field]


async def _confirmable(
    ctx: Ctx,
    tx: UserTx,
    *,
    text: str,
    instrument: str | None,
    choices: Sequence[AmberChoice],
    acknowledged: bool,
    name: str | None,
) -> Draft:
    """Re-read his words, apply the amber values he settled, refuse a rule with no stop."""
    draft = await _read(ctx, tx, text=text, instrument=instrument)
    doc = compile_readback(draft, acknowledged=acknowledged)
    jsonschema.validate(doc, _schema())
    if _no_stop(doc):
        raise ServiceError(422, copy.RULES_NO_STOP, code="no_stop")
    for choice in choices:
        for field in _fields(draft, choice):
            try:
                draft = set_value(draft, choice.case_id, field, choice.value)
            except EditError as error:
                raise ServiceError(422, str(error), code="bad_value") from error
    return draft if name is None else replace(draft, name=name)


def _version(
    draft: Draft, *, strategy_id: UUID, previous: StrategyVersion | None, acknowledged: bool
) -> StrategyVersion | NoChange:
    try:
        return confirm_draft(
            draft,
            strategy_id=str(strategy_id),
            previous=previous,
            acknowledged=acknowledged,
        )
    except ConfirmError as error:
        raise ServiceError(422, str(error), code="not_confirmable") from error


def _changes(diff: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "kind": row.get("kind"),
            "where": row.get("where"),
            "before": row.get("before"),
            "after": row.get("after"),
            "text": row.get("text"),
        }
        for row in diff
    ]


def _case_count(spec: Mapping[str, Any]) -> int | None:
    cases = spec.get("cases")
    return len(cases) if isinstance(cases, list) and cases else None


def _saved_readback(version: RuleVersionRow) -> dict[str, Any] | None:
    """The saved version's cards, rendered by code from its spec (S21 "How I read it").

    None for a spec that cannot be read back - say a row written before cases
    carried their risk. The screen then leaves the section out rather than guess.
    """
    try:
        risk = {str(k): int(v) for k, v in version.risk_per_case.items()}
        out = saved_readback(version.spec, risk)
    except (KeyError, TypeError, ValueError, ArithmeticError):
        return None
    out["instrument"] = _plain(version.spec)
    return out


def _plain(spec: Mapping[str, Any]) -> str:
    """The instrument as a label, not mid-sentence.

    ``fortitude_rules.INSTRUMENT_NAMES`` is the mid-sentence form ("gold", "the
    Nasdaq 100") because the read-back writes it into sentences. A card field,
    and a sentence that starts with it ("Gold already has a trade open."), need
    the marketplace's own names, so there is one spelling across S17-S21.
    """
    key = str(spec.get("instrument"))
    return strategies.PLAIN_NAMES.get(key, INSTRUMENT_NAMES.get(key, "this instrument"))


# --- S21 ---------------------------------------------------------------------


def _int(value: Any) -> int:
    return int(value) if isinstance(value, int | str) and not isinstance(value, bool) else 0


def _case(block: Mapping[str, Any], skipped: int) -> dict[str, Any]:
    trades = _int(block.get("trades"))
    wins = _int(block.get("wins"))
    notes = [str(n) for n in block.get("notes", [])]
    return {
        "case_id": str(block.get("case_id", "")),
        "label": str(block.get("label", "")),
        "worst_month_paise": _int(block.get("worst_month_paise")),
        "deepest_fall_paise": _int(block.get("deepest_fall_paise")),
        "return_paise": _int(block.get("net_pnl_paise")),
        "trades": trades,
        "win_rate": f"{wins} of {trades} trades made money" if trades else "No trades",
        "average_hold": f"{block.get('avg_hold_days', '0')} days",
        "too_few_trades": trades > 0 and any("Too few" in n for n in notes),
        "skipped_signals": skipped,
    }


def _gate_status(robustness: Mapping[str, Any], now: datetime) -> str:
    outcome = robustness.get("outcome")
    if outcome not in ("passed", "did_not_pass"):
        return "not_run"
    try:
        computed = datetime.fromisoformat(str(robustness["computed_at"]))
        days = int((robustness.get("thresholds") or {}).get("stale_after_days", 35))
    except (KeyError, ValueError):
        return "stale"
    return "stale" if now - computed > timedelta(days=days) else str(outcome)


def _verdict(robustness: Mapping[str, Any] | None, status: str) -> tuple[bool, str | None]:
    """May this version run on paper, and if not, the first reason in one sentence.

    One function, read by S21, by the list and by the switch-on, so the three
    screens cannot disagree about whether a rule is allowed to run (P3, L2).
    """
    if robustness is None:
        return False, copy.RULES_NOT_BACKTESTED
    if status == "did_not_pass":
        reasons = robustness.get("reasons") or []
        why = str(reasons[0]).strip() if reasons else "The safety check did not pass."
        # The lab writes its reasons as "Did not pass: <why>"; say it once.
        if why.lower().startswith("did not pass:"):
            why = why[len("did not pass:") :].strip()
        if why and why[-1] not in ".!?":
            why += "."
        return False, f"Did not pass. {why}"
    decision = can_run(status, None)  # type: ignore[arg-type]
    return decision.allowed, None if decision.allowed else decision.reason


async def get_rule(ctx: Ctx, tx: UserTx, rule_id: UUID) -> dict[str, Any]:
    await require_gate_complete(ctx, tx)
    rule = await tx.rule_get(rule_id)
    versions = await tx.rule_versions(rule_id) if rule else []
    if rule is None or not versions:
        raise ServiceError(404, copy.NOT_FOUND, code="not_found")
    now = ctx.now()
    latest = versions[0]
    listed: list[dict[str, Any]] = []
    latest_bt = None
    latest_status = "not_run"
    latest_rob: Mapping[str, Any] = {}
    for v in versions:
        bt = await tx.rule_backtest(v.id)
        status = _gate_status(bt.robustness, now) if bt else "not_run"
        if v is latest:
            latest_bt, latest_status = bt, status
            latest_rob = bt.robustness if bt else {}
        listed.append(
            {
                "version": v.version,
                "created_at": v.created_at.isoformat(),
                "created_by": v.created_by,
                "changes": [
                    {
                        "kind": c.get("kind"),
                        "where": c.get("where"),
                        "before": c.get("before"),
                        "after": c.get("after"),
                        "text": c.get("text"),
                    }
                    for c in (v.diff or [])
                ],
                "gate_status": status,
                "running": v.running,
            }
        )
    body: dict[str, Any] = {
        "rule_id": str(rule.id),
        "name": rule.name,
        "instrument": _plain(latest.spec),
        "version": latest.version,
        "gate_status": latest_status,
        "versions": listed,
        "readback": _saved_readback(latest),
        # S21 offers Pause or Resume, and `running` on a version is true for
        # both: a paused run still owns its market. None when nothing is on.
        "run_status": run.status if (run := await tx.rule_run(rule_id)) else None,
    }
    if latest_bt is None:
        body.update(
            {
                "whole": None,
                "cases": [],
                "robustness_lines": [],
                "can_run_on_paper": False,
                "run_block_reason": copy.RULES_NOT_BACKTESTED,
            }
        )
        return body

    metrics = latest_bt.metrics
    whole = _case(metrics.get("total", {}), latest_bt.skipped_signals or 0)
    cases = [_case(c, 0) for c in metrics.get("cases", [])]
    allowed, block = _verdict(latest_rob, latest_status)
    lines = latest_rob.get("robustness_lines") if latest_status == "passed" else None
    body.update(
        {
            "whole": whole,
            "cases": cases,
            "robustness_lines": [str(x) for x in (lines or [])],
            "period": f"{latest_bt.data_from.date()} to {latest_bt.data_to.date()}",
            "source_tag": str(metrics.get("source_tag", "price history")),
            "can_run_on_paper": allowed,
        }
    )
    if not allowed:
        body["run_block_reason"] = block
    if whole["trades"] == 0 or any(c["trades"] == 0 for c in cases):
        body["never_triggered"] = copy.RULES_NEVER_TRIGGERED
    return body


# --- the list above the composer (S20) ----------------------------------------


async def list_rules(ctx: Ctx, tx: UserTx) -> dict[str, Any]:
    """His own rules, newest first, each with its newest version and that gate.

    Nothing is recomputed: the status comes from what the backtest stored, read
    through the same :func:`_verdict` S21 and the switch-on use.
    """
    await require_gate_complete(ctx, tx)
    now = ctx.now()
    out: list[dict[str, Any]] = []
    for row in await tx.rule_list():
        status = _gate_status(row.robustness, now) if row.robustness else "not_run"
        allowed, block = _verdict(row.robustness or None, status)
        rule: dict[str, Any] = {
            "rule_id": str(row.id),
            "name": row.name,
            "instrument": _plain(row.spec),
            "version": row.version,
            "created_at": row.created_at.isoformat(),
            "gate_status": status,
            "running": row.running,
            "can_run_on_paper": allowed and not row.running,
            # What the list row says under the name ("2 cases · checks hourly"),
            # read off the stored spec. None, not 0, when the spec has no cases.
            "cases": _case_count(row.spec),
            "timeframe": _FRAME_WORDS.get(str(row.spec.get("timeframe"))),
            # "running" covers a paused run too; the row says which.
            "run_status": run.status
            if row.running and (run := await tx.rule_run(row.id))
            else None,
        }
        if block is not None:
            rule["run_block_reason"] = block
        out.append(rule)
    return {"rules": out, "supported_summary": SUPPORTED_SUMMARY}


# --- saving what he confirmed (P2, P3) ----------------------------------------


async def _load(ctx: Ctx, tx: UserTx, rule_id: UUID) -> tuple[RuleRow, list[RuleVersionRow]]:
    await require_gate_complete(ctx, tx)
    rule = await tx.rule_get(rule_id)
    versions = await tx.rule_versions(rule_id) if rule else []
    if rule is None or not versions:
        raise ServiceError(404, copy.NOT_FOUND, code="not_found")
    return rule, versions


def _pick(versions: Sequence[RuleVersionRow], version: int | None) -> RuleVersionRow:
    """The version he named, or the newest. Every version has its own gate (P3)."""
    chosen = (
        versions[0]
        if version is None
        else next((v for v in versions if v.version == version), None)
    )
    if chosen is None:
        raise ServiceError(404, copy.NOT_FOUND, code="not_found")
    return chosen


def _amber_counts(choices: Sequence[AmberChoice]) -> dict[str, int]:
    return {
        "amber_total": len(choices),
        "amber_changed": sum(1 for c in choices if c.value is not None),
    }


async def _write_version(
    ctx: Ctx,
    tx: UserTx,
    made: StrategyVersion,
    *,
    strategy_id: UUID,
    name: str,
    words: str,
    session_id: str | None,
    choices: Sequence[AmberChoice],
) -> dict[str, Any]:
    """One version, its audit row and its event, on one transaction (rule 6)."""
    now = ctx.now()
    saved = await tx.rule_save_version(
        strategy_id=strategy_id,
        name=name,
        origin=ORIGIN,
        version=made.version,
        spec=made.spec,
        risk_per_case=made.risk_paise,
        readback=made.readback,
        diff=list(made.diff) or None,
        spec_hash=made.spec_hash,
        created_by=made.created_by,
        session_id=session_id or str(strategy_id),
        user_words=[words.strip()],
        now=now,
    )
    counts = _amber_counts(choices)
    # The spec hash is deliberately not in here: a 64-character hex string trips
    # the audit payload's secret scan, and `strategy_versions.spec_hash` already
    # holds it against the version this row names as its subject.
    detail = {
        "rule_id": str(strategy_id),
        "version": made.version,
        "instrument": str(made.spec.get("instrument")),
        "cases": [str(c["id"]) for c in made.spec["cases"]],
        "risk_per_case": dict(made.risk_paise),
        "changed_fields": [str(row["where"]) for row in made.diff],
        "at": now.isoformat(),
        **counts,
    }
    await tx.audit(
        actor=Actor("user", str(tx.user_id)),
        action="rule.version_created",
        subject=Subject("strategy_version", str(saved.version_id)),
        inputs={"rule_id": str(strategy_id), "version": made.version},
        payload=detail,
        user_id=tx.user_id,
    )
    await tx.emit(
        "rule_confirmed",
        mode="rules",
        screen_id="S20",
        props={"rule_id": str(strategy_id), "version": made.version, **counts},
    )
    return {
        "rule_id": str(strategy_id),
        "version": made.version,
        "version_id": str(saved.version_id),
        "name": name,
        "instrument": _plain(made.spec),
        "changes": _changes(made.diff),
        "readback": made.readback,
    }


async def save_rule(
    ctx: Ctx,
    tx: UserTx,
    *,
    text: str,
    instrument: str | None,
    choices: Sequence[AmberChoice],
    acknowledged: bool,
    name: str | None,
    session_id: str | None,
) -> dict[str, Any]:
    """Confirm a read-back into version 1 of a new rule of his own (P3)."""
    await require_gate_complete(ctx, tx)
    draft = await _confirmable(
        ctx,
        tx,
        text=text,
        instrument=instrument,
        choices=choices,
        acknowledged=acknowledged,
        name=name,
    )
    if await tx.rule_name_taken(draft.name):
        raise ServiceError(409, copy.RULES_NAME_TAKEN, code="name_taken")
    strategy_id = uuid4()
    made = _version(draft, strategy_id=strategy_id, previous=None, acknowledged=acknowledged)
    if isinstance(made, NoChange):  # pragma: no cover - there is nothing to be the same as
        raise ServiceError(422, made.message, code="no_change")
    body = await _write_version(
        ctx,
        tx,
        made,
        strategy_id=strategy_id,
        name=draft.name,
        words=text,
        session_id=session_id,
        choices=choices,
    )
    return {**body, "message": copy.RULES_SAVED}


async def add_rule_version(
    ctx: Ctx,
    tx: UserTx,
    rule_id: UUID,
    *,
    text: str,
    instrument: str | None,
    choices: Sequence[AmberChoice],
    acknowledged: bool,
    session_id: str | None,
) -> dict[str, Any]:
    """An edit: version n+1 with its diff, or "No change." (P3).

    The name is held to the rule's own, so the hash compares rules with rules;
    renaming a rule is not an edit to what it does. A version he is running is
    untouched - the run keeps its ``strategy_version_id`` until he switches to
    the new one (principle 17).
    """
    rule, versions = await _load(ctx, tx, rule_id)
    draft = await _confirmable(
        ctx,
        tx,
        text=text,
        instrument=instrument,
        choices=choices,
        acknowledged=acknowledged,
        name=rule.name,
    )
    latest = versions[0]
    risk = {str(k): int(v) for k, v in latest.risk_per_case.items()}
    previous = StrategyVersion(
        strategy_id=str(rule_id),
        version=latest.version,
        spec=latest.spec,
        risk_paise=risk,
        # The hash is a pure function of the rules and the risk, so it is
        # recomputed from the stored row rather than read back from `bytea`.
        spec_hash=strategy_hash(latest.spec, risk),
        readback={},
        diff=(),
        assumptions_confirmed=(),
    )
    made = _version(draft, strategy_id=rule_id, previous=previous, acknowledged=acknowledged)
    if isinstance(made, NoChange):
        return {
            "rule_id": str(rule_id),
            "version": latest.version,
            "no_change": True,
            "changes": [],
            "message": made.message,
        }
    body = await _write_version(
        ctx,
        tx,
        made,
        strategy_id=rule_id,
        name=rule.name,
        words=text,
        session_id=session_id,
        choices=choices,
    )
    return {**body, "message": copy.RULES_NEW_VERSION}


# --- asking for a backtest (P3, L1) -------------------------------------------


async def request_backtest(
    ctx: Ctx, tx: UserTx, rule_id: UUID, *, version: int | None
) -> dict[str, Any]:
    """Queue the worker's ``rule_backtest`` for one version. Nothing is computed here.

    (Assumption) one ask per version per day: the api holds INSERT on ``jobs``
    and nothing else, so a dedupe key is the only guard against a double tap,
    and a key that never expires would make a version's backtest a one-off.
    """
    _, versions = await _load(ctx, tx, rule_id)
    chosen = _pick(versions, version)
    now = ctx.now()
    key = f"rule_backtest:{chosen.id}:{now.date().isoformat()}"
    queued = await tx.enqueue_rule_backtest(version_id=chosen.id, dedupe_key=key)
    if queued:
        await tx.audit(
            actor=Actor("user", str(tx.user_id)),
            action="rule.backtest_requested",
            subject=Subject("strategy_version", str(chosen.id)),
            inputs={"rule_id": str(rule_id), "version": chosen.version},
            payload={
                "rule_id": str(rule_id),
                "version": chosen.version,
                "at": now.isoformat(),
            },
            user_id=tx.user_id,
        )
        await tx.emit(
            "rule_backtest_requested",
            mode="rules",
            screen_id="S21",
            props={"rule_id": str(rule_id), "version": chosen.version},
        )
    return {
        "rule_id": str(rule_id),
        "version": chosen.version,
        "queued": queued,
        "message": copy.RULES_BACKTEST_QUEUED if queued else copy.RULES_BACKTEST_ALREADY,
    }


# --- run on paper (P3, S19) ---------------------------------------------------


async def switch_on_defaults(ctx: Ctx, tx: UserTx, rule_id: UUID) -> dict[str, Any]:
    """The same step a marketplace strategy opens (S19), for a rule he wrote."""
    rule, versions = await _load(ctx, tx, rule_id)
    latest = versions[0]
    max_budget = await strategies.max_budget_paise(ctx, tx)
    f = k1.figures(min(k1.DEFAULT_BUDGET_PAISE, max_budget), None, None)
    return {
        "rule_id": str(rule.id),
        "name": rule.name,
        "instrument": _plain(latest.spec),
        "version": latest.version,
        "budget_paise": f.budget_paise,
        "max_budget_paise": max_budget,
        "per_trade_paise": f.per_trade_paise,
        "per_trade_cap_paise": f.per_trade_cap_paise,
        "daily_loss_paise": f.daily_loss_paise,
        "daily_loss_cap_paise": f.daily_loss_cap_paise,
        "total_loss_paise": f.total_loss_paise,
        "worst_day_paise": f.worst_day_paise,
        "expiry_days": k1.STRATEGY_EXPIRY_DAYS,
        **strategies.approval_fields(),
    }


async def _blocked(
    ctx: Ctx,
    tx: UserTx,
    chosen: RuleVersionRow,
    f: k1.Figures,
    max_budget: int,
) -> tuple[str | None, Any]:
    """The first reason this rule cannot start, in one sentence, and its instrument."""
    now = ctx.now()
    backtest = await tx.rule_backtest(chosen.id)
    robustness = backtest.robustness if backtest else None
    status = _gate_status(robustness, now) if robustness else "not_run"
    allowed, reason = _verdict(robustness, status)
    symbol = LAB_TO_SYMBOL.get(str(chosen.spec.get("instrument")))
    inst = await tx.instrument_by_symbol(symbol) if symbol else None
    if not allowed:
        return reason, inst
    if blocked := strategies.cannot_run(ctx, chosen.spec):
        return blocked, inst
    if await tx.global_kill_engaged() or await tx.user_kill_engaged():
        return copy.SWITCH_ON_PAUSED, inst
    name = _plain(chosen.spec)
    if inst is None:
        return copy.STRATEGY_NOT_ON_OFFER, None
    if await tx.run_on_instrument(inst.id):
        return copy.SWITCH_ON_RUNNING.format(name=name), inst
    if await tx.instrument_owner(inst.id) is not None:
        return copy.SWITCH_ON_OWNED.format(name=name), inst
    if f.budget_paise > max_budget:
        return copy.SWITCH_ON_BUDGET_HIGH, inst
    reasons = {
        "budget_low": copy.SWITCH_ON_BUDGET_LOW,
        "per_trade_high": copy.SWITCH_ON_PER_TRADE_HIGH,
        "daily_high": copy.SWITCH_ON_DAILY_HIGH,
    }
    if f.problem:
        return reasons[f.problem], inst
    return None, inst


async def switch_on(
    ctx: Ctx,
    tx: UserTx,
    rule_id: UUID,
    *,
    budget_rupees: int,
    per_trade_rupees: int | None,
    daily_loss_rupees: int | None,
    approval: str,
    version: int | None,
    confirm: bool,
) -> dict[str, Any]:
    """Recompute the figures; with ``confirm`` also sign the mandate and start the run.

    He picks "ask me each time" or "place trades for me", as for a marketplace
    strategy (D14), and the mandate he signs carries the choice.
    """
    rule, versions = await _load(ctx, tx, rule_id)
    chosen = _pick(versions, version)
    max_budget = await strategies.max_budget_paise(ctx, tx)
    f = k1.figures(
        budget_rupees * 100,
        None if per_trade_rupees is None else per_trade_rupees * 100,
        None if daily_loss_rupees is None else daily_loss_rupees * 100,
    )
    reason, inst = await _blocked(ctx, tx, chosen, f, max_budget)
    preview: dict[str, Any] = {
        "rule_id": str(rule.id),
        "name": rule.name,
        "instrument": _plain(chosen.spec),
        "version": chosen.version,
        "budget_paise": f.budget_paise,
        "per_trade_paise": f.per_trade_paise,
        "per_trade_cap_paise": f.per_trade_cap_paise,
        "daily_loss_paise": f.daily_loss_paise,
        "daily_loss_cap_paise": f.daily_loss_cap_paise,
        "total_loss_paise": f.total_loss_paise,
        "worst_day_paise": f.worst_day_paise,
        "approval": approval,
        "expiry_days": k1.STRATEGY_EXPIRY_DAYS,
        "allowed": reason is None,
        **strategies.approval_fields(),
    }
    if reason:
        preview["block_reason"] = reason
        if confirm:
            raise ServiceError(409, reason, code="switch_on_refused", extra={"preview": preview})
        return preview
    if not confirm or inst is None:
        return preview

    now = ctx.now()
    expires = now + timedelta(days=k1.STRATEGY_EXPIRY_DAYS)
    lim = f.limits
    body = {
        "kind": "rules_run",
        "rule_id": str(rule.id),
        "version": chosen.version,
        "budget_paise": lim.budget_paise,
        "loss_per_trade_bps": lim.per_trade_loss_bps,
        "daily_loss_bps": lim.daily_loss_bps,
        "total_loss_bps": lim.total_loss_bps,
        "max_leverage": str(lim.max_leverage),
        "approval": approval,
    }
    run = await tx.create_rule_run(
        strategy_version_id=chosen.id,
        instrument_id=inst.id,
        limits=lim,
        approval_mode=approval,
        mandate_body=body,
        now=now,
        expires_at=expires,
    )
    actor = Actor("user", str(tx.user_id))
    detail = {**body, "run_id": str(run.run_id), "at": now.isoformat()}
    await tx.audit(
        actor=actor,
        action="limits.signed",
        subject=Subject("risk_limits", str(run.risk_limits_id)),
        inputs=body,
        payload=detail,
        user_id=tx.user_id,
    )
    await tx.audit(
        actor=actor,
        action="mandate.signed",
        subject=Subject("mandate", str(run.mandate_id)),
        inputs=body,
        payload=detail,
        user_id=tx.user_id,
    )
    await tx.audit(
        actor=actor,
        action="rule.switched_on",
        subject=Subject("strategy_run", str(run.run_id)),
        inputs={"rule_id": str(rule.id), "version": chosen.version},
        payload=detail,
        user_id=tx.user_id,
    )
    await tx.emit(
        "rule_run_started",
        mode="rules",
        screen_id="S19",
        props={
            "rule_id": str(rule.id),
            "version": chosen.version,
            "approval_mode": approval,
            "budget_paise": lim.budget_paise,
        },
    )
    return {**preview, "run_id": str(run.run_id), "message": strategies.done_message(approval)}


# --- turning one off and on again (P3) ----------------------------------------


async def pause_rule(ctx: Ctx, tx: UserTx, rule_id: UUID) -> dict[str, Any]:
    """Stop new entries. Every stop and open position it already has is untouched."""
    return {"rule_id": str(rule_id), **await runs.pause(ctx, tx, await _run_id(ctx, tx, rule_id))}


async def resume_rule(ctx: Ctx, tx: UserTx, rule_id: UUID) -> dict[str, Any]:
    """Let it take new entries again, the way he chose when he switched it on."""
    return {"rule_id": str(rule_id), **await runs.resume(ctx, tx, await _run_id(ctx, tx, rule_id))}


async def _run_id(ctx: Ctx, tx: UserTx, rule_id: UUID) -> UUID:
    await _load(ctx, tx, rule_id)
    run = await tx.rule_run(rule_id)
    if run is None:
        raise ServiceError(409, copy.RUN_NOT_RUNNING, code="not_running")
    return run.id
