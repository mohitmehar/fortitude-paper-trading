"""The order engine, the state machine and brackets (O2, O3).

Every entry is a bracket whose stop is a stop-market order triggered on mark
price. If the stop cannot be placed, the entry is cancelled — there is no code
path to an unprotected position (R5). A position is ``protected`` only once the
venue confirms a stop for the **full** filled size.

The Fortitude order id is minted before anything is sent, so a retry reuses it
and a restart resolves by it (R12).

No float lives here (R10); ``scripts/check_no_float_money.py`` guards it.
"""

from fortitude_engine.orders.engine import (
    CANCEL_AFTER_SECONDS,
    ENTRY_EDGE,
    REPRICE_AFTER_SECONDS,
    STOP_REST_TARGET_SECONDS,
    AuditSink,
    BracketRecord,
    Card,
    OrderEngine,
    OrderIds,
    OrderRecord,
    SubmitResult,
    entry_limit_price,
)
from fortitude_engine.orders.ids import (
    ID_PATTERN,
    InMemorySequencer,
    Sequencer,
    child_id,
    id_day,
    mint,
    parse,
)
from fortitude_engine.orders.states import (
    TERMINAL_STATES,
    TRANSITIONS,
    BracketStatus,
    IllegalTransition,
    OrderState,
    assert_legal,
    is_legal,
    is_open,
)

__all__ = [
    "CANCEL_AFTER_SECONDS",
    "ENTRY_EDGE",
    "ID_PATTERN",
    "REPRICE_AFTER_SECONDS",
    "STOP_REST_TARGET_SECONDS",
    "TERMINAL_STATES",
    "TRANSITIONS",
    "AuditSink",
    "BracketRecord",
    "BracketStatus",
    "Card",
    "IllegalTransition",
    "InMemorySequencer",
    "OrderEngine",
    "OrderIds",
    "OrderRecord",
    "OrderState",
    "Sequencer",
    "SubmitResult",
    "assert_legal",
    "child_id",
    "entry_limit_price",
    "id_day",
    "is_legal",
    "is_open",
    "mint",
    "parse",
]
