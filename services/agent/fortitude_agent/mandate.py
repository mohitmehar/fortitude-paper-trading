"""The mandate: versions, signing, widening, expiry (A2).

Only he can widen it, and only in the app. Nothing in this module can be called
by the agent loop to change a mandate: the loop imports ``is_active`` and
``usage_blocks`` only, and ``test_agent_cannot_change_mandate`` pins that.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal

from fortitude_agent.config import AgentConfig
from fortitude_agent.schemas import MandateBody

MandateStatus = Literal["draft", "signed", "superseded", "expired", "breached"]


class SigningRefused(Exception):
    """Signing was attempted from somewhere that cannot sign."""

    def __init__(self, sentence: str) -> None:
        super().__init__(sentence)
        self.sentence = sentence


@dataclass(frozen=True, slots=True)
class MandateRecord:
    id: str
    user_id: str
    agent_id: str
    version: int
    body: MandateBody
    status: MandateStatus = "draft"
    signed_at: datetime | None = None
    signed_via: Literal["app_tap"] | None = None
    supersedes_id: str | None = None
    expires_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class SigningContext:
    """Where a signature is coming from. Only an app session with a slide counts."""

    channel: str  # "app", "push", "chat", ...
    authenticated_app_session: bool
    slide_confirmed: bool


def widened_fields(old: MandateBody, new: MandateBody) -> list[str]:
    """Names of the fields ``new`` makes looser than ``old``. Empty means narrowing only."""
    out: list[str] = []
    if set(new.instruments) - set(old.instruments):
        out.append("instruments")
    if set(new.event_types) - set(old.event_types):
        out.append("event_types")
    for name in (
        "budget_paise",
        "loss_per_trade_bps",
        "daily_loss_bps",
        "total_loss_bps",
        "max_leverage",
        "max_open_positions",
        "max_trades_per_day",
    ):
        if getattr(new, name) > getattr(old, name):
            out.append(name)
    if old.approval == "confirm_each" and new.approval == "automatic":
        out.append("approval")
    return out


def sign(
    draft: MandateRecord, ctx: SigningContext, now: datetime, cfg: AgentConfig
) -> MandateRecord:
    """Turn a draft into a signed version, valid for 14 days.

    Refused from push, chat or any session that is not an authenticated app
    session with a confirmed slide.
    """
    if ctx.channel != "app" or not ctx.authenticated_app_session:
        raise SigningRefused("Open the app to sign.")
    if not ctx.slide_confirmed:
        raise SigningRefused("Slide to confirm in the app.")
    if draft.status != "draft":
        raise SigningRefused("Only a draft can be signed.")
    return replace(
        draft,
        status="signed",
        signed_at=now,
        signed_via="app_tap",
        expires_at=now + timedelta(days=cfg.mandate_days),
    )


def propose_change(
    current: MandateRecord, new_body: MandateBody, new_id: str
) -> tuple[MandateRecord, list[str]]:
    """He edits a signed mandate. Returns the new version and the widened fields.

    A change that only narrows takes effect at once as a new signed version
    (it can only make the agent safer), keeping the old expiry. A change that
    widens is a draft: the old version stays in force until it is signed.
    """
    widened = widened_fields(current.body, new_body)
    if not widened:
        return (
            replace(
                current,
                id=new_id,
                version=current.version + 1,
                body=new_body,
                supersedes_id=current.id,
            ),
            [],
        )
    return (
        MandateRecord(
            id=new_id,
            user_id=current.user_id,
            agent_id=current.agent_id,
            version=current.version + 1,
            body=new_body,
            status="draft",
            supersedes_id=current.id,
        ),
        widened,
    )


def supersede(old: MandateRecord) -> MandateRecord:
    return replace(old, status="superseded")


def is_active(m: MandateRecord | None, now: datetime) -> bool:
    """Signed and not yet expired. A draft never counts, however recent."""
    return (
        m is not None
        and m.status == "signed"
        and m.expires_at is not None
        and m.signed_at is not None
        and now < m.expires_at
    )


def needs_renewal_notice(m: MandateRecord, now: datetime, cfg: AgentConfig) -> bool:
    return (
        is_active(m, now)
        and m.expires_at is not None
        and m.expires_at - now <= timedelta(days=cfg.renew_notice_days)
    )


@dataclass(frozen=True, slots=True)
class MandateUsage:
    """What the agent has already used, all computed by code from fills and cards."""

    open_positions: int
    trades_today: int
    margin_in_use_paise: int
    realised_loss_today_paise: int  # positive number = loss
    realised_loss_total_paise: int
    paused_until: datetime | None = None


@dataclass(frozen=True, slots=True)
class Block:
    code: str
    sentence: str


def usage_blocks(
    body: MandateBody,
    usage: MandateUsage,
    *,
    new_margin_paise: int,
    now: datetime,
    reduce_only: bool,
) -> list[Block]:
    """Mandate limits that a *new* proposal would break. Reduce-only is never blocked by size."""
    blocks: list[Block] = []
    if usage.paused_until is not None and now < usage.paused_until:
        blocks.append(Block("agent_paused", "Blocked: the agent is paused."))
    total_cap = body.budget_paise * body.total_loss_bps // 10_000
    if usage.realised_loss_total_paise >= total_cap:
        blocks.append(
            Block("total_loss_hit", "Blocked: the total loss limit in your mandate is hit.")
        )
    day_cap = body.budget_paise * body.daily_loss_bps // 10_000
    if usage.realised_loss_today_paise >= day_cap:
        blocks.append(
            Block("daily_loss_hit", "Blocked: today's loss limit is hit; paused until 05:30 IST.")
        )
    if reduce_only:
        return blocks
    if usage.open_positions >= body.max_open_positions:
        blocks.append(
            Block("max_positions", "Blocked: your mandate allows no more open positions.")
        )
    if usage.trades_today >= body.max_trades_per_day:
        blocks.append(Block("max_trades_day", "Blocked: your mandate's trades for today are used."))
    if usage.margin_in_use_paise + new_margin_paise > body.budget_paise:
        blocks.append(Block("over_budget", "Blocked: this would go over your mandate budget."))
    return blocks


def effective_leverage_cap(body: MandateBody, cfg: AgentConfig) -> Decimal:
    return min(body.max_leverage, cfg.max_leverage_ceiling)
