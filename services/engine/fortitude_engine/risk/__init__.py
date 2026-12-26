"""The risk engine: the eight checks (K3), the signed limits (K1), the guards (K2).

``check`` is pure and does no I/O, so every limit and reason code is
table-testable. It runs twice for every order — once at ``card_build`` and
again at ``pre_send`` — and only the system role may write a ``pre_send`` row,
which the order engine checks before it sends anything.

``docs/DECISIONS.md`` D2 settles what each check means and which blocks can
become a one-off confirm card. It overrides the PRD and the spec, and
:data:`fortitude_engine.risk.engine._APPROVABLE_CODES` is the whole of it.

No float lives here (R10); ``scripts/check_no_float_money.py`` guards it.
"""

from fortitude_engine.risk.context import (
    claim_instrument,
    gate_for,
    load_gate,
    load_holidays,
    load_instrument_owner,
)
from fortitude_engine.risk.engine import (
    ENGINE_VERSION,
    MESSAGE_PRIORITY,
    check,
    check_stop_move,
    intent_digest,
)
from fortitude_engine.risk.guards import (
    Stopout,
    classify_stopout,
    cooldown_ends_at,
    entries_blocked_by_guards,
    record_stopout,
)
from fortitude_engine.risk.limits import (
    LimitsTooLoose,
    default_limits,
    tighten_only,
)
from fortitude_engine.risk.types import (
    CheckClass,
    CheckResult,
    GuardState,
    InstrumentGate,
    IntentDraft,
    Limits,
    Mandate,
    Phase,
    RiskContext,
    RiskDecision,
    StopMoveDraft,
)

__all__ = [
    "ENGINE_VERSION",
    "MESSAGE_PRIORITY",
    "CheckClass",
    "CheckResult",
    "GuardState",
    "InstrumentGate",
    "IntentDraft",
    "Limits",
    "LimitsTooLoose",
    "Mandate",
    "Phase",
    "RiskContext",
    "RiskDecision",
    "StopMoveDraft",
    "Stopout",
    "check",
    "check_stop_move",
    "claim_instrument",
    "classify_stopout",
    "cooldown_ends_at",
    "default_limits",
    "entries_blocked_by_guards",
    "gate_for",
    "intent_digest",
    "load_gate",
    "load_holidays",
    "load_instrument_owner",
    "record_stopout",
    "tighten_only",
]
