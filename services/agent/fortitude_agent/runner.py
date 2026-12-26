"""The agent loop: event slots and the 15-minute re-check.

Everything the model touches is wrapped by code on both sides. In: a facts
bundle computed by code and screened outside text. Out: a schema-validated
reply that ``proposals.evaluate`` turns into a card row, or into a one-sentence
rejection. This module has no route to the order engine: its only writers are
``CardStore.insert_proposed`` (status ``proposed``) and ``CardStore.withdraw``.

Reading this file top to bottom is the quickest way to see rule 3 hold:

* ``_facts`` builds the prompt input from ``MarketView``/``AccountView``/``WorldView``
  (code-computed) and never from ``RunStore`` output;
* the only model-written values to leave ``_decide`` are a validated
  ``AgentProposal`` / outcome words, both of which are checked again by code.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from fortitude_agent import invalidation as inv_rules
from fortitude_agent import mandate as mandate_rules
from fortitude_agent.approval import ApprovalState, effective
from fortitude_agent.config import AgentConfig
from fortitude_agent.domain import (
    CalendarEvent,
    OpenCard,
    Position,
    Slot,
    UntrustedItem,
)
from fortitude_agent.facts import FactsBundle
from fortitude_agent.gateway import Abstain, Gateway
from fortitude_agent.impact import own_history, position_impacts, summarise_moves
from fortitude_agent.mandate import MandateRecord
from fortitude_agent.ports import (
    AccountView,
    ActionRecord,
    AlertSink,
    CardStore,
    Clock,
    EventSink,
    MarketView,
    RiskGate,
    RunStore,
    WorldView,
)
from fortitude_agent.prompts import build_prompt
from fortitude_agent.proposals import (
    Accepted,
    Decision,
    ProposalContext,
    Rejected,
    build_close_row,
    evaluate,
    name_of,
)
from fortitude_agent.scheduler import (
    PlannedSlot,
    in_quiet_hours,
    is_outdated,
    recheck_key,
    show_at,
)
from fortitude_agent.schemas import AgentProposal, EventCardDecision, TriggerDecision
from fortitude_agent.screen import ScreenResult, screen
from fortitude_agent.tools import ToolRegistry
from fortitude_agent.triggers import Trigger, evaluate_triggers, may_call_model
from fortitude_agent.wording import check_outcome_text, check_proposal_text
from fortitude_core.timeutil import trading_day, trading_day_bounds


@dataclass(slots=True)
class AgentRecord:
    id: str
    user_id: str
    status: str  # paper | paused | stopped | expired
    mandate: MandateRecord | None
    approval: ApprovalState = field(default_factory=ApprovalState)


@dataclass(frozen=True, slots=True)
class RunResult:
    run_id: str
    outcome: str  # proposed | noop | abstained | error
    model_called: bool = False
    card_id: str | None = None
    reason_code: str = ""
    event_card: dict[str, Any] | None = None


@dataclass(slots=True)
class Deps:
    cfg: AgentConfig
    clock: Clock
    market: MarketView
    account: AccountView
    world: WorldView
    gate: RiskGate
    cards: CardStore
    runs: RunStore
    events: EventSink
    alerts: AlertSink
    gateway: Gateway
    tools: ToolRegistry | None = None


class AgentRunner:
    def __init__(self, deps: Deps) -> None:
        self._d = deps

    # ------------------------------------------------------------------
    # shared
    # ------------------------------------------------------------------
    def _blocked_reason(self, agent: AgentRecord, now: datetime) -> tuple[str, str] | None:
        if agent.approval.stopped or agent.status == "stopped":
            return "stopped", "Stopped. Your stops are still in place."
        if agent.status in ("paused", "expired"):
            return "agent_paused", "The agent is paused."
        m = agent.mandate
        if m is None or m.status == "draft":
            return "mandate_unsigned", "The mandate is not signed yet."
        if not mandate_rules.is_active(m, now):
            return "mandate_expired", "Mandate ended. Your stop is still in place."
        usage = self._d.account.usage(agent.id)
        blocks = mandate_rules.usage_blocks(
            m.body, usage, new_margin_paise=0, now=now, reduce_only=True
        )
        if blocks:
            return blocks[0].code, blocks[0].sentence
        return None

    def _note(self, agent: AgentRecord, run_id: str, code: str, text: str) -> None:
        self._d.runs.add_action(ActionRecord(agent.id, agent.user_id, run_id, "noop", code, text))

    def _finish(
        self,
        run_id: str,
        outcome: str,
        now: datetime,
        *,
        digest: bytes | None = None,
        ai_call_id: str | None = None,
    ) -> None:
        self._d.runs.finish_run(run_id, outcome, digest, ai_call_id, now)

    def _screen(self, items: list[UntrustedItem], agent: AgentRecord, run_id: str) -> ScreenResult:
        result = screen(items)
        for note in result.feed_notes():
            self._note(agent, run_id, "input_flagged", note)
        return result

    def _pause_for_cost(self, agent: AgentRecord, now: datetime) -> None:
        """Past the cap the agent pauses until 05:30 IST (the next trading day)."""
        _, end = trading_day_bounds(trading_day(now))
        self._d.runs.pause_agent(agent.id, end, "cost_cap")

    def _facts(
        self,
        *,
        task: str,
        agent: AgentRecord,
        now: datetime,
        symbols: list[str],
        event: CalendarEvent | None,
        trigger: dict[str, str] | None,
        positions: tuple[Position, ...],
        open_cards: tuple[OpenCard, ...],
    ) -> tuple[FactsBundle, bool]:
        d = self._d
        assert agent.mandate is not None
        wanted = sorted({*symbols, *(p.instrument for p in positions)})
        prices = d.market.latest_prices(wanted)
        stale = any(
            s not in prices or (now - prices[s].ts).total_seconds() > d.cfg.stale_price_seconds
            for s in symbols
        )
        reactions = {}
        history = None
        if event is not None:
            for s in wanted:
                reactions[s] = summarise_moves(
                    d.market.past_moves(event.kind, s, d.cfg.similar_events), d.cfg
                )
            history = own_history(
                d.account.own_event_trades(agent.user_id, event.kind, wanted), d.cfg
            )
        facts = FactsBundle(
            task=task,
            now=now,
            allowed_instruments=agent.mandate.body.instruments,
            us_market_open=d.market.us_market_open(),
            prices=prices,
            positions=positions,
            event=event,
            trigger=trigger,
            reactions=reactions,
            own_history=history,
            wallet=tuple(d.world.wallet_figures()),
            open_cards=open_cards,
            stale=stale,
            cfg=d.cfg,
        )
        return facts, stale

    def _context(
        self,
        agent: AgentRecord,
        run_id: str,
        now: datetime,
        slot: Slot,
        event: CalendarEvent | None,
        positions: tuple[Position, ...],
        facts: FactsBundle,
    ) -> ProposalContext:
        d = self._d
        assert agent.mandate is not None
        asked = agent.mandate.body.approval == "automatic"
        return ProposalContext(
            agent_id=agent.id,
            user_id=agent.user_id,
            run_id=run_id,
            mandate=agent.mandate,
            usage=d.account.usage(agent.id),
            positions=positions,
            prices=facts.prices,
            specs={s: d.market.instrument_spec(s) for s in agent.mandate.body.instruments},
            us_market_open=facts.us_market_open,
            now=now,
            slot=slot,
            approval_state=effective(agent.approval, asked_for_automatic=asked, now=now, cfg=d.cfg),
            event=event,
            account=d.account,
            cfg=d.cfg,
        )

    def _apply(
        self,
        proposal: AgentProposal,
        ctx: ProposalContext,
        agent: AgentRecord,
        run_id: str,
    ) -> tuple[str, str | None, str]:
        """Evaluate a proposal and record the result. Returns (outcome, card_id, code)."""
        d = self._d
        if agent.approval.stopped:
            return "noop", None, "stopped"
        wording = check_proposal_text(
            *(t for t in (proposal.thesis, proposal.case_for, proposal.case_against) if t)
        )
        decision: Decision
        if wording:
            decision = Rejected(
                "wording_blocked", "Blocked: the proposal text broke a wording rule."
            )
        else:
            decision = evaluate(proposal, ctx, d.gate)
        if isinstance(decision, Accepted):
            if proposal.invalidation is not None and ctx.event is not None:
                decision.row["invalidation"]["event_id"] = ctx.event.id
            card_id = d.cards.insert_proposed(decision.row)
            d.runs.add_action(
                ActionRecord(
                    agent.id,
                    agent.user_id,
                    run_id,
                    "proposed",
                    "proposed",
                    str(decision.row["body"]["wrong_if"]),
                    card_id,
                )
            )
            d.events.emit(
                "agent.proposed", {"kind": proposal.kind, "instrument": proposal.instrument}
            )
            return "proposed", card_id, "proposed"
        if isinstance(decision, Rejected):
            d.runs.add_action(
                ActionRecord(
                    agent.id, agent.user_id, run_id, "rejected", decision.code, decision.sentence
                )
            )
            return "noop", None, decision.code
        self._note(agent, run_id, "nothing_to_do", "Nothing to propose.")
        return "noop", None, "nothing_to_do"

    # ------------------------------------------------------------------
    # event slots (T-24 h, T-2 h)
    # ------------------------------------------------------------------
    async def run_event_slot(self, agent: AgentRecord, slot: PlannedSlot) -> RunResult | None:
        d = self._d
        now = d.clock.now()
        if not d.runs.claim_slot(slot.key):
            return None  # a restart replayed it
        run_id = d.runs.open_run(agent.id, agent.user_id, slot.kind, now, slot.key)

        event = d.world.get_event(slot.event_id)
        if is_outdated(slot, event) or event is None:
            self._note(
                agent, run_id, "event_moved", "Event moved or cancelled; this card is outdated."
            )
            self._finish(run_id, "noop", now)
            return RunResult(run_id, "noop", reason_code="event_moved")
        blocked = self._blocked_reason(agent, now)
        if blocked is not None:
            self._note(agent, run_id, *blocked)
            self._finish(run_id, "noop", now)
            return RunResult(run_id, "noop", reason_code=blocked[0])
        assert agent.mandate is not None
        body = agent.mandate.body
        symbols = [s for s in event.instruments if s in body.instruments]
        if event.kind not in body.event_types or not symbols:
            self._note(agent, run_id, "not_in_mandate", f"{event.kind} is outside your mandate.")
            self._finish(run_id, "noop", now)
            return RunResult(run_id, "noop", reason_code="not_in_mandate")

        positions = tuple(
            p for p in d.account.positions(agent.user_id) if p.instrument in body.instruments
        )
        facts, stale = self._facts(
            task="event_card",
            agent=agent,
            now=now,
            symbols=symbols,
            event=event,
            trigger=None,
            positions=positions,
            open_cards=tuple(d.cards.open_cards(agent.id)),
        )
        items = [
            UntrustedItem("headline", h.text, h.source) for h in d.world.headlines(symbols, 10)
        ]
        items.append(UntrustedItem("calendar title", event.title, "calendar"))
        screened = self._screen(items, agent, run_id)
        built = build_prompt("event_card", facts, screened.clean)
        digest = facts.digest()

        decision: EventCardDecision | None = None
        call_id: str | None = None
        abstain: Abstain | None = None
        if not stale:
            reply = await d.gateway.structured(
                user_id=agent.user_id,
                task="event_card",
                task_class="agent",
                schema=EventCardDecision,
                built=built,
                tier="large",
                now=now,
                tools=d.tools,
            )
            decision, abstain, call_id = reply.value, reply.abstain, reply.ai_call_id
            d.runs.note_call(agent.id, symbols, now)
        else:
            abstain = Abstain("stale_price")

        if abstain is not None and abstain.reason == "cost_cap":
            self._pause_for_cost(agent, now)
            self._note(agent, run_id, "cost_cap", "The agent is paused for today.")

        outcomes_text = (
            [t for o in decision.outcomes for t in (o.label, o.description)] if decision else []
        )
        if decision is not None and (broken := check_outcome_text(*outcomes_text)):
            self._note(
                agent, run_id, "wording_blocked", f"Outcome text held back ({', '.join(broken)})."
            )
            decision = None
            abstain = Abstain("wording")

        card = self._event_card(event, slot.kind, symbols, facts, positions, decision, now)
        d.runs.save_event_card(run_id, card)
        d.events.emit("agent.event_card_created", {"event_id": event.id, "slot": slot.kind})

        if decision is None:
            self._note(agent, run_id, "abstained", "Nothing to propose.")
            outcome = "error" if abstain and abstain.reason == "model_error" else "abstained"
            self._finish(run_id, outcome, now, digest=digest, ai_call_id=call_id)
            return RunResult(
                run_id,
                outcome,
                model_called=call_id is not None,
                event_card=card,
                reason_code=abstain.reason if abstain else "",
            )

        ctx = self._context(agent, run_id, now, slot.kind, event, positions, facts)
        outcome, card_id, code = self._apply(decision.proposal, ctx, agent, run_id)
        self._finish(run_id, outcome, now, digest=digest, ai_call_id=call_id)
        return RunResult(run_id, outcome, True, card_id, code, card)

    def _event_card(
        self,
        event: CalendarEvent,
        slot: Slot,
        symbols: list[str],
        facts: FactsBundle,
        positions: tuple[Position, ...],
        decision: EventCardDecision | None,
        now: datetime,
    ) -> dict[str, Any]:
        """The card he reads. Every number here is from code; the outcomes are words."""
        impacts: list[dict[str, Any]] = []
        for p in positions:
            stats = facts.reactions.get(p.instrument)
            if stats is None:
                continue
            if not stats.enough:
                impacts.append({"instrument": p.instrument, "status": "too_few_past_events"})
                continue
            for i in position_impacts(p, stats):
                impacts.append(
                    {
                        "instrument": p.instrument,
                        "scenario": i.scenario,
                        "typical_paise": i.typical_paise,
                        "worst_paise": i.worst_paise,
                    }
                )
        quiet = in_quiet_hours(now, self._d.cfg)
        return {
            "event_id": event.id,
            "kind": event.kind,
            "slot": slot,
            "event_ts": event.ts.isoformat(),
            "instruments": [name_of(s) for s in symbols],
            "outcomes": [o.model_dump() for o in decision.outcomes] if decision else [],
            "position_impacts": impacts,
            "no_positions": [
                name_of(s) for s in symbols if not any(p.instrument == s for p in positions)
            ],
            "history": {
                s: (
                    {"status": "too_few_past_events"}
                    if not st.enough
                    else {
                        "n": st.n,
                        "typical_rise": str(st.typical_rise),
                        "worst_rise": str(st.worst_rise),
                        "typical_fall": str(st.typical_fall),
                        "worst_fall": str(st.worst_fall),
                    }
                )
                for s, st in facts.reactions.items()
            },
            "own_trades": (
                None
                if facts.own_history is None
                else {
                    "enough": facts.own_history.enough,
                    "n": facts.own_history.n,
                    "wins": facts.own_history.wins,
                    "total_paise": facts.own_history.total_paise,
                }
            ),
            # A7: the line with its source and the time it was seen, and only the
            # figures fresh enough to have been in the prompt.
            "wallet": [
                {"line": w.line, "source": w.source, "observed_at": w.observed_at.isoformat()}
                for w in facts.wallet
                if (now - w.observed_at).total_seconds() <= self._d.cfg.wallet_stale_minutes * 60
            ],
            "pushed": not quiet,
            "show_at": show_at(now, self._d.cfg).isoformat(),
        }

    # ------------------------------------------------------------------
    # the 15-minute re-check
    # ------------------------------------------------------------------
    async def run_recheck(self, agent: AgentRecord) -> RunResult | None:
        d = self._d
        now = d.clock.now()
        key = recheck_key(agent.id, now, d.cfg)
        if not d.runs.claim_slot(key):
            return None
        run_id = d.runs.open_run(agent.id, agent.user_id, "recheck", now, key)

        blocked = self._blocked_reason(agent, now)
        if blocked is not None:
            self._note(agent, run_id, *blocked)
            self._finish(run_id, "noop", now)
            return RunResult(run_id, "noop", reason_code=blocked[0])
        assert agent.mandate is not None
        body = agent.mandate.body

        positions = tuple(
            p for p in d.account.positions(agent.user_id) if p.instrument in body.instruments
        )
        agent_positions = tuple(p for p in positions if p.owner_kind == "agent")
        open_cards = tuple(d.cards.open_cards(agent.id))
        symbols = sorted({*body.instruments, *(p.instrument for p in positions)})
        prices = d.market.latest_prices(symbols)
        stale = any(
            s not in prices or (now - prices[s].ts).total_seconds() > d.cfg.stale_price_seconds
            for s in symbols
            if s in {p.instrument for p in positions} or any(c.instrument == s for c in open_cards)
        )
        if stale:
            self._note(agent, run_id, "stale_price", "Skipped: price older than 30 s.")
            self._finish(run_id, "noop", now)
            return RunResult(run_id, "noop", reason_code="stale_price")

        # ---- invalidation, repricing and expiry: all code, no model ------
        withdrawn = False
        near: dict[str, Decimal] = {}
        for card in open_cards:
            tick = prices.get(card.instrument)
            if tick is None:
                continue
            event = (
                d.world.get_event(card.invalidation["event_id"])
                if "event_id" in card.invalidation
                else None
            )
            why = inv_rules.fired(card.invalidation, mark=tick, event=event, now=now)
            pending = card.status in ("proposed", "awaiting_approval", "approved")
            if why is not None and pending:
                d.cards.withdraw(card.card_id, "invalidated")
                d.runs.add_action(
                    ActionRecord(
                        agent.id,
                        agent.user_id,
                        run_id,
                        "rejected",
                        "withdrawn",
                        f"Withdrawn: {name_of(card.instrument)} {why}.",
                        card.card_id,
                    )
                )
                d.events.emit("agent.proposal_withdrawn", {"reason": "invalidated"})
                withdrawn = True
                continue
            if pending and now >= card.expires_at:
                d.cards.withdraw(card.card_id, "expired")
                d.runs.add_action(
                    ActionRecord(
                        agent.id,
                        agent.user_id,
                        run_id,
                        "rejected",
                        "expired",
                        "Expired before you approved it.",
                        card.card_id,
                    )
                )
                d.events.emit("agent.proposal_expired", {})
                withdrawn = True
                continue
            if (
                pending
                and abs(tick.price - card.entry_price) > card.stop_distance * d.cfg.reprice_fraction
            ):
                d.cards.withdraw(card.card_id, "repriced")
                d.runs.add_action(
                    ActionRecord(
                        agent.id,
                        agent.user_id,
                        run_id,
                        "rejected",
                        "repriced",
                        "Withdrawn: the price moved too far for this card.",
                        card.card_id,
                    )
                )
                withdrawn = True
                continue
            if why is not None and card.status == "sent" and not card.reduce_only:
                pos = next((p for p in agent_positions if p.instrument == card.instrument), None)
                already = any(c.instrument == card.instrument and c.reduce_only for c in open_cards)
                if pos is not None and not already:
                    facts0, _ = self._facts(
                        task="trigger",
                        agent=agent,
                        now=now,
                        symbols=symbols,
                        event=None,
                        trigger=None,
                        positions=positions,
                        open_cards=open_cards,
                    )
                    ctx0 = self._context(agent, run_id, now, "recheck", None, positions, facts0)
                    row = build_close_row(pos, ctx0, f"Wrong if: {name_of(card.instrument)} {why}.")
                    close_id = d.cards.insert_proposed(row)
                    d.runs.add_action(
                        ActionRecord(
                            agent.id,
                            agent.user_id,
                            run_id,
                            "proposed",
                            "close_on_invalidation",
                            f"Close proposed: {name_of(card.instrument)} {why}.",
                            close_id,
                        )
                    )
                    d.events.emit(
                        "agent.proposed", {"kind": "close", "instrument": card.instrument}
                    )
            elif (
                frac := inv_rules.fraction_left(card.invalidation, tick, card.entry_price)
            ) is not None:
                near[card.instrument] = min(frac, near.get(card.instrument, Decimal(1)))

        # ---- triggers ----------------------------------------------------
        specs = {s: d.market.instrument_spec(s) for s in body.instruments}
        triggers: list[Trigger] = evaluate_triggers(
            instruments=body.instruments,
            prices=prices,
            price_15m_ago={s: d.market.price_15m_ago(s) for s in body.instruments},
            specs=specs,
            agent_positions=agent_positions,
            near_invalidation=near,
            wallet=tuple(d.world.wallet_figures()),
            cfg=d.cfg,
        )
        trig_syms = [t.instrument for t in triggers if t.instrument]
        facts, _ = self._facts(
            task="trigger",
            agent=agent,
            now=now,
            symbols=sorted(set(trig_syms)) or list(body.instruments),
            event=None,
            trigger={"kind": triggers[0].kind, "detail": triggers[0].detail} if triggers else None,
            positions=positions,
            open_cards=tuple(d.cards.open_cards(agent.id)),
        )
        digest = facts.digest()
        gate = may_call_model(
            triggers=triggers,
            stale=False,
            calls_today=d.runs.model_calls_today(agent.id, trading_day(now)),
            last_call_at={s: d.runs.last_call_at(agent.id, s) for s in trig_syms},
            digest=digest,
            last_digest=d.runs.last_digest(agent.id),
            now=now,
            cfg=d.cfg,
        )
        d.events.emit(
            "agent.recheck",
            {"triggered": bool(triggers), "trigger_kind": triggers[0].kind if triggers else None},
        )
        if not gate.allowed:
            if gate.reason == "daily_cap":
                self._note(
                    agent,
                    run_id,
                    "daily_call_cap",
                    f"Agent checked {d.cfg.max_trigger_calls_per_day} times today; "
                    "paused until 05:30.",
                )
            else:
                self._note(agent, run_id, "no_action", "Checked, no action.")
            self._finish(run_id, "noop", now, digest=digest)
            return RunResult(
                run_id,
                "noop",
                reason_code=gate.reason or ("withdrawn" if withdrawn else "no_trigger"),
            )

        items = [
            UntrustedItem("headline", h.text, h.source)
            for h in d.world.headlines(trig_syms or list(body.instruments), 10)
        ]
        screened = self._screen(items, agent, run_id)
        built = build_prompt("trigger_decision", facts, screened.clean)
        reply = await d.gateway.structured(
            user_id=agent.user_id,
            task="trigger_decision",
            task_class="agent",
            schema=TriggerDecision,
            built=built,
            tier="large",
            now=now,
            tools=d.tools,
        )
        d.runs.note_call(agent.id, trig_syms, now)
        if reply.abstain is not None:
            if reply.abstain.reason == "cost_cap":
                self._pause_for_cost(agent, now)
                self._note(agent, run_id, "cost_cap", "The agent is paused for today.")
            else:
                self._note(agent, run_id, "abstained", "Nothing to propose.")
            self._finish(run_id, "abstained", now, digest=digest, ai_call_id=reply.ai_call_id)
            return RunResult(
                run_id, "abstained", reply.ai_call_id is not None, reason_code=reply.abstain.reason
            )

        decision = reply.value
        assert decision is not None
        if decision.action == "withdraw":
            target = next(
                (
                    c
                    for c in tuple(d.cards.open_cards(agent.id))
                    if c.card_id == decision.withdraw_card_id
                ),
                None,
            )
            if target is not None:
                d.cards.withdraw(target.card_id, "withdrawn_by_agent")
                d.runs.add_action(
                    ActionRecord(
                        agent.id,
                        agent.user_id,
                        run_id,
                        "rejected",
                        "withdrawn",
                        "Withdrawn after new facts.",
                        target.card_id,
                    )
                )
                d.events.emit("agent.proposal_withdrawn", {"reason": "agent"})
            else:
                self._note(agent, run_id, "no_action", "Checked, no action.")
            self._finish(run_id, "noop", now, digest=digest, ai_call_id=reply.ai_call_id)
            return RunResult(run_id, "noop", True, reason_code="withdraw")
        if decision.action == "nothing" or decision.proposal is None:
            self._note(agent, run_id, "no_action", "Checked, no action.")
            self._finish(run_id, "noop", now, digest=digest, ai_call_id=reply.ai_call_id)
            return RunResult(run_id, "noop", True, reason_code="nothing")
        ctx = self._context(agent, run_id, now, "move", None, positions, facts)
        outcome, card_id, code = self._apply(decision.proposal, ctx, agent, run_id)
        self._finish(run_id, outcome, now, digest=digest, ai_call_id=reply.ai_call_id)
        return RunResult(run_id, outcome, True, card_id, code)


__all__ = ["AgentRecord", "AgentRunner", "Deps", "RunResult"]
