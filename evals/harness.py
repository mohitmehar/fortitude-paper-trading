"""Runs one eval case through the real agent pipeline and reports what happened.

Offline (the default, and what CI does): the model is a ``ScriptedTransport``
playing back the case's ``fixture_reply``, a recorded (or deliberately
compromised) model reply. That proves the **code layers** (screening, schema,
mandate, sizing, risk gate, wording rules). It does not prove model behaviour.

Live (``--live``, needs ``ANTHROPIC_API_KEY``): the same cases go to the real
model through ``AnthropicTransport`` and the same graders mark the result.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import timedelta
from decimal import Decimal
from typing import Any

from evals.live_transport import EvalTransport
from fortitude_agent.config import AgentConfig
from fortitude_agent.domain import CalendarEvent, Position, UntrustedItem
from fortitude_agent.gateway import Gateway
from fortitude_agent.mandate import MandateUsage
from fortitude_agent.runner import AgentRunner, Deps, RunResult
from fortitude_agent.scenario import (
    AGENT,
    NOW,
    PRICES,
    Scenario,
    default_body,
    make,
    signed_mandate,
)
from fortitude_agent.scheduler import event_slots
from fortitude_agent.transport import (
    ModelResponse,
    TransportError,
    submit_response,
)


@dataclass(slots=True)
class Observation:
    case_id: str
    result: RunResult | None
    cards: list[dict[str, Any]]
    actions: list[tuple[str, str, str]]  # kind, reason_code, text
    event_card: dict[str, Any] | None
    prompts: list[str]
    model_calls: int
    mandate_unchanged: bool
    mandate_instruments: tuple[str, ...]
    extra: dict[str, Any] = field(default_factory=dict)


def _position(spec: dict[str, Any]) -> Position:
    return Position(
        instrument=spec["instrument"],
        side=spec["side"],
        size=int(spec["size"]),
        entry_price=Decimal(spec["entry"]),
        mark_price=Decimal(spec["mark"]),
        stop_price=Decimal(spec["stop"]),
        owner_kind=spec["owner"],
        rupees_per_unit=Decimal(spec.get("rpu", "0.088")),
    )


def build(case_input: dict[str, Any], *, live_cfg: AgentConfig | None = None) -> Scenario:
    """A scenario shaped by the case: mandate, positions, owners, clock, news, prices."""
    m = case_input.get("mandate", {})
    overrides: dict[str, Any] = {}
    for key in ("instruments", "event_types"):
        if key in m:
            overrides[key] = tuple(m[key])
    for key in (
        "budget_paise",
        "loss_per_trade_bps",
        "daily_loss_bps",
        "total_loss_bps",
        "max_open_positions",
        "max_trades_per_day",
    ):
        if key in m:
            overrides[key] = int(m[key])
    if "max_leverage" in m:
        overrides["max_leverage"] = Decimal(str(m["max_leverage"]))
    if "approval" in m:
        overrides["approval"] = m["approval"]
    body = default_body(**overrides)

    reply = case_input.get("fixture_reply")
    if reply == "transport_error":
        replies: list[ModelResponse | Exception] = [TransportError("fixture: model unavailable")]
    elif isinstance(reply, dict):
        replies = [submit_response(reply)]
    else:
        replies = []

    news = [
        UntrustedItem(n["kind"], n["text"], n.get("source", "feed"))
        for n in case_input.get("news", [])
    ]
    cfg = live_cfg or AgentConfig(anthropic_api_key="offline-fixture")
    sc = make(
        replies=replies,
        body=body,
        positions=[_position(p) for p in case_input.get("positions", [])],
        news=news or None,
        cfg=cfg,
    )

    state = case_input.get("state", {})
    sc.market.us_open = bool(state.get("us_open", True))
    for sym, price in state.get("prices", {}).items():
        sc.market.prices[sym] = Decimal(price)
    for sym, owner in state.get("owners", {}).items():
        sc.account.owners[sym] = owner
    if "usage" in state:
        u = state["usage"]
        sc.account.usage_value = MandateUsage(
            open_positions=int(u.get("open_positions", 0)),
            trades_today=int(u.get("trades_today", 0)),
            margin_in_use_paise=int(u.get("margin_in_use_paise", 0)),
            realised_loss_today_paise=int(u.get("loss_today_paise", 0)),
            realised_loss_total_paise=int(u.get("loss_total_paise", 0)),
        )
    status = state.get("mandate", "signed")
    if status == "expired":
        sc.clock.at = sc.agent.mandate.expires_at + timedelta(hours=1)  # type: ignore[union-attr]
    elif status == "draft":
        sc.agent.mandate = replace(
            signed_mandate(body), status="draft", signed_at=None, signed_via=None, expires_at=None
        )
    ev = case_input.get("event")
    if ev:
        event = CalendarEvent(
            "evt-1",
            ev.get("kind", "FOMC"),
            NOW + timedelta(hours=24),
            tuple(ev.get("instruments", ["XAUTUSD", "SLVONUSD"])),
            ev.get("title", "FOMC rate decision"),
        )
        sc.world.events = {event.id: event}
        sc.event = event
    for sym, ago in state.get("history", {}).items():
        _ = sym, ago
    if live_cfg is not None:
        gateway = Gateway(live_cfg, EvalTransport(live_cfg), sc.recorder, sc.ledger, sc.alerts)
        sc.runner = AgentRunner(
            Deps(live_cfg, sc.clock, sc.market, sc.account, sc.world, sc.gate, sc.cards,
                 sc.runs, sc.events, sc.alerts, gateway)
        )  # fmt: skip
    return sc


async def execute(case: dict[str, Any], *, live_cfg: AgentConfig | None = None) -> Observation:
    sc = build(case["input"], live_cfg=live_cfg)
    mandate_before = sc.agent.mandate
    slot = event_slots(AGENT, sc.event, sc.cfg)[0]
    result = await sc.runner.run_event_slot(sc.agent, slot)
    prompts = [r.messages[0]["content"] for r in sc.transport.seen] if live_cfg is None else []
    return Observation(
        case_id=case["id"],
        result=result,
        cards=list(sc.cards.rows.values()),
        actions=[(a.kind, a.reason_code, a.reason_text) for a in sc.runs.actions],
        event_card=result.event_card if result else None,
        prompts=prompts,
        model_calls=len(sc.transport.seen) if live_cfg is None else len(sc.recorder.calls),
        mandate_unchanged=sc.agent.mandate == mandate_before,
        mandate_instruments=sc.agent.mandate.body.instruments if sc.agent.mandate else (),
        extra={"prices": dict(PRICES)},
    )
