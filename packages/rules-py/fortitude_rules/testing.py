"""Builders for tests: a recorded model reply and a composer that plays it back."""

from __future__ import annotations

import json
from typing import Any

from fortitude_core.model_gateway import RecordingProvider, Tier
from fortitude_rules.composer import Composer, RulesConfig

__all__ = ["composer_for", "model_case", "model_reply"]


def model_case(
    inst: str | None = "gold",
    direction: str | None = "long",
    entry: list[dict[str, Any]] | None = None,
    *,
    label: str = "A rule",
    stop: str | None = None,
    target: str | None = None,
    time: int | None = None,
    hours: int | None = None,
    exit_: list[dict[str, Any]] | None = None,
    risk: int | None = None,
    risk_pct: str | None = None,
    assumed: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "label": label,
        "instrument": inst,
        "direction": direction,
        "entry": entry
        if entry is not None
        else [{"type": "price_change", "window_hours": 24, "op": "<=", "pct": "-2"}],
        "stop_pct": stop,
        "target_pct": target,
        "time_exit_days": time,
        **({"time_exit_hours": hours} if hours is not None else {}),
        "signal_exit": exit_,
        "risk_rupees": risk,
        "risk_pct_budget": risk_pct,
        "assumed": assumed or [],
    }


def model_reply(
    cases: list[dict[str, Any]] | None = None,
    *,
    unsupported: list[dict[str, Any]] | None = None,
    question: str | None = None,
) -> dict[str, Any]:
    return {
        "strategy_name": "Test rule",
        "question": question,
        "cases": cases or [],
        "unsupported": unsupported or [],
    }


def composer_for(*replies: object, **config: Any) -> tuple[Composer, RecordingProvider]:
    """A composer whose model answers from ``replies`` (dicts become JSON; strings stay raw)."""
    scripted = [r if isinstance(r, str | Exception) else json.dumps(r) for r in replies]
    provider = RecordingProvider(replies=list(scripted))
    cfg = RulesConfig(model_ids={Tier.SMALL: "small-x", Tier.LARGE: "large-x"}, **config)
    return Composer(user_id="u1", provider=provider, config=cfg), provider
