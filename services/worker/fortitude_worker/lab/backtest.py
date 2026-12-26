"""The backtester (L1).

Bar by bar over daily, hourly or 15-minute candles (the spec's ``timeframe``), with the
venue's own fee rate, GST, funding and
slippage. The rules, in the order the spec states them:

- A signal formed at a bar's **close** fills at the **next bar's open**, plus
  slippage. Nothing later than bar ``i`` is read when deciding at bar ``i``.
- Size comes from the rupees he will lose at the stop, rounded **down** to whole
  contracts. Leverage is the lowest whole number (1x to 5x) whose margin fits the
  budget, and the trade is refused if its forced close would be nearer than 3x
  the stop distance.
- A stop triggers on the bar's low (long) or high (short); a bar that opens past
  the stop fills at the open (gap). If the stop and the target both lie inside
  one bar, the stop wins.
- Time and signal exits decided at a close fill at the next open. A hold is
  counted in whole days on daily bars (as it always was) and in elapsed time on
  intraday bars, so "after 6 hours" means six hours from the fill.
- Clock and US-session conditions read the instant a bar closes, which is the
  instant the next bar opens and the order fills; they exist only on intraday
  bars. The session is New York's clock and the exchange calendar, whatever the
  instrument: a tokenised stock trades all night while its underlying is shut.
- Entries are **not** blocked while the US market is shut: the backtest fills at
  any bar's open, as the paper venue would for a 24/7 perp. A rule that should
  only trade in the session says so with a ``us_session`` condition.
- One position at a time. A case that has just entered is not re-armed until its
  entry condition has turned false.

Money: ``Decimal`` for dollars and contracts, integer paise for rupees. The
exact USD-to-rupee rate is part of the cost profile and recorded with the run.

Sizing uses the same arithmetic as the card (stop distance times contract value
times contracts); when ``fortitude_core.contracts`` lands, ``size_contracts``
is the one function to swap for it.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from fortitude_core.market_hours import MarketHolidays
from fortitude_core.money import MONEY_CONTEXT, Paise, size_round_down
from fortitude_indicators import INDICATOR_VERSION
from fortitude_worker.lab.metrics import rebuild
from fortitude_worker.lab.models import (
    ENGINE_VERSION,
    FORCED_CLOSE_MULTIPLE,
    HUNDRED,
    MAX_LEVERAGE,
    ONE,
    ZERO,
    BacktestResult,
    CostProfile,
    DailyBar,
    FundingPoint,
    InstrumentSpec,
    RefAccount,
    Trade,
    usd_to_paise,
)
from fortitude_worker.lab.rules import Case, Evaluator, uses_session
from fortitude_worker.lab.signals import Decider, Held

_BPS = Decimal(10_000)
MIN_TRADES_FLAG = 30


@dataclass(slots=True)
class _Open:
    case: Case
    entry_idx: int
    entry_ts: datetime
    entry_px: Decimal
    contracts: int
    leverage: int
    sign: int
    stop_px: Decimal
    target_px: Decimal | None
    worst_usd: Decimal
    slippage_usd: Decimal


def data_hash(
    bars: Sequence[DailyBar],
    funding: Sequence[FundingPoint],
    instrument: InstrumentSpec,
    holidays: MarketHolidays | None = None,
) -> str:
    """Hash of every input number, so a result can be tied to the data behind it."""
    digest = hashlib.sha256()
    digest.update(f"{instrument.key}|{instrument.symbol}|{instrument.contract_value}".encode())
    if holidays is not None:
        digest.update(f"H{sorted(holidays.closed)}{sorted(holidays.early_closes.items())}".encode())
    for b in bars:
        digest.update(
            f"{b.ts.isoformat()}|{b.open}|{b.high}|{b.low}|{b.close}|{b.volume};".encode()
        )
    for f in funding:
        digest.update(f"F{f.ts.isoformat()}|{f.rate};".encode())
    return digest.hexdigest()


def slippage_fraction(instrument: InstrumentSpec, costs: CostProfile) -> Decimal:
    """Half the last measured spread plus 1 bp, per side, times the stress multiple."""
    bps = instrument.spread_bps / 2 * costs.slippage_floor_multiple + costs.extra_slippage_bps
    return MONEY_CONTEXT.divide(bps * costs.slippage_multiplier, _BPS)


def size_contracts(
    *,
    entry_px: Decimal,
    stop_pct: Decimal,
    instrument: InstrumentSpec,
    account: RefAccount,
    costs: CostProfile,
) -> tuple[int, int] | str:
    """``(contracts, leverage)``, or the reason the trade cannot be taken.

    Contracts round down, so the loss at the stop never exceeds the rupees named.
    """
    stop_distance = MONEY_CONTEXT.divide(entry_px * stop_pct, HUNDRED)
    loss_per_contract_usd = stop_distance * instrument.contract_value
    risk_usd = MONEY_CONTEXT.divide(
        Decimal(int(account.risk_per_trade_paise)), HUNDRED * costs.usd_inr
    )
    contracts = size_round_down(MONEY_CONTEXT.divide(risk_usd, loss_per_contract_usd))
    if contracts < 1:
        return "below_min_size"
    notional = entry_px * instrument.contract_value * contracts
    budget_usd = MONEY_CONTEXT.divide(Decimal(int(account.budget_paise)), HUNDRED * costs.usd_inr)
    limit = min(MAX_LEVERAGE, instrument.max_leverage)
    leverage = next((x for x in range(1, limit + 1) if notional / x <= budget_usd), None)
    if leverage is None:
        return "margin_exceeds_budget"
    distance_to_forced_close = ONE / leverage - costs.maintenance_margin_rate
    if distance_to_forced_close < FORCED_CLOSE_MULTIPLE * stop_pct / HUNDRED:
        return "forced_close_too_near"
    return contracts, leverage


def _funding_cost_usd(
    *,
    opened: _Open,
    exit_ts: datetime,
    instrument: InstrumentSpec,
    funding: Sequence[FundingPoint],
    costs: CostProfile,
) -> tuple[Decimal, bool]:
    """Funding paid over the hours held (positive = paid), and whether it is estimated."""
    notional = opened.entry_px * instrument.contract_value * opened.contracts
    points = [f for f in funding if opened.entry_ts <= f.ts < exit_ts]
    estimated = not points
    if points:
        total_rate = sum((f.rate for f in points), ZERO)
    else:
        hours = Decimal(int((exit_ts - opened.entry_ts).total_seconds())) / 3600
        intervals = int(hours // instrument.funding_interval_hours)
        total_rate = costs.estimated_funding_rate * intervals
    return notional * total_rate * opened.sign * costs.funding_multiplier, estimated


def _close(
    *,
    opened: _Open,
    exit_ts: datetime,
    exit_ref: Decimal,
    reason: str,
    instrument: InstrumentSpec,
    funding: Sequence[FundingPoint],
    costs: CostProfile,
    slip: Decimal,
) -> Trade:
    exit_px = exit_ref * (ONE - slip * opened.sign)
    cv = instrument.contract_value
    qty = Decimal(opened.contracts) * cv
    gross = (exit_px - opened.entry_px) * qty * opened.sign
    fee_rate = instrument.taker_fee_rate * costs.fee_multiplier
    fees = (opened.entry_px + exit_px) * qty * fee_rate
    gst = fees * costs.gst_pct / HUNDRED
    funding_usd, estimated = _funding_cost_usd(
        opened=opened, exit_ts=exit_ts, instrument=instrument, funding=funding, costs=costs
    )
    slippage_usd = opened.slippage_usd + exit_ref * slip * qty
    pnl = gross - fees - gst - funding_usd
    fx = costs.usd_inr
    worst = min(opened.worst_usd, gross) - fees - gst - funding_usd
    return Trade(
        case_id=opened.case.id,
        side="long" if opened.sign > 0 else "short",
        entry_ts=opened.entry_ts,
        exit_ts=exit_ts,
        entry_px=opened.entry_px,
        exit_px=exit_px,
        contracts=opened.contracts,
        leverage=opened.leverage,
        fees_usd=fees,
        gst_usd=gst,
        funding_usd=funding_usd,
        slippage_usd=slippage_usd,
        pnl_usd=pnl,
        pnl_paise=usd_to_paise(pnl, fx),
        fees_paise=usd_to_paise(fees, fx),
        gst_paise=usd_to_paise(gst, fx),
        funding_paise=usd_to_paise(funding_usd, fx),
        slippage_paise=usd_to_paise(slippage_usd, fx),
        worst_paise=Paise(min(int(usd_to_paise(worst, fx)), int(usd_to_paise(pnl, fx)))),
        exit_reason=reason,
        funding_estimated=estimated,
    )


def run_backtest(
    spec: Mapping[str, Any],
    bars: Sequence[DailyBar],
    instrument: InstrumentSpec,
    *,
    funding: Sequence[FundingPoint] = (),
    account: RefAccount | None = None,
    costs: CostProfile | None = None,
    holidays: MarketHolidays | None = None,
) -> BacktestResult:
    """Run every case of ``spec`` over ``bars`` and return trades plus metrics."""
    account = account or RefAccount()
    costs = costs or CostProfile()
    if len(bars) < 2:
        raise ValueError("a backtest needs at least two bars")
    if any(b.ts.tzinfo is None for b in bars):
        raise ValueError("bar timestamps must be timezone-aware")
    if any(bars[i].ts >= bars[i + 1].ts for i in range(len(bars) - 1)):
        raise ValueError("bars must be strictly increasing in time")

    ev = Evaluator(spec, bars, holidays)
    if any(bars[i + 1].ts - bars[i].ts < ev.bar_delta for i in range(len(bars) - 1)):
        raise ValueError(f"bars are closer together than the spec's {ev.timeframe} timeframe")
    slip = slippage_fraction(instrument, costs)
    trades: list[Trade] = []
    skipped = 0
    position: _Open | None = None
    pending_entry: Case | None = None
    pending_exit: str | None = None
    decider = Decider(ev)
    cv = instrument.contract_value
    last = len(bars) - 1

    def finish(opened: _Open, idx: int, ref: Decimal, reason: str, at_open: bool) -> Trade:
        ts = bars[idx].ts if at_open else bars[idx].ts + ev.bar_delta
        return _close(
            opened=opened,
            exit_ts=ts,
            exit_ref=ref,
            reason=reason,
            instrument=instrument,
            funding=funding,
            costs=costs,
            slip=slip,
        )

    for i, bar in enumerate(bars):
        # 1. Fill what was decided at the previous close.
        if position is None and pending_entry is not None:
            case, pending_entry = pending_entry, None
            sign = 1 if case.direction == "long" else -1
            fill = bar.open * (ONE + slip * sign)
            sized = size_contracts(
                entry_px=fill,
                stop_pct=case.stop_pct,
                instrument=instrument,
                account=account,
                costs=costs,
            )
            if isinstance(sized, str):
                skipped += 1
            else:
                contracts, leverage = sized
                stop_px = fill * (ONE - case.stop_pct / HUNDRED * sign)
                target_px = (
                    fill * (ONE + case.target_pct / HUNDRED * sign) if case.target_pct else None
                )
                qty = Decimal(contracts) * cv
                position = _Open(
                    case,
                    i,
                    bar.ts,
                    fill,
                    contracts,
                    leverage,
                    sign,
                    stop_px,
                    target_px,
                    ZERO,
                    bar.open * slip * qty,
                )
        elif position is not None and pending_exit is not None:
            trades.append(finish(position, i, bar.open, pending_exit, True))
            position, pending_exit = None, None

        # 2. Intrabar: stop and target. The stop wins a tie; a gap fills at the open.
        if position is not None:
            p = position
            adverse, favourable = (bar.low, bar.high) if p.sign > 0 else (bar.high, bar.low)
            qty = Decimal(p.contracts) * cv
            stop_hit = adverse <= p.stop_px if p.sign > 0 else adverse >= p.stop_px
            target_hit = p.target_px is not None and (
                favourable >= p.target_px if p.sign > 0 else favourable <= p.target_px
            )
            if stop_hit:
                gapped = bar.open <= p.stop_px if p.sign > 0 else bar.open >= p.stop_px
                ref = bar.open if gapped else p.stop_px
                p.worst_usd = min(p.worst_usd, (ref - p.entry_px) * qty * p.sign)
                trades.append(finish(p, i, ref, "stop", gapped))
                position = None
            elif target_hit and p.target_px is not None:
                gapped = bar.open >= p.target_px if p.sign > 0 else bar.open <= p.target_px
                ref = bar.open if gapped else p.target_px
                p.worst_usd = min(p.worst_usd, (adverse - p.entry_px) * qty * p.sign)
                trades.append(finish(p, i, ref, "target", gapped))
                position = None
            else:
                p.worst_usd = min(p.worst_usd, (adverse - p.entry_px) * qty * p.sign)

        # 3. Decide at this close (lab.signals, shared with a live run). Fills happen
        # at the next open, so the last bar decides nothing.
        if i < last:
            held = (
                None
                if position is None
                else Held(position.case, position.entry_ts, i - position.entry_idx + 1)
            )
            decision = decider.decide(i, held)
            pending_entry, pending_exit = decision.entry, decision.exit
        elif position is not None:
            trades.append(finish(position, i, bar.close, "end_of_data", False))
            position = None

    metrics = rebuild(trades)
    warnings: list[str] = []
    if metrics.trades < MIN_TRADES_FLAG:
        warnings.append(f"Only {metrics.trades} trades; too few to judge")
    if any(t.funding_estimated for t in trades):
        warnings.append("funding estimated")
    if holidays is None and uses_session(spec):
        warnings.append("US market holidays not applied; every weekday counted as a session")
    return BacktestResult(
        strategy=str(spec["name"]),
        version=int(spec["version"]),
        instrument=instrument.key,
        data_from=bars[0].ts,
        data_to=bars[-1].ts,
        engine_version=ENGINE_VERSION,
        indicator_version=INDICATOR_VERSION,
        data_hash=data_hash(bars, funding, instrument, holidays),
        cost_profile=costs,
        account=account,
        trades=tuple(trades),
        metrics=metrics,
        skipped_signals=skipped,
        warnings=tuple(warnings),
    )
