"""The composer (P1): one chat session that drafts rules and never trades.

Each turn re-reads **his own typed words plus the current rules as rendered by
code**. Earlier model replies are not kept and cannot be passed in. The model is
reached only through the gateway (structured output, no tools, daily cost cap),
its reply is schema-checked here and again against the rule vocabulary in
:mod:`assemble`, and a reply that fails is not shown (rule 4).

Parsing is a cheap-model job (D4): the tier is config, default ``small``, and
the model ids come from config like every other task. Spend is returned as
:class:`CallRecord` rows for the caller to write in its own transaction, and
also tallied per user here.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Any, Final

import jsonschema

from fortitude_core.model_gateway import (
    Abstain,
    AbstainReason,
    CallRecord,
    ModelProvider,
    ModelRoutes,
    SpendOutcome,
    TaskRoute,
    Tier,
    decide,
    structured,
)
from fortitude_rules.assemble import assemble
from fortitude_rules.draft import Draft, Unsupported
from fortitude_rules.prompt import PROMPT_VERSION, build_parse_prompt
from fortitude_rules.readback import compile_readback
from fortitude_rules.vocabulary import REASON_TEXT, Reason, RulesLimits

__all__ = ["Composer", "RulesConfig", "TurnResult", "UserSpend", "parse_schema"]

TASK: Final = "rules_parse"
_SCHEMA: Final = Path(__file__).with_name("schemas") / "rule_parse.v1.json"

MSG_COULDNT_READ: Final = "Couldn't read that. Try rephrasing."
MSG_PAUSED: Final = "Rule writing is paused for today."
MSG_START_NEW: Final = "Start a new rule."
MSG_LINKS: Final = "Links and screenshots aren't supported yet. Type the rule."

_LINK = re.compile(r"(https?://|www\.|\b\S+\.(?:png|jpe?g|gif|webp|pdf)\b|\[image\])", re.I)
_TIP = re.compile(
    r"\b(should i (?:buy|sell|short|go long)|what should i (?:buy|sell|trade)|"
    r"which (?:stock|coin|one|instrument) (?:should|to)|good time to (?:buy|sell)|"
    r"tell me what to (?:buy|sell)|is it a good (?:time|idea) to)\b",
    re.I,
)


@cache
def parse_schema() -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(_SCHEMA.read_text(encoding="utf-8"))
    return loaded


@dataclass(frozen=True, slots=True)
class RulesConfig:
    """Everything tunable. Model ids are config (D4), never code."""

    #: (Assumption) Parsing is a cheap-model job (D4), so the default is the small
    #: tier even though spec 08 names the large one. The golden set reports both.
    tier: Tier = Tier.SMALL
    model_ids: Mapping[Tier, str] = field(default_factory=dict)
    limits: RulesLimits = field(default_factory=RulesLimits)
    budget_paise: int = 2_500_000
    timeout_s: int = 30
    stop_hints: Mapping[str, Decimal] = field(default_factory=dict)

    def routes(self) -> ModelRoutes:
        return ModelRoutes(
            version=PROMPT_VERSION,
            default_tier=self.tier,
            tasks={TASK: TaskRoute(task=TASK, tier=self.tier)},
        )


class UserSpend:
    """Per-user tally of what parsing cost (D4). Persistence is the caller's ``ai_calls``."""

    def __init__(self) -> None:
        self._paise: dict[str, int] = defaultdict(int)
        self._calls: dict[str, int] = defaultdict(int)

    def add(self, user_id: str, record: CallRecord) -> None:
        self._paise[user_id] += record.cost_paise
        self._calls[user_id] += 1

    def paise(self, user_id: str) -> int:
        return self._paise[user_id]

    def calls(self, user_id: str) -> int:
        return self._calls[user_id]


@dataclass(slots=True)
class TurnResult:
    """What one turn gives the screen. ``readback`` is None when nothing is shown."""

    readback: dict[str, Any] | None
    draft: Draft | None
    message: str | None = None
    abstain: Abstain | None = None
    records: list[CallRecord] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)


def _screen_card(reason: Reason, quote: str) -> dict[str, Any]:
    draft = Draft(unsupported=(Unsupported(reason, quote=quote, needs_ack=False),))
    return compile_readback(draft)


