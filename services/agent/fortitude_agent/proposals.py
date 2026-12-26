"""From a model's proposal to a trade card row, or to a plain-sentence rejection.

This is where "code decides" lives for the agent. The model's reply
(``agent_proposal.v1``) carries no size, leverage or rupee field; everything
numeric on the card is computed here:

* **size** from the mandate's loss-per-trade and the stop distance, rounded
  down; **most you can lose** rounded up to the whole rupee, and re-checked
  against the loss budget (size steps down until it fits);
* **leverage** the lowest of the mandate's, the 5x ceiling, and the level that
  keeps a forced close at least 3x the stop distance away (Assumption: forced
  close at ``price / leverage``, ignoring maintenance margin);
* **margin**, **target gain** and **funding per day** from the instrument spec.

Then mandate limits, then the injected risk gate. Nothing here can place an
order; the output is a dict for ``CardStore.insert_proposed``, which only ever
writes status ``proposed`` (the agent's database role enforces the same).

Hedge semantics with merged positions (spec A3):

* instrument owned by the **agent**: a hedge is reduce-only against its own
  position and never flips it;
* instrument owned by him or a strategy: the agent never opens an opposite
  order; it proposes a reduce-only partial close, **always confirm-each**;
* a different instrument as a hedge: allowed only inside the mandate and only
  if the agent can own it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_DOWN, ROUND_FLOOR, Decimal
from typing import Any, Final, Literal

from fortitude_agent import mandate as mandate_rules
from fortitude_agent.config import AgentConfig
from fortitude_agent.domain import CalendarEvent, InstrumentSpec, Position, PriceTick
from fortitude_agent.mandate import MandateRecord, MandateUsage
from fortitude_agent.ports import AccountView, RiskGate
from fortitude_agent.schemas import AgentProposal
from fortitude_core.money import bps_of, loss_paise_round_up

DISPLAY_NAMES: Final[dict[str, str]] = {
    "XAUTUSD": "Gold",
    "SLVONUSD": "Silver",
    "OILUSD": "Oil",
    "QQQX": "Nasdaq-100 (QQQ)",
    "SPYX": "S&P 500 (SPY)",
    "NVDAX": "Nvidia",
    "TSLAX": "Tesla",
    "AAPLX": "Apple",
}

# Fields the model filled; the app renders them amber until he confirms (rule 4).
AI_FILLED: Final = (
    "thesis",
    "case_for",
    "case_against",
    "stop_distance",
    "target_distance",
    "invalidation",
)


def name_of(symbol: str) -> str:
    return DISPLAY_NAMES.get(symbol, symbol)


@dataclass(frozen=True, slots=True)
class Accepted:
    row: dict[str, Any]
    confirm_only: bool


@dataclass(frozen=True, slots=True)
class Rejected:
    code: str
    sentence: str


@dataclass(frozen=True, slots=True)
class Noop:
    pass


Decision = Accepted | Rejected | Noop


@dataclass(frozen=True, slots=True)
class ProposalContext:
    agent_id: str
    user_id: str
    run_id: str
    mandate: MandateRecord | None
    usage: MandateUsage
    positions: tuple[Position, ...]
    prices: dict[str, PriceTick]
    specs: dict[str, InstrumentSpec]
    us_market_open: bool
    now: datetime
    slot: Literal["event_24h", "event_2h", "recheck", "move"]
    approval_state: Literal["confirm_each", "automatic"]
    event: CalendarEvent | None
    account: AccountView
    cfg: AgentConfig


def _reject(code: str, sentence: str) -> Rejected:
    return Rejected(code, sentence)


def wrong_if_sentence(proposal: AgentProposal) -> str:
    inv = proposal.invalidation
    assert inv is not None and proposal.instrument is not None
    name = name_of(proposal.instrument)
    if inv.kind == "price_cross":
        verb = "closes below" if inv.direction == "below" else "closes above"
        return f"Wrong if: {name} {verb} {inv.level}."
    if inv.kind == "time":
        return f"Wrong if: {inv.minutes_after_event} minutes after the event have passed."
    labels = {
        "above_forecast": "prints above forecast",
        "below_forecast": "prints below forecast",
        "in_line": "prints in line with forecast",
    }
    return f"Wrong if: the result {labels[str(inv.result)]}."


def _ttl(ctx: ProposalContext) -> timedelta:
    minutes = ctx.cfg.ttl_minutes_t24 if ctx.slot == "event_24h" else ctx.cfg.ttl_minutes_t2
    return timedelta(minutes=minutes)


def _leverage(
    price: Decimal, stop_distance: Decimal, body_cap: Decimal, cfg: AgentConfig
) -> Decimal:
    liq_cap = price / (cfg.liq_stop_multiple * stop_distance)
    lev = min(body_cap, cfg.max_leverage_ceiling, liq_cap)
    return lev.quantize(Decimal("0.1"), rounding=ROUND_DOWN)


def evaluate(proposal: AgentProposal, ctx: ProposalContext, gate: RiskGate) -> Decision:
    if proposal.kind == "nothing":
        return Noop()
    assert proposal.instrument and proposal.side and proposal.stop_distance
    assert proposal.invalidation is not None
    symbol, side, stop_distance = proposal.instrument, proposal.side, proposal.stop_distance
    cfg, m = ctx.cfg, ctx.mandate

    # 1. The mandate must be signed and in date.
    if m is None or m.status == "draft":
        return _reject("mandate_unsigned", "Blocked: the mandate is not signed yet.")
    if not mandate_rules.is_active(m, ctx.now):
        return _reject(
            "mandate_expired", "Blocked: the mandate has ended. Your stops are still in place."
        )
    body = m.body

    # 2. Inside the mandate.
    if ctx.event is not None and ctx.event.kind not in body.event_types:
        return _reject(
            "event_type_not_chosen",
            f"Blocked: {ctx.event.kind} is not one of the events you chose.",
        )
    if symbol not in body.instruments:
        return _reject("not_in_mandate", f"Blocked: {name_of(symbol)} is not in your mandate.")

    tick = ctx.prices.get(symbol)
    spec = ctx.specs.get(symbol)
    if tick is None or spec is None:
        return _reject("stale_price", "Blocked: no live price for this instrument.")

    # 3. Ownership and hedge semantics.
    owner = ctx.account.instrument_owner(ctx.user_id, symbol)
    held = next((p for p in ctx.positions if p.instrument == symbol), None)
    reduce_only = False
    confirm_only = False
    close_cap: int | None = None
    if proposal.kind == "hedge":
        if held is not None:
            if side == held.side:
                return _reject("would_not_reduce", "Blocked: a hedge has to be on the other side.")
            reduce_only = True
            close_cap = held.size
            confirm_only = owner != "agent"
        elif owner in ("manual", "strategy_run"):
            return _reject(
                "instrument_owned", f"Blocked: {name_of(symbol)} is used by another strategy."
            )
        elif not ctx.positions:
            return _reject("nothing_to_hedge", "Blocked: there is no open position to hedge.")
    else:  # trade
        if owner in ("manual", "strategy_run"):
            return _reject(
                "instrument_owned", f"Blocked: {name_of(symbol)} is used by another strategy."
            )
        if held is not None:
            return _reject(
                "already_positioned", f"Blocked: you already have {name_of(symbol)} open."
            )

    # 4. Fail closed (rule 11) and the US market (new entries only).
    age = (ctx.now - tick.ts).total_seconds()
    if not reduce_only and age > cfg.stale_price_seconds:
        return _reject("stale_price", f"Blocked: the price is {int(age)} s old.")
    if not reduce_only and symbol in cfg.us_gated_instruments and not ctx.us_market_open:
        return _reject(
            "us_market_shut", "Blocked: the US market is shut. Price can jump at the next open."
        )

    # 5. A stop of a sane size, and an invalidation that has not already fired.
    price = tick.price
    stop_pct = stop_distance / price
    if not (cfg.min_stop_pct <= stop_pct <= cfg.max_stop_pct):
        return _reject("stop_out_of_range", "Blocked: the stop is too tight or too wide to trust.")
    inv = proposal.invalidation
    if inv.kind == "price_cross":
        assert inv.level is not None
        ok = (inv.direction == "below" and inv.level < price and side == "long") or (
            inv.direction == "above" and inv.level > price and side == "short"
        )
        if not ok:
            return _reject(
                "invalidation_invalid", "Blocked: the 'wrong if' condition does not fit this trade."
            )

    # 6. Size, from the mandate and the stop. Code only.
    loss_budget_paise = bps_of(body.budget_paise, body.loss_per_trade_bps)  # type: ignore[arg-type]
    loss_per_contract = stop_distance * spec.rupees_per_unit  # rupees
    size = int(
        (Decimal(loss_budget_paise) / 100 / loss_per_contract).to_integral_value(ROUND_FLOOR)
    )
    if close_cap is not None:
        size = min(size, close_cap)
    while (
        size >= spec.min_size and loss_paise_round_up(loss_per_contract * size) > loss_budget_paise
    ):
        size -= 1
    if size < spec.min_size:
        return _reject(
            "below_min_size", "Blocked: the stop is too wide for your loss limit on this trade."
        )
    max_loss_paise = int(loss_paise_round_up(loss_per_contract * size))

    leverage = _leverage(price, stop_distance, mandate_rules.effective_leverage_cap(body, cfg), cfg)
    if leverage < 1:
        return _reject(
            "stop_too_wide", "Blocked: the stop is too wide to keep the forced-close price safe."
        )
    notional_rupees = price * spec.rupees_per_unit * size
    margin_paise = 0 if reduce_only else int(loss_paise_round_up(notional_rupees / leverage))

    # 7. Mandate limits.
    blocks = mandate_rules.usage_blocks(
        body, ctx.usage, new_margin_paise=margin_paise, now=ctx.now, reduce_only=reduce_only
    )
    if blocks:
        return _reject(blocks[0].code, blocks[0].sentence)

    target_gain_paise: int | None = None
    target_price: Decimal | None = None
    if proposal.target_distance is not None:
        raw = proposal.target_distance * spec.rupees_per_unit * size * 100
        target_gain_paise = int(raw.to_integral_value(ROUND_FLOOR))
        target_price = (
            price + proposal.target_distance if side == "long" else price - proposal.target_distance
        )
    funding_paise: int | None = None
    if spec.funding_rate_per_interval is not None:
        per_day = (
            notional_rupees
            * abs(spec.funding_rate_per_interval)
            * Decimal(24)
            / spec.funding_interval_hours
        )
        funding_paise = int(loss_paise_round_up(per_day))
    stop_price = price - stop_distance if side == "long" else price + stop_distance

    auto_ok = (
        ctx.approval_state == "automatic" and body.approval == "automatic" and not confirm_only
    )
    approval_mode = "automatic" if auto_ok else "confirm_each"
    row: dict[str, Any] = {
        "user_id": ctx.user_id,
        "source_kind": "agent",
        "source_ref_id": ctx.run_id,
        "owner_kind": "agent",
        "owner_id": ctx.agent_id,
        "env": "paper",
        "instrument": symbol,
        "side": side,
        "status": "proposed",
        "max_loss_paise": max_loss_paise,
        "target_gain_paise": target_gain_paise,
        "funding_per_day_paise": funding_paise,
        "expires_at": ctx.now + _ttl(ctx),
        "invalidation": inv.model_dump(mode="json", exclude_none=True),
        "body": {
            "kind": proposal.kind,
            "thesis": proposal.thesis,
            "case_for": proposal.case_for,
            "case_against": proposal.case_against,
            "wrong_if": wrong_if_sentence(proposal),
            "size": size,
            "leverage": str(leverage),
            "margin_paise": margin_paise,
            "reference_price": str(price),
            "stop_price": str(stop_price),
            "target_price": None if target_price is None else str(target_price),
            "reprice_if_moved_over": str(stop_distance * cfg.reprice_fraction),
            "reduce_only": reduce_only,
            "confirm_only": confirm_only,
            "approval_mode": approval_mode,
            "ai_filled": list(AI_FILLED),
            "mandate_id": m.id,
            "mandate_version": m.version,
        },
    }

    # 8. The risk engine, injected. A block is one plain sentence, logged by the caller.
    decision = gate.check(row, "card_build")
    if not decision.allowed:
        return _reject("risk_blocked", decision.sentence or "Blocked by the risk checks.")
    return Accepted(row=row, confirm_only=not auto_ok)


def build_close_row(position: Position, ctx: ProposalContext, why: str) -> dict[str, Any]:
    """A full reduce-only close, built by code when an invalidation fires after a fill.

    Stop and target stay in place until it is approved. Agent-owned positions in
    automatic mode may close without a slide because it only cuts risk; anything
    else is a confirm card.
    """
    price = ctx.prices[position.instrument].price
    loss_per_contract = position.stop_distance * position.rupees_per_unit
    max_loss = max(100, int(loss_paise_round_up(loss_per_contract * position.size)))
    other = "short" if position.side == "long" else "long"
    owned = position.owner_kind == "agent"
    auto_ok = owned and ctx.approval_state == "automatic"
    return {
        "user_id": ctx.user_id,
        "source_kind": "agent",
        "source_ref_id": ctx.run_id,
        "owner_kind": "agent",
        "owner_id": ctx.agent_id,
        "env": "paper",
        "instrument": position.instrument,
        "side": other,
        "status": "proposed",
        "max_loss_paise": max_loss,
        "target_gain_paise": None,
        "funding_per_day_paise": None,
        "expires_at": ctx.now + timedelta(minutes=ctx.cfg.ttl_minutes_t2),
        "invalidation": {},
        "body": {
            "kind": "close",
            "wrong_if": why,
            "size": position.size,
            "reduce_only": True,
            "confirm_only": not auto_ok,
            "approval_mode": "automatic" if auto_ok else "confirm_each",
            "reference_price": str(price),
            "ai_filled": [],
        },
    }
