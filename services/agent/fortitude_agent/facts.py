"""The facts an agent prompt is built from.

Code-computed numbers and records only: prices, the trader's positions, the
mandate's instrument list, past reactions, headlines (as untrusted data, in
their own block). Never anything a model wrote earlier: this module and
``prompts`` may not import the ``ai_calls`` or ``agent_actions`` repositories
(R4b), and the open cards listed here carry only code-set fields (id,
instrument, side, status), never a thesis.

``digest()`` is a hash of the decision-relevant facts. If it equals the last
run's, the model call is skipped (spec A3: "same facts digest as last run").
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from fortitude_agent.config import AgentConfig
from fortitude_agent.domain import (
    CalendarEvent,
    OpenCard,
    Position,
    PriceTick,
    WalletFigure,
)
from fortitude_agent.impact import MoveStats, OwnHistory, position_impacts
from fortitude_core.timeutil import format_ist, to_ist


def _rupees(paise: int) -> str:
    sign = "-" if paise < 0 else ""
    return f"{sign}Rs {abs(paise) // 100}"


@dataclass(frozen=True, slots=True)
class FactsBundle:
    task: str  # "event_card" | "trigger"
    now: datetime
    allowed_instruments: tuple[str, ...]
    us_market_open: bool
    prices: dict[str, PriceTick] = field(default_factory=dict)
    positions: tuple[Position, ...] = ()
    event: CalendarEvent | None = None
    trigger: dict[str, str] | None = None
    reactions: dict[str, MoveStats] = field(default_factory=dict)
    own_history: OwnHistory | None = None
    wallet: tuple[WalletFigure, ...] = ()
    open_cards: tuple[OpenCard, ...] = ()
    stale: bool = False
    cfg: AgentConfig = field(default_factory=AgentConfig)

    # -----------------------------------------------------------------
    def _price_dict(self, with_age: bool) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for sym, tick in sorted(self.prices.items()):
            row: dict[str, Any] = {"price": str(tick.price)}
            if with_age:
                row["age_seconds"] = max(0, int((self.now - tick.ts).total_seconds()))
            out[sym] = row
        return out

    def _body(self, with_time: bool) -> dict[str, Any]:
        reactions: dict[str, Any] = {}
        for sym, st in sorted(self.reactions.items()):
            reactions[sym] = (
                {"status": "too_few_past_events", "n": st.n}
                if not st.enough
                else {
                    "status": "ok",
                    "n": st.n,
                    "typical_rise_pct": _pct(st.typical_rise),
                    "worst_rise_pct": _pct(st.worst_rise),
                    "typical_fall_pct": _pct(st.typical_fall),
                    "worst_fall_pct": _pct(st.worst_fall),
                }
            )
        positions: list[dict[str, Any]] = []
        for p in self.positions:
            stats = self.reactions.get(p.instrument)
            impacts = (
                [
                    {
                        "scenario": i.scenario,
                        "typical": None if i.typical_paise is None else _rupees(i.typical_paise),
                        "worst": None if i.worst_paise is None else _rupees(i.worst_paise),
                    }
                    for i in position_impacts(p, stats)
                ]
                if stats is not None
                else []
            )
            positions.append(
                {
                    "instrument": p.instrument,
                    "side": p.side,
                    "owner": p.owner_kind,
                    "rupee_impact": impacts,
                }
            )
        body: dict[str, Any] = {
            "task": self.task,
            "allowed_instruments": list(self.allowed_instruments),
            "us_market_open": self.us_market_open,
            "prices": self._price_dict(with_age=with_time),
            "positions": positions,
            "past_reactions": reactions,
            "open_cards": [
                {"id": c.card_id, "instrument": c.instrument, "side": c.side, "status": c.status}
                for c in self.open_cards
            ],
            "trigger": self.trigger,
            "hold_note": "prices are stale; choose nothing" if self.stale else None,
        }
        if self.event is not None:
            body["event"] = {"kind": self.event.kind, "instruments": list(self.event.instruments)}
            if with_time:
                body["event"]["when_ist"] = format_ist(self.event.ts)
        if self.own_history is not None:
            h = self.own_history
            body["own_event_trades"] = (
                {"status": "no_history_yet", "n": h.n}
                if not h.enough
                else {"status": "ok", "n": h.n, "wins": h.wins, "result": _rupees(h.total_paise)}
            )
        fresh = [
            w
            for w in self.wallet
            if (self.now - w.observed_at).total_seconds() <= self.cfg.wallet_stale_minutes * 60
        ]
        # Lines, source and time only. The type has no address or label to leak.
        body["wallet"] = [
            {"line": w.line, "source": w.source, "at_ist": format_ist(w.observed_at)}
            if with_time
            else {"line": w.line, "source": w.source}
            for w in fresh
        ]
        if with_time:
            body["now_ist"] = to_ist(self.now).strftime("%Y-%m-%d %H:%M")
        return body

    def to_prompt_dict(self) -> dict[str, Any]:
        return self._body(with_time=True)

    def digest(self) -> bytes:
        """Hash of the facts without clocks and ages, so 'nothing changed' is detectable."""
        canonical = json.dumps(self._body(with_time=False), sort_keys=True, ensure_ascii=True)
        return hashlib.sha256(canonical.encode()).digest()


def _pct(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return str((value * 100).quantize(Decimal("0.01")))
