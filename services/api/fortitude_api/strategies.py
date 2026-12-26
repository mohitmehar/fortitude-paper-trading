"""The strategy marketplace (M1, M2, M3), S17-S19.

The lab's own pure functions do the judging: ``marketplace_order`` for the
order, ``can_switch_on`` for the button, ``case_lines`` for the rules in plain
words. This module reads the catalogue row and the figures the desk stored on
it (``backtest_summary``, ``gate_result``) and shapes them. It never recomputes
a gate and never sorts by return.

A row with no stored figures is left out of the marketplace rather than shown
with zeros: an invented number on a strategy card is worse than no card.

Switch-on: he picks "ask me each time" or "place trades for me" (D14), and the
choice goes into the mandate he signs. It refuses a limit above its K1 ceiling and
a strategy that could never trade, and writes the run, its limits row and the
signed mandate with their audit rows on one transaction.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from fortitude_api import copy, k1
from fortitude_api.context import Ctx, ServiceError
from fortitude_api.onboarding import require_gate_complete
from fortitude_api.store import UserTx
from fortitude_api.store_trader import CatalogueRow, InstrumentRef
from fortitude_core.audit import Actor, Subject
from fortitude_core.money import Paise, format_paise
from fortitude_worker.lab.card import MarketEntry, marketplace_order
from fortitude_worker.lab.lifecycle import (
    BETA_NOTE,
    PaperProgress,
    Status,
    SwitchDecision,
    can_switch_on,
    paper_progress,
)
from fortitude_worker.lab.plain import case_lines, history_span
from fortitude_worker.lab.rules import enters_only_when_shut
from fortitude_worker.pg.desk import LAB_TO_SYMBOL

__all__ = [
    "approval_fields",
    "cannot_run",
    "card",
    "done_message",
    "list_strategies",
    "max_budget_paise",
    "switch_on",
    "switch_on_defaults",
]

PLAIN_NAMES: Final = {
    "GOLD": "Gold",
    "SILVER": "Silver",
    "OIL": "Oil",
    "NASDAQ100": "Nasdaq 100",
    "SP500": "S&P 500",
    "NVIDIA": "Nvidia",
    "TESLA": "Tesla",
    "APPLE": "Apple",
}
_MIN_TRADES: Final = 30
_MONTHS: Final = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)
_LINE_ORDER: Final = ("when", "then", "stop", "target", "time_exit", "signal_exit")


@dataclass(frozen=True, slots=True)
class Summary:
    """``strategy_catalogue.backtest_summary`` as the desk stores it. Integer paise."""

    trades: int
    worst_month_paise: int
    deepest_fall_paise: int
    net_pnl_paise: int
    fees_paise: int
    funding_paise: int
    slippage_paise: int
    budget_paise: int
    risk_per_trade_paise: int
    data_from: datetime
    data_to: datetime
    engine_version: str
    warnings: tuple[str, ...]
    equity: tuple[tuple[datetime, int], ...]
    #: ``market``, ``fixture`` or ``backup`` (ADR 0009). ``market`` for an older row.
    data_source: str = "market"

    @property
    def history_note(self) -> str | None:
        """The desk's own sentence for a run on backup history, or None.

        The worker writes it (``lab.splice.backup_note``) into ``warnings``;
        this only finds it, so the words exist in one place.
        """
        if self.data_source != "backup":
            return None
        return next((w for w in self.warnings if w.startswith("Backtested on ")), None)


def _int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int | str):
        return None
    try:
        return int(value)
    except ValueError:
        return None


def parse_summary(raw: Mapping[str, Any]) -> Summary | None:
    """None when anything the card needs is missing: the row is then not shown."""
    try:
        ints = {
            k: _int(raw.get(k))
            for k in (
                "trades",
                "worst_month_paise",
                "deepest_fall_paise",
                "net_pnl_paise",
                "fees_paise",
                "funding_paise",
                "slippage_paise",
                "budget_paise",
                "risk_per_trade_paise",
            )
        }
        if any(v is None for v in ints.values()):
            return None
        equity = tuple((datetime.fromisoformat(str(ts)), int(v)) for ts, v in raw.get("equity", []))
        return Summary(
            trades=ints["trades"] or 0,
            worst_month_paise=ints["worst_month_paise"] or 0,
            deepest_fall_paise=ints["deepest_fall_paise"] or 0,
            net_pnl_paise=ints["net_pnl_paise"] or 0,
            fees_paise=ints["fees_paise"] or 0,
            funding_paise=ints["funding_paise"] or 0,
            slippage_paise=ints["slippage_paise"] or 0,
            budget_paise=ints["budget_paise"] or 0,
            risk_per_trade_paise=ints["risk_per_trade_paise"] or 0,
            data_from=datetime.fromisoformat(str(raw["data_from"])),
            data_to=datetime.fromisoformat(str(raw["data_to"])),
            engine_version=str(raw["engine_version"]),
            warnings=tuple(str(w) for w in raw.get("warnings", [])),
            equity=equity,
            data_source=str(raw.get("data_source", "market")),
        )
    except (KeyError, TypeError, ValueError):
        return None


def _status(row: CatalogueRow) -> Status:
    return Status(row.status.capitalize())


def _counts(gate: Mapping[str, Any] | None, test: str) -> dict[str, int]:
    for t in (gate or {}).get("tests", []):
        if t.get("name") == test:
            return {str(k): int(v) for k, v in t.get("counts", [])}
    return {}


def _entry(row: CatalogueRow, summary: Summary) -> MarketEntry:
    c = _counts(row.gate_result, "bootstrap")
    runs = c.get("runs", 0)
    # A strategy with no bootstrap on record counts as the worst: unknown is not good.
    losses = c.get("ended_in_loss", runs) if runs else 1
    return MarketEntry(
        name=row.name,
        bootstrap_resamples=runs or 1,
        bootstrap_losses=losses,
        deepest_fall_paise=summary.deepest_fall_paise,
        net_pnl_paise=summary.net_pnl_paise,
    )


def _robustness_bps(e: MarketEntry) -> int:
    return (e.bootstrap_resamples - e.bootstrap_losses) * 10_000 // e.bootstrap_resamples


def _progress(row: CatalogueRow, now: datetime) -> PaperProgress | None:
    if _status(row) is not Status.PAPER or row.paper_started_at is None:
        return None
    return paper_progress(row.paper_started_at, now, signals_fired=0, signals_match=False)


def _label(row: CatalogueRow, paper: PaperProgress | None) -> str:
    status = _status(row)
    if status is Status.LISTED and row.beta_unchecked:
        return f"Listed · {BETA_NOTE}"
    if status is Status.PAPER and paper is not None:
        return paper.label
    if status is Status.WATCH:
        return "Watch (the desk is watching it)"
    return status.value


def _instrument(spec: Mapping[str, Any]) -> str:
    return PLAIN_NAMES.get(str(spec.get("instrument")), "this instrument")


def _decision(
    row: CatalogueRow, summary: Summary, paper: PaperProgress | None, *, owned: bool
) -> SwitchDecision:
    beta = row.beta_unchecked and _status(row) is Status.LISTED
    d = can_switch_on(
        _status(row),
        row.gate_status,  # type: ignore[arg-type]
        instrument_has_other_owner=owned,
        paper=paper,
        beta_unchecked=beta,
    )
    # The 30-trade floor is one of the gate's tests; a beta listing skipped the gate
    # (ADR 0011) and its card says so, and how few trades it made.
    if d.allowed and summary.trades < _MIN_TRADES and not beta:
        return SwitchDecision(False, copy.STRATEGY_TOO_FEW_TRADES)
    return d


async def _owned(tx: UserTx, spec: Mapping[str, Any]) -> tuple[InstrumentRef | None, bool]:
    symbol = LAB_TO_SYMBOL.get(str(spec.get("instrument")))
    inst = await tx.instrument_by_symbol(symbol) if symbol else None
    if inst is None:
        return None, False
    owner = await tx.instrument_owner(inst.id)
    return inst, owner is not None or await tx.run_on_instrument(inst.id)


async def _busy(tx: UserTx, inst: InstrumentRef, spec: Mapping[str, Any]) -> str:
    """What already has this market: something he switched on, or an open trade."""
    running = await tx.run_on_instrument(inst.id)
    line = copy.SWITCH_ON_RUNNING if running else copy.SWITCH_ON_OWNED
    return line.format(name=_instrument(spec))


async def list_strategies(ctx: Ctx, tx: UserTx) -> dict[str, Any]:
    """Already in the server's order: robustness, then the smaller deepest fall, then name."""
    await require_gate_complete(ctx, tx)
    now = ctx.now()
    shown: list[tuple[MarketEntry, CatalogueRow, Summary]] = []
    for row in await tx.catalogue_latest():
        summary = parse_summary(row.backtest_summary)
        if summary is not None:
            shown.append((_entry(row, summary), row, summary))
    by_name = {e.name: (e, r, s) for e, r, s in shown}
    out: list[dict[str, Any]] = []
    for e in marketplace_order([e for e, _, _ in shown]):
        _, row, summary = by_name[e.name]
        paper = _progress(row, now)
        decision = _decision(row, summary, paper, owned=False)
        if decision.allowed and (blocked := cannot_run(ctx, row.spec)):
            decision = SwitchDecision(False, blocked)
        item: dict[str, Any] = {
            "slug": row.slug,
            "name": row.name,
            "instrument": _instrument(row.spec),
            "status": _status(row).value,
            "status_label": _label(row, paper),
            "quality_checked": not row.beta_unchecked,
            "version": row.version,
            "worst_month_paise": summary.worst_month_paise,
            "deepest_fall_paise": summary.deepest_fall_paise,
            "return_paise": summary.net_pnl_paise,
            "robustness_line": _robustness_line(row),
            "trades": summary.trades,
            "robustness_bps": _robustness_bps(e),
        }
        if summary.history_note:
            item["history_note"] = summary.history_note
        if not decision.allowed:
            item["blocked_reason"] = decision.reason
        out.append(item)
    body: dict[str, Any] = {"strategies": out}
    if sum(1 for s in out if s["status"] == "Listed") < 2:
        body["note"] = copy.MARKET_FEW_LISTED
    return body


