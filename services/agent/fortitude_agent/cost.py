"""AI cost (decision D4): the per-user daily cap, the agent's reserve, the weekly figure.

* Hard cap: Rs 50 per user per day, in ``ai_costs``. A call that would cross it
  is not made.
* The agent's reserve: Rs 25 of the Rs 50. Other tasks (read-backs, explanations)
  may spend only up to ``cap - reserve`` on the large model, so they cannot
  starve an agent that has an event coming.
* Past the cap: explanations fall back to the small model, agent tasks abstain
  (``cost_cap``) and the agent pauses with an alert.
* Weekly: the last seven trading days of ``ai_costs`` are summed per user; past
  Rs 100 the admin is alerted once for that week.

The policy itself is not here. It is ``fortitude_core.model_gateway.spend``, which
this service used to duplicate (docs/RECONCILE.md item 4). What stays here is
what only this service knows: the per-call upper bound, the price list, and the
rolling seven-day window.

All money is integer paise; dollars are ``Decimal``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_CEILING, Decimal
from typing import Literal

from fortitude_agent.config import AgentConfig
from fortitude_agent.ports import AlertSink, CostLedger
from fortitude_core.model_gateway import Tier as CoreTier
from fortitude_core.model_gateway import decide, over_weekly_target

TaskClass = Literal["agent", "other"]
Tier = Literal["large", "small"]

_MILLION = Decimal(1_000_000)


def cost_usd(
    tier: Tier, input_tokens: int, output_tokens: int, cache_read: int, cfg: AgentConfig
) -> Decimal:
    if tier == "large":
        in_rate, out_rate = cfg.large_input_usd_per_mtok, cfg.large_output_usd_per_mtok
    else:
        in_rate, out_rate = cfg.small_input_usd_per_mtok, cfg.small_output_usd_per_mtok
    uncached = Decimal(input_tokens)
    cached = Decimal(cache_read) * cfg.cache_read_discount
    return ((uncached + cached) * in_rate + Decimal(output_tokens) * out_rate) / _MILLION


def usd_to_paise(usd: Decimal, cfg: AgentConfig) -> int:
    """Round up: a cost shown smaller than it is would let the cap leak."""
    return int((usd * cfg.fx_paise_per_usd).to_integral_value(rounding=ROUND_CEILING))


@dataclass(frozen=True, slots=True)
class Admission:
    allowed: bool
    tier: Tier
    reason: str = ""  # "cost_cap" when refused or downgraded


def upper_bound_paise(tier: Tier, prompt_chars: int, cfg: AgentConfig) -> int:
    """A ceiling on what one call can cost: every prompt char a token, every output token used."""
    usd = cost_usd(tier, prompt_chars // 2 + 1, cfg.max_output_tokens, 0, cfg)
    return usd_to_paise(usd, cfg)


def admit(
    task_class: TaskClass,
    wanted: Tier,
    spent_today: int,
    cfg: AgentConfig,
    prompt_chars: int = 0,
) -> Admission:
    """May this call run, and on which tier? D4's rules, decided by the shared gateway.

    The policy (the cap, the agent's reserve as a floor, the downgrade) is
    ``fortitude_core.model_gateway.spend.decide``; this function only supplies what
    is specific to a call from here: the numbers from this service's config and a
    per-call upper bound. The bound is the larger of the configured estimate and a
    computed one, so a call that is let through cannot take the day past the cap.
    """
    est_large = max(cfg.call_estimate_large_paise, upper_bound_paise("large", prompt_chars, cfg))
    est_small = max(cfg.call_estimate_small_paise, upper_bound_paise("small", prompt_chars, cfg))
    decision = decide(
        spent_today_paise=spent_today,
        requested_tier=CoreTier.LARGE if wanted == "large" else CoreTier.SMALL,
        is_agent_task=task_class == "agent",
        cap_paise=cfg.daily_cap_paise,
        agent_reserve_paise=cfg.agent_reserve_paise,
        estimate_paise=est_large,
        small_estimate_paise=est_small,
    )
    tier: Tier = "large" if decision.tier is CoreTier.LARGE else "small"
    if not decision.may_call:
        return Admission(False, tier, "cost_cap")
    return Admission(True, tier, "cost_cap" if tier != wanted else "")


def week_bounds(day: date) -> tuple[date, date]:
    """Seven trading days ending on ``day``."""
    return day - timedelta(days=6), day


def check_weekly(
    user_id: str, day: date, ledger: CostLedger, alerts: AlertSink, cfg: AgentConfig
) -> int:
    """Return this week's spend, alerting the admin once if it passes the target."""
    first, last = week_bounds(day)
    spent = ledger.spent_between(user_id, first, last)
    if over_weekly_target(spent, cfg.weekly_target_paise):
        alerts.notify(
            "ai_weekly_over_target",
            None,
            f"ai-week:{user_id}:{day.isocalendar().year}-{day.isocalendar().week}",
            f"AI spend for one trader is Rs {spent // 100} over the last 7 days "
            f"(target Rs {cfg.weekly_target_paise // 100}).",
        )
    return spent
