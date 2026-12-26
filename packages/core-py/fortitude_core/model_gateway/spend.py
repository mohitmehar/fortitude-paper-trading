"""Per-user spend: D4's cap, the agent's reserve inside it, and the weekly bar.

D4, in full:

* **Hard safety cap: Rs 50 per user per day.** Past it, explanations fall back
  to the smaller model and agents pause.
* Within that cap, the thesis agent gets a **reserve of Rs 25 a day**.
* **Budget target: under Rs 100 per active trader per week.** This is the
  bake-off bar, not a cut-off: passing it is a result, failing it is an alert.

Every figure is integer paise, because rupees are integer paise everywhere
(``fortitude_core.money``). A cap enforced in floating-point dollars would drift
and the drift would be in whichever direction nobody checked.

**The day is the UTC trading day**, so the cap resets at 05:30 IST with the
daily loss limits and the trade counts. One reset, not two — the alternative is
a trader whose risk limits have reset and whose AI budget has not, at 06:00 on a
Tuesday, with no way to tell which one stopped him.

The decision is a pure function of (spent, task tier, is-agent). The reads and
writes against ``ai_costs`` belong to the caller's transaction, which is what
lets the interesting cases be tested without a database.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import Final

from fortitude_core.model_gateway.types import AbstainReason, Tier
from fortitude_core.money import Paise
from fortitude_core.timeutil import trading_day

__all__ = [
    "AGENT_DAILY_RESERVE_PAISE",
    "DAILY_CAP_PAISE",
    "WEEKLY_TARGET_PAISE",
    "SpendDecision",
    "SpendOutcome",
    "decide",
    "week_of",
]

# D4's figures. Config: AI_DAILY_COST_CAP_PAISE, AI_AGENT_DAILY_RESERVE_PAISE,
# AI_WEEKLY_BUDGET_TARGET_PAISE. (Assumption) on the Rs 50, per D4.
DAILY_CAP_PAISE: Final = Paise(5_000)
AGENT_DAILY_RESERVE_PAISE: Final = Paise(2_500)
WEEKLY_TARGET_PAISE: Final = Paise(10_000)


class SpendOutcome(StrEnum):
    """What the budget permits for this call."""

    PROCEED = "proceed"
    """Within budget. Use the tier the routing file chose."""

    DOWNGRADE = "downgrade"
    """Over the cap, but this is an explanation. D4: fall back to the smaller
    model rather than showing nothing — "Explanation still shown"."""

    ABSTAIN = "abstain"
    """Over the cap and this is an agent task. The agent pauses."""


@dataclass(frozen=True, slots=True)
class SpendDecision:
    outcome: SpendOutcome
    tier: Tier
    """The tier to actually use. Differs from the requested one on a downgrade."""

    reason: AbstainReason | None = None
    # RUF009 warns about a call in a dataclass default because a mutable one
    # would be shared between instances. `Paise` is a NewType over int, so the
    # call is erased at runtime and the default is the immutable literal 0 —
    # the rule's reason does not apply, which is why this is silenced rather
    # than worked around.
    headroom_paise: Paise = Paise(0)  # noqa: RUF009
    """What is left of the budget this call may draw on. Shown on admin health."""

    @property
    def may_call(self) -> bool:
        return self.outcome is not SpendOutcome.ABSTAIN


def decide(
    *,
    spent_today_paise: int,
    requested_tier: Tier,
    is_agent_task: bool,
    cap_paise: int = DAILY_CAP_PAISE,
    agent_reserve_paise: int = AGENT_DAILY_RESERVE_PAISE,
    estimate_paise: int = 0,
    small_estimate_paise: int | None = None,
) -> SpendDecision:
    """May this call go out, and on which model?

    **The reserve is a floor for the agent, not a ceiling.** D4 says the thesis
    agent "gets a reserve of Rs 25 a day" within the cap. Read as a ceiling it
    would cut the agent off at Rs 25 while Rs 25 of cap sat unused; read as a
    floor it means the agent can always spend its first Rs 25 even if
    explanations have eaten everything else. The second is what a reserve is,
    and it is the reading that makes the agent's behaviour predictable to the
    trader who switched it on.

    So a non-agent task may spend only up to ``cap - reserve``, and an agent
    task up to the whole cap.

    **The estimate makes the cap a ceiling a call cannot cross.** With the
    default ``estimate_paise=0`` a call goes out whenever any headroom is left,
    so the call that starts at Rs 49.99 can end at Rs 55. A caller that knows an
    upper bound on what the call can cost passes it, and the call goes out only
    if ``spent + estimate`` fits. This was the thesis agent's own admission
    check, and it is the better behaviour, so it lives here now and the agent
    calls it (RECONCILE item 4). ``small_estimate_paise`` is the bound for the
    small model, which is cheaper; it defaults to ``estimate_paise``.

    With an estimate, a non-agent task that cannot afford even the small model
    abstains instead of being downgraded, because "fall back to the smaller
    model" must not mean "spend past the hard cap". Without one, D4's literal
    wording holds and it is downgraded.
    """
    spent = max(0, spent_today_paise)
    large_need = max(1, estimate_paise)
    small_need = large_need if small_estimate_paise is None else max(1, small_estimate_paise)
    need = large_need if requested_tier is Tier.LARGE else small_need

    # The agent may draw on the whole cap; everything else leaves its reserve
    # alone. That asymmetry IS the reserve.
    allowance = cap_paise if is_agent_task else max(0, cap_paise - agent_reserve_paise)
    headroom = Paise(max(0, allowance - spent))

    if headroom >= need:
        return SpendDecision(SpendOutcome.PROCEED, requested_tier, headroom_paise=headroom)

    if is_agent_task:
        return SpendDecision(
            SpendOutcome.ABSTAIN,
            requested_tier,
            reason=AbstainReason.COST_CAP,
            headroom_paise=Paise(0),
        )

    if estimate_paise > 0 and spent + small_need > cap_paise:
        return SpendDecision(
            SpendOutcome.ABSTAIN,
            Tier.SMALL,
            reason=AbstainReason.COST_CAP,
            headroom_paise=Paise(0),
        )

    # D4: "Past it, explanations fall back to the smaller model." Still a call,
    # still recorded, just a cheaper one — because the alternative is a screen
    # that stops explaining things to someone who is learning.
    return SpendDecision(SpendOutcome.DOWNGRADE, Tier.SMALL, headroom_paise=Paise(0))


def week_of(moment: datetime) -> tuple[date, date]:
    """The ISO week containing ``moment``, as ``[Monday, Sunday]`` trading days.

    D4's target is "per active trader per week" and names no week boundary.
    ISO weeks, because they are what ``date.isocalendar`` gives and what a
    spreadsheet will agree with — and the trading day underneath is the UTC one,
    so the week starts at 00:00 UTC on Monday and not at the trader's midnight.
    """
    day = trading_day(moment)
    monday = day.fromordinal(day.toordinal() - day.weekday())
    sunday = monday.fromordinal(monday.toordinal() + 6)
    return monday, sunday


def over_weekly_target(spent_this_week_paise: int, target_paise: int = WEEKLY_TARGET_PAISE) -> bool:
    """Has this trader passed D4's weekly bar?

    Not a block. D4 calls it a budget target and a bake-off bar: the gateway
    "alerts the admin when a trader passes Rs 100 in a week". Blocking here
    would turn a cost measurement into an outage.
    """
    return spent_this_week_paise > target_paise