def _robustness_line(row: CatalogueRow) -> str:
    lines = (row.gate_result or {}).get("robustness_lines") or []
    if row.gate_status == "passed" and lines:
        return str(lines[-1])
    return "The safety check has not been passed"


def _month(ts: datetime) -> str:
    return f"{_MONTHS[ts.month - 1]} {ts.year}"


def _curve(summary: Summary) -> dict[str, Any]:
    pts = summary.equity
    if len(pts) < 2:
        return {
            "points": [],
            "deepest_fall_from": 0,
            "deepest_fall_to": 0,
            "caption": copy.STRATEGY_NO_FIGURES,
        }
    t0, t1 = pts[0][0], pts[-1][0]
    span = max(1, int((t1 - t0).total_seconds()))
    lo = min(v for _, v in pts)
    hi = max(v for _, v in pts)
    rng = hi - lo
    points = [
        {
            "x": int((ts - t0).total_seconds()) * 1000 // span,
            "y": 500 if rng == 0 else (v - lo) * 1000 // rng,
        }
        for ts, v in pts
    ]
    peak_i = 0
    best = (0, 0, 0)  # fall, from, to
    for i, (_, v) in enumerate(pts):
        if v > pts[peak_i][1]:
            peak_i = i
        fall = pts[peak_i][1] - v
        if fall > best[0]:
            best = (fall, peak_i, i)
    _, a, b = best
    caption = (
        f"Deepest fall: {format_paise(Paise(summary.deepest_fall_paise), whole=True)}, "
        f"{_month(pts[a][0])} to {_month(pts[b][0])}"
    )
    return {"points": points, "deepest_fall_from": a, "deepest_fall_to": b, "caption": caption}