class Composer:
    """One drafting session for one user."""

    def __init__(
        self,
        *,
        user_id: str,
        provider: ModelProvider,
        config: RulesConfig,
        session_id: str = "session",
        spend: UserSpend | None = None,
        source: str = "typed",
    ) -> None:
        self.user_id = user_id
        self.session_id = session_id
        self.config = config
        self._provider = provider
        self.spend = spend or UserSpend()
        self.source = source
        self.draft: Draft | None = None
        self.status = "drafting"
        self._words: list[str] = []
        self._started = False

    # -- what is stored (his words only) ---------------------------------------
    @property
    def user_words(self) -> tuple[str, ...]:
        return tuple(self._words)

    @property
    def turns(self) -> int:
        return len(self._words)

    def abandon(self) -> dict[str, Any]:
        self.status = "abandoned"
        return {"event": "rule.draft_abandoned", "turns": self.turns}

    # -- a tap on an amber value ----------------------------------------------
    def apply_edit(self, draft: Draft) -> dict[str, Any]:
        """Take a draft changed by :func:`editing.set_value`; return its new read-back."""
        self.draft = draft
        return compile_readback(draft)

    # -- one typed turn ---------------------------------------------------------
    async def turn(self, text: str, *, spent_today_paise: int = 0) -> TurnResult:
        limits = self.config.limits
        events: list[dict[str, Any]] = []
        if not self._started:
            self._started = True
            events.append({"event": "rule.draft_started", "mode": "rules", "source": self.source})
        if self.turns >= limits.max_turns:
            return TurnResult(None, self.draft, MSG_START_NEW, events=events)
        text = text.strip()
        if not text:
            return TurnResult(None, self.draft, MSG_COULDNT_READ, events=events)
        if len(text) > limits.max_message_chars:
            return TurnResult(
                None,
                self.draft,
                f"Messages can be up to {limits.max_message_chars} characters. Shorten it.",
                events=events,
            )
        if _LINK.search(text):
            return TurnResult(
                _screen_card(Reason.LINK_OR_IMAGE, ""), self.draft, MSG_LINKS, events=events
            )
        if _TIP.search(text):
            events.append({"event": "rule.unsupported", "reason_code": Reason.TIP_REQUEST.value})
            return TurnResult(
                _screen_card(Reason.TIP_REQUEST, ""),
                self.draft,
                REASON_TEXT[Reason.TIP_REQUEST],
                events=events,
            )

        # D4's cap. The gateway would downgrade an over-cap call to the small model;
        # parsing already runs there, so there is nothing cheaper to fall back to and
        # spec 08 says to pause. His typed text is kept in the box on screen.
        spend = decide(
            spent_today_paise=spent_today_paise,
            requested_tier=self.config.tier,
            is_agent_task=False,
        )
        if spend.outcome is not SpendOutcome.PROCEED and self.config.tier is Tier.SMALL:
            return self._abstained(Abstain(AbstainReason.COST_CAP, "daily cap spent"), [], events)

        words = [*self._words, text]
        records: list[CallRecord] = []
        fixes: list[str] = []
        draft: Draft | None = None
        for attempt in (1, 2):
            call = await structured(
                task=TASK,
                schema=parse_schema(),
                prompt=build_parse_prompt(
                    user_words=words,
                    card_state=_state(self.draft),
                    budget_rupees=str(self.config.budget_paise // 100),
                    max_risk_rupees=str(
                        self.config.budget_paise * limits.max_risk_share_bps // 1_000_000
                    ),
                    fixes=fixes,
                ),
                provider=self._provider,
                routes=self.config.routes(),
                model_ids=self.config.model_ids,
                spent_today_paise=spent_today_paise,
                timeout_s=self.config.timeout_s,
                schema_name="rule_parse.v1",
            )
            records.append(call.record)
            self.spend.add(self.user_id, call.record)
            spent_today_paise += call.record.cost_paise
            if call.abstain is not None or call.value is None:
                return self._abstained(call.abstain, records, events)
            error = _schema_error(call.value)
            if error:
                if attempt == 2:
                    return self._abstained(
                        Abstain(AbstainReason.INVALID_OUTPUT, error), records, events
                    )
                fixes = [error]
                continue
            result = assemble(
                call.value,
                "\n".join(words),
                limits=limits,
                budget_paise=self.config.budget_paise,
                stop_hints=self.config.stop_hints,
                previous=self.draft,
                final=attempt == 2,
            )
            if result.draft is None:
                fixes = result.fixes
                continue
            draft = result.draft
            break
        if draft is None:  # unreachable: the second attempt is final
            return self._abstained(Abstain(AbstainReason.INVALID_OUTPUT), records, events)

        # Only now is anything kept: his words, and the code-built draft.
        self._words = words
        self.draft = replace(draft, confirmed=dict(draft.confirmed))
        readback = compile_readback(self.draft)
        events.append(
            {
                "event": "rule.readback_shown",
                "cases": len(draft.cases),
                "amber_count": draft.amber_total,
                "unsupported_count": len(draft.unsupported),
            }
        )
        events += [
            {
                "event": "rule.unsupported",
                "reason_code": u.reason.value,
                "nearest_offered": u.nearest is not None,
            }
            for u in draft.unsupported
        ]
        return TurnResult(readback, self.draft, records=records, events=events)

    def _abstained(
        self, abstain: Abstain | None, records: list[CallRecord], events: list[dict[str, Any]]
    ) -> TurnResult:
        capped = abstain is not None and abstain.reason is AbstainReason.COST_CAP
        return TurnResult(
            None,
            self.draft,  # unchanged: nothing is saved from a failed read
            MSG_PAUSED if capped else MSG_COULDNT_READ,
            abstain,
            records,
            events,
        )


def _state(draft: Draft | None) -> str:
    from fortitude_rules.readback import render_card_state

    return render_card_state(draft)


def _schema_error(value: Mapping[str, Any]) -> str:
    """A code-written sentence naming where a reply broke the schema, or ``""``."""
    validator = jsonschema.Draft202012Validator(parse_schema())
    errors = sorted(validator.iter_errors(dict(value)), key=lambda e: [str(p) for p in e.path])
    if not errors:
        return ""
    where = "/".join(str(p) for p in errors[0].path) or "the top level"
    return f"The last reply did not match the schema at {where}."
