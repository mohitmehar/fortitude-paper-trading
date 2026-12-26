"""The limits screen (K1, K2, K4), S27: the read.

The screen shows his limits, which guards are armed or holding, and for each run
the choice he made when he switched it on, what it last checked and what it last
decided (ADR 0015). Nothing here changes a limit; the one write, making a limit
tighter, is ``limits_write`` behind ``PUT /v1/limits``.

An account with no ``risk_limits`` row of its own is on the standard K1
figures and is told so plainly. A limit he has tightened says what the
standard is. Each tightenable limit carries the lowest it may go
(``tighten_min``), which is the server's floor, so the screen never offers a
figure the server would refuse. A strategy's or agent's own limits sit on its
own row, with its own budget, and are not repeated here.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fortitude_api import copy, k1
from fortitude_api import runs as runs_service
from fortitude_api.context import Ctx
from fortitude_api.onboarding import require_gate_complete
from fortitude_api.store import UserTx
from fortitude_api.store_trader import RunRow
from fortitude_core.money import Paise, format_paise
from fortitude_core.timeutil import format_ist, trading_day

__all__ = ["get_limits"]


def _pct(bps: int) -> str:
    whole, frac = divmod(bps, 100)
    return f"{whole}%" if frac == 0 else f"{whole}.{frac:02d}%"


def _limit(
    key: str,
    label: str,
    note: str,
    *,
    paise: int | None = None,
    value: str | None = None,
    tighten_min: int | None = None,
) -> dict[str, Any]:
    # id lets the screen pair a limit with today's use of it without
    # matching on the wording, which is copy and may change. `tightenable`
    # is true only where `PUT /v1/limits` takes this limit and it has room to
    # go lower; `tighten_min` is the lowest it may go (paise or a count).
    can = tighten_min is not None and (
        (paise is not None and paise > tighten_min)
        or (value is not None and value.isdigit() and int(value) > tighten_min)
    )
    out: dict[str, Any] = {"id": key, "label": label, "note": note, "tightenable": can}
    if paise is not None:
        out["paise"] = paise
    if value is not None:
        out["value"] = value
    if tighten_min is not None:
        out["tighten_min"] = tighten_min
    return out


def _note(share: str, standard: str | None) -> str:
    """'2% of your account.' plus, once tightened, what the standard is."""
    if standard is None:
        return f"{share} The standard limit."
    return f"{share} You tightened this; the standard is {standard}."


def _run(row: RunRow, missed: int, now: datetime, *, enabled: bool) -> dict[str, Any]:
    clean_days = max(0, (now - row.started_at).days) if row.pause_reason is None else 0
    # Assumption: the schema records no breach on a run, so a pause is the only
    # thing that resets the day count. The agent never unlocks (Q18).
    is_agent = row.kind == "agent"
    out: dict[str, Any] = {
        "id": str(row.id),
        "name": row.name,
        "kind": row.kind,
        "instrument": row.instrument,
        "approval": "confirm_each" if row.kind == "agent" else row.approval,
        "confirmed_trades": row.confirmed_trades,
        "confirmed_trades_needed": k1.UNLOCK_TRADES,
        "clean_days": clean_days,
        "clean_days_needed": k1.UNLOCK_DAYS,
        "missed_cards": missed,
    }
    if is_agent:
        out["approval_note"] = copy.AGENT_CONFIRM_ONLY
    else:
        # He chose at switch-on (D14); there is nothing left to earn.
        out |= {"automatic_available": True, **runs_service.status_fields(row, enabled=enabled)}
    if row.status == "paused" and not row.ended:
        out["paused"] = {
            "reason": row.pause_reason or "Paused",
            "until": row.paused_until.isoformat() if row.paused_until else None,
        }
    return out


async def get_limits(ctx: Ctx, tx: UserTx) -> dict[str, Any]:
    await require_gate_complete(ctx, tx)
    now = ctx.now()
    signed = await tx.account_limits()
    acct = await tx.get_paper_account()
    budget_paise = signed.budget_paise if signed else (acct.starting_paise if acct else 0)
    per_trade = signed.per_trade_loss_bps if signed else k1.PER_TRADE_BPS
    daily = signed.daily_loss_bps if signed else k1.DAILY_BPS
    total = signed.total_loss_bps if signed else k1.TOTAL_BPS
    acct_day = signed.account_daily_loss_bps if signed else k1.ACCOUNT_DAILY_BPS
    lev = signed.max_leverage if signed else k1.MAX_LEVERAGE
    open_n = signed.max_open_positions if signed else k1.MAX_OPEN
    trades_n = signed.max_trades_per_day if signed else k1.MAX_TRADES
    cooldown = signed.cooldown_after_stop_min if signed else k1.COOLDOWN_MIN
    stopouts = signed.max_stopouts_per_day if signed else k1.MAX_STOPOUTS

    def money_std(bps: int, std_bps: int) -> str | None:
        if bps >= std_bps:
            return None
        return format_paise(Paise(k1.loss_paise(budget_paise, std_bps)), whole=True)

    def count_std(n: int, std: int) -> str:
        return "The standard limit." if n >= std else f"You tightened this; the standard is {std}."

    floor = ctx.config.limits_min_loss_paise
    per_trade_paise = k1.loss_paise(budget_paise, per_trade)
    account = [
        _limit(
            "per_trade",
            "Most you can lose on one trade",
            _note(f"{_pct(per_trade)} of your account.", money_std(per_trade, k1.PER_TRADE_BPS)),
            paise=per_trade_paise,
            tighten_min=floor,
        ),
        _limit(
            "day",
            "Most you can lose in a day, on your own trades",
            _note(f"{_pct(daily)} of your account.", money_std(daily, k1.DAILY_BPS)),
            paise=k1.loss_paise(budget_paise, daily),
            tighten_min=max(floor, per_trade_paise),
        ),
        _limit(
            "account_day",
            "Most the whole account can lose in a day",
            f"{_pct(acct_day)} of your account, counting strategies and the agent too.",
            paise=k1.loss_paise(budget_paise, acct_day),
        ),
        _limit(
            "total",
            "Most you can lose in total",
            f"{_pct(total)} of your account.",
            paise=k1.loss_paise(budget_paise, total),
        ),
        _limit(
            "leverage", "Highest leverage", "Set on every order.", value=f"{lev.normalize():f}x"
        ),
        _limit(
            "open",
            "Open positions at once",
            count_std(open_n, k1.MAX_OPEN),
            value=str(open_n),
            tighten_min=1,
        ),
        _limit(
            "trades",
            "Trades in a day",
            count_std(trades_n, k1.MAX_TRADES),
            value=str(trades_n),
            tighten_min=1,
        ),
    ]

    today = trading_day(now)
    rows = await tx.guard_rows(today)
    cooling = [
        r
        for r in rows
        if r.last_stop_at is not None and (now - r.last_stop_at).total_seconds() < cooldown * 60
    ]
    # The day's count is the whole account's, as the risk engine reads it.
    stopped = [r for r in rows if r.stopouts_today > 0]
    if sum(r.stopouts_today for r in stopped) < stopouts:
        stopped = []
    guards = [
        {
            "id": "cooldown",
            "name": copy.GUARD_COOLDOWN_NAME,
            "description": copy.GUARD_COOLDOWN_TEXT,
            "state": "active" if cooling else "armed",
            **(
                {
                    "active_note": " ".join(
                        copy.GUARD_COOLDOWN_ACTIVE.format(
                            name=r.instrument,
                            time=format_ist(r.last_stop_at).split(" ", 1)[-1],
                        )
                        for r in cooling
                        if r.last_stop_at is not None
                    )
                }
                if cooling
                else {}
            ),
        },
        {
            "id": "stopouts",
            "name": copy.GUARD_STOPOUTS_NAME,
            "description": copy.GUARD_STOPOUTS_TEXT.format(n=stopouts),
            "state": "active" if stopped else "armed",
            **(
                {
                    "active_note": " ".join(
                        copy.GUARD_STOPOUTS_ACTIVE.format(name=r.instrument, n=r.stopouts_today)
                        for r in stopped
                    )
                }
                if stopped
                else {}
            ),
        },
    ]

    # What today has used, counted as the risk engine counts it (K1's meters).
    # The trading day starts 00:00 UTC (05:30 IST).
    day_start = datetime(now.year, now.month, now.day, tzinfo=UTC)
    used = await tx.usage_today(day_start)
    today_block = {
        "loss_paise": max(0, -used.realised_today_paise),
        "account_loss_paise": max(0, -used.account_realised_today_paise),
        "total_loss_paise": max(0, -used.realised_total_paise),
        "open_positions": used.open_positions,
        "entries_today": used.entries_today,
        "resets_at": (day_start + timedelta(days=1)).isoformat(),
    }

    missed = await tx.missed_cards()
    on = ctx.config.settings.strategy_runs_enabled
    runs = [_run(r, missed.get(r.id, 0), now, enabled=on) for r in await tx.run_rows()]
    body: dict[str, Any] = {
        "account_limits": account,
        "guards": guards,
        "runs": runs,
        "tighten_only_note": copy.LIMITS_TIGHTEN_ONLY,
        "today": today_block,
        # When he last changed them, or None while the standard limits apply.
        "tightened_at": signed.signed_at.isoformat() if signed and signed.signed_at else None,
    }
    if await tx.global_kill_engaged() or await tx.user_kill_engaged():
        body["paused_banner"] = {"reason": copy.TRADING_PAUSED_BANNER, "until": None}
    return body