def _loss(paise: int) -> str:
    text = format_paise(Paise(paise), whole=True)
    return text if paise <= 0 else f"+{text}"


def _rule_lines(spec: Mapping[str, Any]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    # The spec's own timeframe, as every other caller of case_lines passes it.
    # Taking the "1d" default here named an hourly rule's average "100-day".
    timeframe = str(spec.get("timeframe", "1d"))
    for case in spec.get("cases", []):
        lines = case_lines(case, timeframe)
        out += [{"kind": k, "text": lines[k]} for k in _LINE_ORDER if k in lines]
    return out


async def card(ctx: Ctx, tx: UserTx, slug: str) -> dict[str, Any]:
    await require_gate_complete(ctx, tx)
    row = await tx.catalogue_get(slug)
    summary = parse_summary(row.backtest_summary) if row else None
    if row is None or summary is None:
        raise ServiceError(404, copy.STRATEGY_NOT_ON_OFFER, code="not_found")
    now = ctx.now()
    paper = _progress(row, now)
    inst, owned = await _owned(tx, row.spec)
    decision = _decision(row, summary, paper, owned=False)
    if decision.allowed and (blocked := cannot_run(ctx, row.spec)):
        decision = SwitchDecision(False, blocked)
    if decision.allowed and owned and inst is not None:
        decision = SwitchDecision(False, await _busy(tx, inst, row.spec))
    gate = row.gate_result or {}
    if row.gate_status == "passed":
        robustness = [str(x) for x in gate.get("robustness_lines", [])]
    elif row.gate_status == "not_run":
        robustness = ["The safety check has not been run"]
    else:
        robustness = ["Did not pass the safety check", *[str(r) for r in gate.get("reasons", [])]]
    notes = [paper.card_note] if paper is not None else []
    if row.beta_unchecked:
        notes.insert(0, copy.STRATEGY_BETA_UNCHECKED)
    if summary.history_note:
        notes.append(f"{summary.history_note}.")
    if "funding estimated" in summary.warnings:
        notes.append("Funding is estimated for part of this period.")
    if summary.trades < _MIN_TRADES:
        notes.append(f"Only {summary.trades} trades; too few to judge")
    span = history_span((summary.data_to - summary.data_from).days)
    source = row.spec.get("source") or {}
    computed = row.gate_checked_at.date().isoformat() if row.gate_checked_at else "not run"
    origin = (
        "price history and a backup source" if summary.data_source == "backup" else "price history"
    )
    body: dict[str, Any] = {
        "slug": row.slug,
        "name": row.name,
        "instrument": _instrument(row.spec),
        "version": row.version,
        "status": _status(row).value,
        "status_label": _label(row, paper),
        "rules": _rule_lines(row.spec),
        "replicates": (
            {"idea": str(source["idea"]), "url": str(source["url"])}
            if source.get("idea") and source.get("url")
            else None
        ),
        "reference_line": (
            f"On a {format_paise(Paise(summary.budget_paise), whole=True)} account risking "
            f"{format_paise(Paise(summary.risk_per_trade_paise), whole=True)} a trade, "
            f"over {span}."
        ),
        "worst_month_paise": summary.worst_month_paise,
        "deepest_fall_paise": summary.deepest_fall_paise,
        "return_paise": summary.net_pnl_paise,
        "gate_status": row.gate_status,
        "quality_checked": not row.beta_unchecked,
        "robustness_lines": robustness,
        "curve": _curve(summary),
        "trades": summary.trades,
        "period": f"{summary.data_from.date()} to {summary.data_to.date()}",
        "fees_paise": summary.fees_paise,
        "funding_paise": summary.funding_paise,
        "slippage_paise": summary.slippage_paise,
        "notes": notes,
        "stamp": (
            f"Data {summary.data_from.date()} to {summary.data_to.date()} · engine "
            f"{summary.engine_version} · computed {computed} · source: {origin}"
        ),
        "past_results_line": copy.STRATEGY_PAST_LINE,
        "can_switch_on": decision.allowed,
    }
    if paper is not None:
        body["paper_note"] = paper.card_note
    if not decision.allowed:
        body["switch_on_reason"] = decision.reason
    return body


# ---------------------------------------------------------------------------
# Switch-on (M3)
# ---------------------------------------------------------------------------


def cannot_run(ctx: Ctx, spec: Mapping[str, Any]) -> str | None:
    """Why this could not trade even if he switched it on (ADR 0015), or None."""
    if enters_only_when_shut(spec):
        return copy.RUN_NEVER_ENTERS
    if not ctx.config.settings.strategy_runs_enabled:
        return copy.RUNS_NOT_OPEN
    return None


async def max_budget_paise(ctx: Ctx, tx: UserTx) -> int:
    """The most he may put behind a run: his paper account's starting figure.

    Public because Module 8's "Run on paper" is this same step (spec 08, P3) and
    a second copy of the ceiling is a second ceiling.
    """
    acct = await tx.get_paper_account()
    if acct is None:
        raise ServiceError(409, copy.SWITCH_ON_NO_ACCOUNT, code="no_account")
    return acct.starting_paise


async def _load(ctx: Ctx, tx: UserTx, slug: str) -> tuple[CatalogueRow, Summary]:
    await require_gate_complete(ctx, tx)
    row = await tx.catalogue_get(slug)
    summary = parse_summary(row.backtest_summary) if row else None
    if row is None or summary is None:
        raise ServiceError(404, copy.STRATEGY_NOT_ON_OFFER, code="not_found")
    return row, summary


def approval_fields() -> dict[str, Any]:
    """Both choices are his from the start (D14); what "place trades for me" means."""
    return {"automatic_unlocked": True, "automatic_note": copy.SWITCH_ON_AUTOMATIC_NOTE}


def done_message(approval: str) -> str:
    return copy.SWITCH_ON_DONE_AUTOMATIC if approval == "automatic" else copy.SWITCH_ON_DONE


async def switch_on_defaults(ctx: Ctx, tx: UserTx, slug: str) -> dict[str, Any]:
    row, _ = await _load(ctx, tx, slug)
    max_budget = await max_budget_paise(ctx, tx)
    f = k1.figures(min(k1.DEFAULT_BUDGET_PAISE, max_budget), None, None)
    return {
        "slug": row.slug,
        "name": row.name,
        "instrument": _instrument(row.spec),
        "version": row.version,
        "budget_paise": f.budget_paise,
        "max_budget_paise": max_budget,
        "per_trade_paise": f.per_trade_paise,
        "per_trade_cap_paise": f.per_trade_cap_paise,
        "daily_loss_paise": f.daily_loss_paise,
        "daily_loss_cap_paise": f.daily_loss_cap_paise,
        "total_loss_paise": f.total_loss_paise,
        "worst_day_paise": f.worst_day_paise,
        "expiry_days": k1.STRATEGY_EXPIRY_DAYS,
        **approval_fields(),
    }


async def _verdict(
    ctx: Ctx,
    tx: UserTx,
    row: CatalogueRow,
    summary: Summary,
    f: k1.Figures,
    max_budget: int,
    version: int | None,
) -> tuple[str | None, InstrumentRef | None]:
    """The first reason this cannot go ahead, in one sentence, and the instrument."""
    if version is not None and version != row.version:
        return copy.STRATEGY_NEWER_VERSION, None
    inst, owned = await _owned(tx, row.spec)
    decision = _decision(row, summary, _progress(row, ctx.now()), owned=False)
    if not decision.allowed:
        return decision.reason, inst
    if blocked := cannot_run(ctx, row.spec):
        return blocked, inst
    if await tx.global_kill_engaged() or await tx.user_kill_engaged():
        return copy.SWITCH_ON_PAUSED, inst
    if inst is None:
        return copy.STRATEGY_NOT_ON_OFFER, None
    if owned:
        return await _busy(tx, inst, row.spec), inst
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
    slug: str,
    *,
    budget_rupees: int,
    per_trade_rupees: int | None,
    daily_loss_rupees: int | None,
    approval: str,
    version: int | None,
    confirm: bool,
) -> dict[str, Any]:
    """Recompute the figures; with ``confirm`` also sign and create the run."""
    row, summary = await _load(ctx, tx, slug)
    max_budget = await max_budget_paise(ctx, tx)
    f = k1.figures(
        budget_rupees * 100,
        None if per_trade_rupees is None else per_trade_rupees * 100,
        None if daily_loss_rupees is None else daily_loss_rupees * 100,
    )
    reason, inst = await _verdict(ctx, tx, row, summary, f, max_budget, version)
    preview: dict[str, Any] = {
        "slug": row.slug,
        "instrument": _instrument(row.spec),
        "version": row.version,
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
        **approval_fields(),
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
        "kind": "strategy_run",
        "slug": row.slug,
        "version": row.version,
        "budget_paise": lim.budget_paise,
        "loss_per_trade_bps": lim.per_trade_loss_bps,
        "daily_loss_bps": lim.daily_loss_bps,
        "total_loss_bps": lim.total_loss_bps,
        "max_leverage": str(lim.max_leverage),
        "approval": approval,
    }
    run = await tx.create_strategy_run(
        catalogue_id=row.id,
        instrument_id=inst.id,
        limits=lim,
        approval_mode=approval,
        mandate_body=body,
        now=now,
        expires_at=expires,
    )
    actor = Actor("user", str(tx.user_id))
    detail = {**body, "run_id": str(run.run_id), "at": now.astimezone(UTC).isoformat()}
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
        action="strategy.switched_on",
        subject=Subject("strategy_run", str(run.run_id)),
        inputs={"slug": row.slug, "version": row.version},
        payload=detail,
        user_id=tx.user_id,
    )
    await tx.emit(
        "strategy_switched_on",
        mode="strategy",
        screen_id="S19",
        props={
            "slug": row.slug,
            "version": row.version,
            "approval_mode": approval,
            "budget_paise": lim.budget_paise,
        },
    )
    return {**preview, "run_id": str(run.run_id), "message": done_message(approval)}
